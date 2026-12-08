from datetime import timedelta

from conftest import FROZEN

from funnel_mcp import cache
from funnel_mcp.cache import ResponseCache, question_key, with_freshness


def tool(period_days: int = 28, segment: str | None = None) -> dict:
    tool.calls += 1
    return {"n": tool.calls}


def test_defaults_make_the_same_question():
    assert question_key(tool, (), {}, "d") == question_key(tool, (28,), {"segment": None}, "d")
    assert question_key(tool, (), {}, "d") != question_key(tool, (), {}, "e")


def test_cache_hit_reports_age(monkeypatch):
    tool.calls = 0
    wrapped = with_freshness(tool, ResponseCache(15))
    first = wrapped()
    monkeypatch.setattr(cache, "now_utc", lambda: FROZEN + timedelta(minutes=5))
    second = wrapped()
    assert first["n"] == second["n"] == 1 and second["age_minutes"] == 5
    monkeypatch.setattr(cache, "now_utc", lambda: FROZEN + timedelta(minutes=20))
    assert wrapped()["n"] == 2  # expired


def test_without_cache_still_stamps_freshness():
    tool.calls = 0
    r = with_freshness(tool)()
    assert r["age_minutes"] == 0 and r["data_as_of"].startswith("2026-12-07T11:00")
