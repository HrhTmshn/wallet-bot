import calendar
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def to_local(dt: datetime, tz_name: str) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ZoneInfo(tz_name))


def today_bounds_utc(tz_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def week_bounds_utc(tz_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    start_of_day = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    start_local = start_of_day - timedelta(days=start_of_day.weekday())
    end_local = start_local + timedelta(days=7)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def month_bounds_utc(tz_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    start_local = now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start_local.month == 12:
        next_local = start_local.replace(year=start_local.year + 1, month=1)
    else:
        next_local = start_local.replace(month=start_local.month + 1)
    return start_local.astimezone(timezone.utc), next_local.astimezone(timezone.utc)


def cycle_bounds_utc(
    tz_name: str, pay_day: int | None, ref: datetime | None = None
) -> tuple[datetime, datetime]:
    if pay_day is None:
        return month_bounds_utc(tz_name)
    tz = ZoneInfo(tz_name)
    now_local = (ref.astimezone(tz) if ref else datetime.now(tz))

    last = calendar.monthrange(now_local.year, now_local.month)[1]
    effective_payday = min(pay_day, last)

    if now_local.day >= effective_payday:
        end_year, end_month = _next_month(now_local.year, now_local.month)
        start_year, start_month = now_local.year, now_local.month
    else:
        end_year, end_month = now_local.year, now_local.month
        start_year, start_month = _prev_month(now_local.year, now_local.month)

    start_local = _midnight_of_pay_day(start_year, start_month, pay_day, tz)
    end_local = _midnight_of_pay_day(end_year, end_month, pay_day, tz)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def _next_month(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month == 12 else (year, month + 1)


def _prev_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _midnight_of_pay_day(year: int, month: int, pay_day: int, tz) -> datetime:
    last = calendar.monthrange(year, month)[1]
    effective = min(pay_day, last)
    return datetime(year, month, effective, tzinfo=tz)
