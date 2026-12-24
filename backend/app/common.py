from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")


def now() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    return now().astimezone(SHANGHAI).date()


def normalize(spelling: str) -> str:
    return " ".join(spelling.split()).translate(str.maketrans("‘’＇", "'''")).lower()


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.status = self.status_code = status
        self.code = code
        self.message = message
        self.details = details or {}
