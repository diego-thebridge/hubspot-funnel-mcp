"""Time handling. Small module, most of the subtle bugs live here.

Three rules, each learned from numbers that silently didn't match the team's:

1. **Weeks cut at local midnight, not UTC.** If the sales team reports
   Monday-to-Sunday in Madrid and you cut in UTC, your weekly counts are off by
   a few deals forever and nobody trusts the tool.
2. **HubSpot `date` properties are calendar days, not instants.** They are
   stored at exactly midnight UTC. Converting them to local time moves them a
   whole day back and shifts entire cohorts without an error.
3. **Compare cohorts at the same age** ("maturity"). A window that ends today
   contains deals created yesterday that haven't had time to win or lose, which
   inflates open deals and deflates both conversion and loss.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}([T ].*)?$")


def now_utc() -> datetime:
    """Single clock for the whole package (tests patch this)."""
    return datetime.now(timezone.utc)


def parse_ts(value) -> datetime | None:
    """Parse what HubSpot returns: ISO datetimes, bare dates or epoch millis."""
    if value in (None, ""):
        return None
    s = str(value).strip()
    if s.isdigit():
        return datetime.fromtimestamp(int(s) / 1000, tz=timezone.utc)
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def to_epoch_millis(value: str, *, date_only: bool, zone: ZoneInfo) -> int:
    """"2026-07-05" → epoch millis for a HubSpot search filter.

    Naive values are local midnight, except `date` properties, which HubSpot
    stores at midnight UTC (and rejects with a 400 if you send "YYYY-MM-DD").
    """
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc if date_only else zone)
    return int(t.timestamp() * 1000)


def local_today(zone: ZoneInfo) -> datetime:
    """Today at 00:00 in the configured zone (aware)."""
    n = now_utc().astimezone(zone)
    return n.replace(hour=0, minute=0, second=0, microsecond=0)


def week_start(day: datetime) -> datetime:
    """Monday 00:00 of the week containing `day` (keeps its tz)."""
    d = day.replace(hour=0, minute=0, second=0, microsecond=0)
    return d - timedelta(days=d.weekday())


def mature_windows(today: datetime, period_days: int, maturity_days: int):
    """Current and previous cohort windows, both ending `maturity_days` ago."""
    end = today - timedelta(days=maturity_days)
    current = (end - timedelta(days=period_days), end)
    previous = (end - timedelta(days=2 * period_days), end - timedelta(days=period_days))
    return current, previous


def within_horizon(start, end, days: int) -> bool:
    """Did `end` happen within `days` of `start`?

    Compared by *day*, not instant: `date` properties arrive without a time and
    land at midnight, while `createdate` carries the real hour. A deal created
    at 14:00 that reached a date-only stage the same day yields -14h, which is
    legitimate. Only an end on an earlier *day* is impossible (data entry noise)
    and is discarded rather than counted as a conversion.
    """
    s, e = parse_ts(start), parse_ts(end)
    if not s or not e:
        return False
    if e.date() < s.date():
        return False
    return (e - s) <= timedelta(days=days)


def iso_day(d: datetime | date) -> str:
    return d.strftime("%Y-%m-%d")
