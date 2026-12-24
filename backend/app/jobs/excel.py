"""七列纯文本模板。第一张表保留原始数据行号，其他表不参与导入。"""

from io import BytesIO
from zipfile import ZipFile

from defusedxml.ElementTree import iterparse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import ValidationError

from app.common import normalize

from .files import MAX_BYTES, MAX_ROWS, MAX_UNPACKED

HEADERS = ("单词", "音标", "词性", "中文释义", "备注", "英文例句", "例句翻译")
AI_LABELS = {"ipa": "音标", "senses": "义项", "example_en": "英文例句", "example_zh": "例句翻译"}


class InvalidWorkbook(ValueError):
    pass


def check_archive(raw: bytes) -> None:
    with ZipFile(BytesIO(raw)) as archive:
        infos = archive.infolist()
        if len(infos) > 2048 or len(set(archive.namelist())) != len(infos):
            raise InvalidWorkbook("INVALID_TEMPLATE")
        if len(raw) > MAX_BYTES or sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise InvalidWorkbook("FILE_TOO_LARGE")
        for info in infos:
            name = info.filename.lower()
            if name.endswith(".bin") or name.startswith(("xl/externallinks/", "xl/macrosheets/")):
                raise InvalidWorkbook("UNSAFE_WORKBOOK")
            if name == "[content_types].xml" or name.endswith(".rels"):
                with archive.open(info) as xml:
                    for _, el in iterparse(xml):
                        if (
                            "macroenabled" in el.get("ContentType", "").lower()
                            or el.get("TargetMode", "").lower() == "external"
                        ):
                            raise InvalidWorkbook("UNSAFE_WORKBOOK")
                        el.clear()


def fields(values: list[str]) -> dict:
    from app.words import WordCreate

    spelling, ipa, pos, zh, note, example, translation = values
    if not spelling.strip() or not normalize(spelling):
        raise ValueError("MISSING_SPELLING")
    definitions = zh.split("\n") if zh.strip() else []
    parts = pos.split("\n") if pos.strip() else [""] * len(definitions)
    if len(parts) != len(definitions) or any(not d.strip() for d in definitions):
        raise ValueError("SENSE_MISMATCH")
    try:
        word = WordCreate(
            spelling=spelling.strip(),
            ipa=ipa if ipa.strip() else None,
            senses=[
                {"pos": p.strip() or None, "zh": d.strip()}
                for p, d in zip(parts, definitions, strict=True)
            ],
            note=note if note.strip() else None,
            example_en=example if example.strip() else None,
            example_zh=translation if translation.strip() else None,
        )
    except ValidationError as exc:
        raise ValueError("INVALID_WORD") from exc
    return word.model_dump(
        include={"spelling", "ipa", "senses", "note", "example_en", "example_zh"}
    )


def read_rows(raw: bytes) -> list[tuple[int, dict, str | None]]:
    """损坏的工作簿整单拒绝，正常工作簿中的坏行逐行报告。"""
    try:
        check_archive(raw)
        book = load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)
        try:
            sheet = book.worksheets[0]
            sheet.reset_dimensions()
            rows = sheet.iter_rows(max_row=MAX_ROWS + 2)
            if tuple(c.value for c in next(rows)) != HEADERS:
                raise InvalidWorkbook("INVALID_TEMPLATE")
            result = []
            for number, cells in enumerate(rows, 2):
                if number > MAX_ROWS + 1:
                    raise InvalidWorkbook("FILE_TOO_LARGE")
                values = ["" if c.value is None else str(c.value) for c in cells]
                if not any(v.strip() for v in values):
                    continue
                try:
                    if any(c.data_type == "f" for c in cells):
                        raise ValueError("FORMULA")
                    if any(c.data_type == "e" for c in cells) or any(v.strip() for v in values[7:]):
                        raise ValueError("INVALID_WORD")
                    data = fields((values + [""] * 7)[:7])
                except ValueError as exc:
                    result.append((number, {"spelling": values[0].strip()[:200]}, str(exc)))
                else:
                    result.append((number, data, None))
            return result
        finally:
            book.close()
    except InvalidWorkbook:
        raise
    except Exception as exc:
        # openpyxl 的包、XML、样式、共享字符串解析可能抛出不同类型的异常。
        raise InvalidWorkbook("INVALID_TEMPLATE") from exc


def workbook(rows: list[dict]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "词库"
    sheet.freeze_panes = "A2"
    sheet.append(HEADERS)
    for i, width in enumerate((24, 24, 14, 32, 32, 48, 40), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
        cell = sheet.cell(1, i)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="177641")
    provenance = []
    alignment = Alignment(wrap_text=True, vertical="top")
    for number, entry in enumerate(rows, 2):
        values = (
            entry["spelling"],
            entry["ipa"],
            "\n".join(sense.get("pos") or "" for sense in entry["senses"]),
            "\n".join(sense["zh"] for sense in entry["senses"]),
            entry["note"],
            entry["example_en"],
            entry["example_zh"],
        )
        for column, value in enumerate(values, 1):
            if value:
                if len(value) > 32767:
                    raise InvalidWorkbook("FIELD_TOO_LONG")
                cell = sheet.cell(number, column, value)
                cell.data_type = "s"
                cell.number_format = "@"
                cell.alignment = alignment
        if entry["ai_fields"]:
            provenance.append((number, "、".join(AI_LABELS[k] for k in entry["ai_fields"])))
    if provenance:
        source = book.create_sheet("AI 生成，请核对")
        source.column_dimensions["B"].width = 56
        source.append(("词库行号", "含 AI 生成内容的字段，请核对"))
        for row in provenance:
            source.append(row)
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def export_files(rows: list[dict]) -> list[bytes]:
    """每个分卷均能在上传、解压和行数限制内直接回导。"""
    if len(rows) > MAX_ROWS:
        return [
            part
            for start in range(0, len(rows), MAX_ROWS)
            for part in export_files(rows[start : start + MAX_ROWS])
        ]
    content = workbook(rows)
    with ZipFile(BytesIO(content)) as archive:
        if (
            len(content) <= MAX_BYTES
            and sum(i.file_size for i in archive.infolist()) <= MAX_UNPACKED
        ):
            return [content]
    middle = len(rows) // 2
    return export_files(rows[:middle]) + export_files(rows[middle:])
