"""题面消歧、逐字对齐及按上海业务日更新进度。"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import lru_cache

from app.models import Word, WordProgress

INTERVALS = (0, 1, 3, 7, 14, 30, 60, 90)
LEVEL_DELTA = {"correct": 1, "assisted": 0, "wrong": -1, "unknown": -2}
FAILURES = ("wrong", "unknown")
ALGORITHM_VERSION = "1"


def _visible_positions(matches: list[int], competitors: int) -> tuple[int, ...]:
    """每列一个位图，位为 1 表示该词这一列与目标相同。优先最少、最靠前的位置。"""

    @lru_cache(maxsize=1024)
    def choose(remaining: int) -> tuple[int, ...]:
        if not remaining:
            return ()
        for i, same in enumerate(matches):
            if not (same & remaining):
                return (i,)
        # 任一可行解都要排除首个干扰词，只尝试与它不同的位置。
        other = remaining & -remaining
        return min(
            (
                tuple(sorted((i, *choose(same & remaining))))
                for i, same in enumerate(matches)
                if not (same & other)
            ),
            key=lambda positions: (len(positions), positions),
        )

    return choose(competitors)


def question_masks(words: list[Word]) -> dict[int, str | None]:
    groups = defaultdict(list)
    for word in words:
        meaning = tuple((s.get("pos") or "", s["zh"]) for s in word.senses)
        template = tuple(None if c.isalnum() else c for c in word.norm)
        groups[meaning, template].append(word)

    masks = {}
    for (_, template), group in groups.items():
        letters = [i for i, c in enumerate(template) if c is None]
        positions = defaultdict(int)
        if len(group) > 1:
            for index, word in enumerate(group):
                for i in letters:
                    positions[i, word.norm[i]] |= 1 << index
        all_words = (1 << len(group)) - 1
        for index, word in enumerate(group):
            shown = ()
            if len(group) > 1:
                matches = [positions[i, word.norm[i]] for i in letters]
                shown = _visible_positions(matches, all_words ^ (1 << index))
            chars = [c or "_" for c in template]
            for n in shown:
                i = letters[n]
                chars[i] = word.norm[i]
            masks[word.id] = "".join(chars) if len(shown) < len(letters) else None
    return masks


def spelling_diff(target: str, answer: str) -> list[dict]:
    """最小编辑距离回溯。多写字符的 at 为目标中的插入点。"""
    costs = [list(range(len(answer) + 1))]
    for i, expected in enumerate(target, 1):
        row = [i]
        for j, actual in enumerate(answer, 1):
            row.append(min(costs[-1][j] + 1, row[-1] + 1, costs[-1][j - 1] + (expected != actual)))
        costs.append(row)

    changes = []
    i, j = len(target), len(answer)
    while i or j:
        if i and j and target[i - 1] == answer[j - 1]:
            i -= 1
            j -= 1
        elif i and j and costs[i][j] == costs[i - 1][j - 1] + 1:
            changes.append(
                {"type": "replace", "at": i, "expected": target[i - 1], "actual": answer[j - 1]}
            )
            i -= 1
            j -= 1
        elif i and costs[i][j] == costs[i - 1][j] + 1:
            changes.append({"type": "missing", "at": i, "expected": target[i - 1]})
            i -= 1
        else:
            changes.append({"type": "extra", "at": i + 1, "actual": answer[j - 1]})
            j -= 1
    return changes[::-1]


def progress_snapshot(progress: WordProgress) -> dict:
    fields = (
        "first_seen_at",
        "first_answered_at",
        "due_on",
        "last_plan_on",
        "last_clean_on",
        "last_nonclean_on",
    )
    return {
        "level": progress.level,
        "is_mistake": progress.is_mistake,
        "clean_days": progress.clean_days,
        **{key: value.isoformat() if (value := getattr(progress, key)) else None for key in fields},
    }


def schedule(
    progress: WordProgress, source: str, round_no: int, result: str, now: datetime, day: date
) -> bool:
    """仅原题参与长期调度。返回是否消耗当日的计划调整机会。"""
    if round_no:
        return False
    tomorrow = day + timedelta(days=1)
    adjusted = source == "plan" and progress.last_plan_on != day
    if adjusted:
        progress.level = min(7, max(0, progress.level + LEVEL_DELTA[result]))
        interval = INTERVALS[progress.level] if result == "correct" else 1
        progress.due_on = day + timedelta(days=interval)
        progress.last_plan_on = day
    elif source == "free" and (not progress.due_on or result != "correct"):
        progress.due_on = min(progress.due_on or tomorrow, tomorrow)

    progress.first_seen_at = progress.first_seen_at or now
    progress.first_answered_at = progress.first_answered_at or now
    if result in FAILURES:
        progress.is_mistake = True
    if result != "correct":
        progress.last_nonclean_on = day
        progress.clean_days = 0
    elif progress.is_mistake and day not in (progress.last_clean_on, progress.last_nonclean_on):
        progress.clean_days += 1
        progress.last_clean_on = day
        if progress.clean_days == 3:
            progress.is_mistake = False
    return adjusted
