"""Local wall-clock <-> UTC with explicit DST handling.

Schedules are stored as local time + IANA zone; instants are stored in UTC plus
the offset in force at the time, so a dose logged in Tokyo and read in Chicago
still reads correctly.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc


def fmt_utc(dt: datetime) -> str:
    dt = dt.astimezone(UTC)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def now_utc() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Stamp:
    occurred_at_utc: str
    tz_offset_minutes: int
    tz_name: str
    local_date: str
    local_time: str
    warnings: tuple[str, ...] = ()

    def columns(self) -> dict:
        return {
            "occurred_at_utc": self.occurred_at_utc,
            "tz_offset_minutes": self.tz_offset_minutes,
            "tz_name": self.tz_name,
            "local_date": self.local_date,
            "local_time": self.local_time,
        }


def resolve(local_naive: datetime, tz_name: str) -> Stamp:
    """Interpret a naive local datetime in tz_name.

    DST edge cases are reported, never silently shifted:
      ambiguous_local_time    - fall-back hour, occurs twice. The datetime's own
                                ``fold`` picks the occurrence (0 = first, the
                                default for typed input; 1 = second, which is what
                                ``astimezone`` produces for a real instant in it)
      nonexistent_local_time  - spring-forward gap, wall clock never happened
    """
    fold = getattr(local_naive, "fold", 0)
    if local_naive.tzinfo is not None:
        local_naive = local_naive.replace(tzinfo=None)
    local_naive = local_naive.replace(fold=0)
    tz = ZoneInfo(tz_name)
    first = local_naive.replace(tzinfo=tz, fold=0)
    second = local_naive.replace(tzinfo=tz, fold=1)
    warnings: list[str] = []
    if first.utcoffset() != second.utcoffset():
        warnings.append("ambiguous_local_time")
    chosen = second if fold else first
    instant = chosen.astimezone(UTC)
    if instant.astimezone(tz).replace(tzinfo=None) != local_naive:
        warnings.append("nonexistent_local_time")
    offset = chosen.utcoffset() or timedelta(0)
    return Stamp(
        occurred_at_utc=fmt_utc(instant),
        tz_offset_minutes=int(offset.total_seconds() // 60),
        tz_name=tz_name,
        local_date=local_naive.strftime("%Y-%m-%d"),
        local_time=local_naive.strftime("%H:%M:%S"),
        warnings=tuple(warnings),
    )


def stamp_at(instant: datetime, tz_name: str) -> Stamp:
    """Stamp for a real instant (an aware datetime), read in tz_name.

    Unlike ``resolve`` there is nothing to guess: an instant inside the repeated
    fall-back hour keeps its own offset instead of being moved to the first pass.
    """
    if instant.tzinfo is None:
        raise ValueError("stamp_at needs an aware datetime; use resolve() for wall clock")
    local = instant.astimezone(ZoneInfo(tz_name))
    return resolve(local, tz_name)


def parse_local(text: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"unrecognised local datetime: {text!r}")


def day_range(start: str, end: str) -> list[str]:
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    if d1 < d0:
        raise ValueError("end date precedes start date")
    out = []
    while d0 <= d1:
        out.append(d0.isoformat())
        d0 += timedelta(days=1)
    return out
