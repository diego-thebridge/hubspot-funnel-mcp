from funnel_mcp import hubspot, tools
from funnel_mcp.hubspot import DemoClient

E = "hs_v2_date_entered_"  # demo template prefix
Q, D, P, W, L = "900101", "900102", "900103", "900104", "900105"


def _deal(i, created, stage, **entered):
    props = {"dealname": f"Deal {i}", "pipeline": "800001", "dealstage": stage,
             "createdate": created, "hubspot_owner_id": "1"}
    for sid, ts in entered.items():
        props[E + sid] = ts
    return {"id": str(i), "properties": props}


def test_reach_uses_entry_timestamps_not_current_stage():
    # Won on day 3, later moved back to "lost" by hand: still a win in its cohort.
    d = _deal(1, "2026-10-01T10:00:00Z", L, **{D: "2026-10-02T10:00:00Z", W: "2026-10-04T10:00:00Z"})
    assert tools._is_won(d, 14)
    assert tools._reached_index(d, 14) == 3  # skipped "proposal", still counts as passed


def test_outcome_after_horizon_is_not_counted():
    d = _deal(1, "2026-10-01T10:00:00Z", W, **{W: "2026-10-30T10:00:00Z"})
    assert not tools._is_won(d, 14)


def test_funnel_stages_are_monotonic_and_exclude_test_deals():
    r = tools.funnel_snapshot()
    reached = [s["reached"] for s in r["current"]["stages"]]
    assert reached == sorted(reached, reverse=True)
    assert reached[0] == r["current"]["created"] > 0
    assert "DEMO MODE" in r["data_source"]


def test_loss_reasons_flags_the_planted_price_wave():
    r = tools.loss_reasons()
    alerts = [f["family"] for f in r["families"] if f["signal"] == "alert"]
    assert alerts == ["price"]
    price = next(f for f in r["families"] if f["family"] == "price")
    assert price["share_deviation_points"] > 0
    assert r["baseline"]["weekly_cohorts"] == 8
    assert all(d["reason"] != d["internal_value"] for d in r["detail_by_reason"])  # labels resolved


def test_owner_performance_flags_only_what_the_data_supports():
    r = tools.owner_performance()
    by = {o["owner"]: o["verdict"] for o in r["owners"]}
    assert by["Morgan Reyes"] == "below team"
    assert sum(v == "below team" for v in by.values()) == 1
    small = [o for o in r["owners"] if o["deals"] < r["min_deals"]]
    assert all(o["verdict"] == "not enough data" for o in small)


def test_stalled_deals_lists_recoverable_and_summarises_zombies():
    r = tools.stalled_deals()
    assert r["deals"] and all(7 <= d["days_without_activity"] <= 90 for d in r["deals"])
    assert r["never_touched"] > 0
    assert r["abandoned"]["total"] > 0 and r["abandoned"]["oldest_days"] > 90
    assert not any("TEST" in d["name"] for d in r["deals"])


def test_weekly_summary_adds_up():
    r = tools.weekly_summary(weeks_ago=1)
    for k in ("this_week", "previous_week"):
        s = r[k]
        assert s["created"] == s["won_so_far"] + s["lost_so_far"] + s["open"]


def test_segment_filter(monkeypatch):
    all_ = tools.funnel_snapshot()["current"]["created"]
    starter = tools.funnel_snapshot(segment="Starter")["current"]["created"]
    assert 0 < starter < all_


def test_tools_work_against_any_client(monkeypatch):
    monkeypatch.setattr(hubspot, "_client", DemoClient([], {}))
    r = tools.loss_reasons()
    assert r["created"] == 0 and r["overall"]["loss_pct"] is None


def test_three_wins_out_of_three_is_not_a_verdict(monkeypatch):
    created = "2026-10-20T10:00:00Z"  # inside the default mature window
    deals = [_deal(i, created, W, **{W: "2026-10-22T10:00:00Z"}) for i in range(3)]
    for d in deals:
        d["properties"]["hubspot_owner_id"] = "star"
    deals += [_deal(10 + i, created, L) for i in range(40)]
    monkeypatch.setattr(hubspot, "_client", DemoClient(deals, {"star": "Lucky Star"}))
    by = {o["owner"]: o for o in tools.owner_performance()["owners"]}
    assert by["Lucky Star"]["win_rate_pct"] == 100.0
    assert by["Lucky Star"]["verdict"] == "not enough data"
