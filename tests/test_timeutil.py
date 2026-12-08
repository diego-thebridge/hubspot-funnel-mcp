from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from funnel_mcp.timeutil import mature_windows, to_epoch_millis, week_start, within_horizon

MADRID = ZoneInfo("Europe/Madrid")


def test_date_only_properties_cut_at_utc_midnight():
    utc = to_epoch_millis("2026-07-20", date_only=True, zone=MADRID)
    local = to_epoch_millis("2026-07-20", date_only=False, zone=MADRID)
    assert utc == int(datetime(2026, 7, 20, tzinfo=timezone.utc).timestamp() * 1000)
    assert utc - local == 2 * 3600 * 1000  # Madrid is UTC+2 in July


def test_same_day_date_only_stage_counts_even_if_earlier_hour():
    assert within_horizon("2026-07-20T14:00:00Z", "2026-07-20", 14)


def test_end_on_an_earlier_day_is_noise_not_a_conversion():
    assert not within_horizon("2026-07-20T14:00:00Z", "2026-07-19T23:00:00Z", 14)


def test_outside_horizon():
    assert not within_horizon("2026-07-01T10:00:00Z", "2026-07-16T10:00:01Z", 14)
    assert within_horizon("2026-07-01T10:00:00Z", "2026-07-15T10:00:00Z", 14)


def test_mature_windows_end_maturity_days_ago():
    today = datetime(2026, 12, 7, tzinfo=MADRID)
    (cs, ce), (ps, pe) = mature_windows(today, 28, 14)
    assert (today - ce).days == 14 and (ce - cs).days == 28 and pe == cs and (pe - ps).days == 28


def test_week_starts_on_monday_local():
    d = datetime(2026, 12, 10, 15, tzinfo=MADRID)  # Thursday
    assert week_start(d) == datetime(2026, 12, 7, tzinfo=MADRID)
