import asyncio

import pytest

from funnel_mcp.server import build_server


def test_local_server_lists_the_five_tools():
    names = {t.name for t in asyncio.run(build_server("local").list_tools())}
    assert names == {"stalled_deals", "weekly_summary", "funnel_snapshot", "loss_reasons",
                     "owner_performance"}


def test_remote_refuses_demo_data():
    with pytest.raises(SystemExit, match="refusing to serve demo data"):
        build_server("remote", {})


def test_remote_lists_missing_variables():
    with pytest.raises(SystemExit, match="BASE_URL"):
        build_server("remote", {"HUBSPOT_TOKEN": "x"})
