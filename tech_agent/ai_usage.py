"""Server-side reservation settings for paid student AI calls."""

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from deployment_settings import get_positive_int

KST = ZoneInfo("Asia/Seoul")


class AIUsageLimitError(RuntimeError):
    pass


@dataclass(frozen=True)
class Limits:
    per_minute: int
    per_session_day: int
    global_day: int


def configured_limits():
    return Limits(
        get_positive_int("STUDENT_AI_PER_MINUTE", 5),
        get_positive_int("STUDENT_AI_PER_DAY", 30),
        get_positive_int("STUDENT_AI_GLOBAL_PER_DAY", 300),
    )


def reservation_time(now=None):
    current = (now or datetime.now(KST)).astimezone(KST)
    return current.isoformat(), current.date().isoformat()
