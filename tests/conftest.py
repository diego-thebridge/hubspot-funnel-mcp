from datetime import datetime, timezone

import pytest

from funnel_mcp import cache, demo_data, hubspot, timeutil, tools

FROZEN = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)  # a Monday


@pytest.fixture(autouse=True)
def demo_mode(monkeypatch):
    """Every test runs in demo mode, at a fixed instant, with a fresh client."""
    monkeypatch.delenv("HUBSPOT_TOKEN", raising=False)
    monkeypatch.delenv("FUNNEL_CONFIG", raising=False)
    for mod in (timeutil, tools, demo_data, cache):
        monkeypatch.setattr(mod, "now_utc", lambda: FROZEN)
    hubspot.reset_client()
    yield
    hubspot.reset_client()
