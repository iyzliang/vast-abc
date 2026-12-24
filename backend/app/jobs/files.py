"""私有交换目录。文件标识只由服务端生成，按用户和任务隔离。"""

import os
import shutil
from pathlib import Path
from uuid import uuid4

EXCHANGE_DIR = Path(os.getenv("EXCHANGE_DIR") or ".exchange")
MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_BYTES = 5 * 1024 * 1024
MAX_UNPACKED = 50 * 1024 * 1024
MAX_ROWS = 5000


def directory(user_id: int, ref: str = "") -> Path:
    return EXCHANGE_DIR / str(user_id) / ref


def save_files(user_id: int, content: list[bytes]) -> str:
    ref = uuid4().hex
    folder = directory(user_id, ref)
    folder.mkdir(mode=0o700, parents=True)
    try:
        for number, data in enumerate(content, 1):
            (folder / f"{number}.xlsx").write_bytes(data)
    except OSError:
        remove_files(user_id, ref)
        raise
    return ref


def remove_files(user_id: int, ref: str = "") -> None:
    try:
        shutil.rmtree(directory(user_id, ref))
    except FileNotFoundError:
        pass
