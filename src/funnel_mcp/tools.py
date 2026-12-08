"""The analytical tools.

Design rule: each tool answers one *business question* end to end. None of them
mirrors an endpoint, and none lets the model write a query. The model chooses
which question to ask and how to explain the answer; the code decides what a
"conversion" or a "loss" is, the same way every time.

Docstrings are the interface with the model, so they say what the numbers mean
and how not to misread them.
"""

from __future__ import annotations

from datetime import timedelta
from statistics import mean
from zoneinfo import ZoneInfo

from funnel_mcp import config
from funnel_mcp.hubspot import client, get
from funnel_mcp.stats import wilson
from funnel_mcp.timeutil import (
    iso_day,
    local_today,
    mature_windows,
    now_utc,
    parse_ts,
    week_start,
    within_horizon,
)

LOW_VOLUME = 30  # below this many deals in a cohort, the tools say so


# ------------------------------------------------------------------ helpers
def _cfg() -> dict:
    return config.load_config()


def _zone() -> ZoneInfo:
    return ZoneInfo(_cfg()["timezone"])


def _base_filters(segment: str | None = None) -> list[dict]:
    cfg = _cfg()
    filters = [{"propertyName": "pipeline", "operator": "EQ", "value": cfg["pipeline"]["id"]}]
    filters += list(cfg.get("exclusions") or [])
    if segment:
        seg_prop = config.prop("segment")
        if not seg_prop:
            raise ValueError("segment filtering needs properties.segment in the config")
        filters.append({"propertyName": seg_prop, "operator": "EQ", "value": segment})
    return filters


def _created_between(start, end) -> list[dict]:
    return [
        {"propertyName": "createdate", "operator": "GTE", "value": start.isoformat()},
        {"propertyName": "createdate", "operator": "LT", "value": end.isoformat()},
    ]


def _props() -> list[str]:
    cfg = _cfg()
    names = ["dealname", "dealstage", "createdate", "closedate"]
    names += [v for k, v in cfg["properties"].items() if k != "stage_entered_template" and v]
    names += [config.entered_prop(s) for s in cfg["pipeline"]["stages"]]
    return sorted(set(names))


def _with_source(result: dict) -> dict:
    """Every answer says where its numbers come from. In demo mode the warning
    is impossible to miss, so nobody (human or model) mistakes it for real data."""
    if client().mode == "demo":
        result["data_source"] = (
            "DEMO MODE — synthetic data, not a real CRM. Set HUBSPOT_TOKEN and "
            "FUNNEL_CONFIG to use your HubSpot portal."
        )
    else:
        result["data_source"] = "HubSpot API (read-only)"
    return result


def _maturity() -> int:
    return int(_cfg()["windows"]["maturity_days"])


def _reached_index(deal: dict, horizon: int) -> int:
    """Deepest funnel stage the deal entered within `horizon` days of creation.

    Uses the "date entered stage" timestamps, never the current `dealstage`:
    stage is overwritten, timestamps are not. A deal that jumped a stage still
    counts as having passed through it.
    """
    funnel = _cfg()["pipeline"]["funnel"]
    created = get(deal, "createdate")
    idx = 0  # every deal in the pipeline is at least in the first stage
    for i, stage in enumerate(funnel):
        ts = get(deal, config.entered_prop(stage))
        if ts and within_horizon(created, ts, horizon):
            idx = max(idx, i)
    return idx


def _is_won(deal: dict, horizon: int) -> bool:
    won = _cfg()["pipeline"]["won_stage"]
    return _reached_index(deal, horizon) == len(_cfg()["pipeline"]["funnel"]) - 1 or (
        not get(deal, config.entered_prop(won))
        and get(deal, "dealstage") == config.stage_id(won)
        and within_horizon(get(deal, "createdate"), get(deal, "closedate"), horizon)
    )


def _is_lost(deal: dict, horizon: int) -> bool:
    lost = _cfg()["pipeline"]["lost_stage"]
    ts = get(deal, config.entered_prop(lost))
    if not ts and get(deal, "dealstage") == config.stage_id(lost):
        ts = get(deal, "closedate")
    return bool(ts) and within_horizon(get(deal, "createdate"), ts, horizon)


def _in(deal: dict, start, end) -> bool:
    t = parse_ts(get(deal, "createdate"))
    return t is not None and start <= t < end


def _pct(a: int, b: int) -> float | None:
    return round(a / b * 100, 1) if b else None


def _window(start, end) -> dict:
    return {"from": iso_day(start), "to": iso_day(end - timedelta(days=1))}


# ------------------------------------------------------------------ tools
def stalled_deals(
    days_without_activity: int = 7,
    abandon_after_days: int | None = None,
    segment: str | None = None,
) -> dict:
    """Open deals with no logged activity for at least N days (default 7).

    `deals` lists only the RECOVERABLE ones — stalled between N and
    `abandon_after_days` (default from config, typically 90) — most stalled
    first, with owner name, stage and whether anyone ever touched them.
    Older ones are pipeline zombies: summarised in `abandoned`, not listed,
    because mixing them in buries what can still be saved. Suggest cleaning
    them up in the CRM rather than reviewing them every morning.
    """
    cfg = _cfg()
    abandon = int(abandon_after_days or cfg["windows"]["abandon_after_days"])
    now = now_utc()
    cutoff = (now - timedelta(days=days_without_activity)).isoformat()
    open_ids = config.open_stage_ids()
    last = config.prop("last_activity")
    stage_filter = {"propertyName": "dealstage", "operator": "IN", "values": open_ids}

    # Two queries, because a range filter never matches an empty property:
    # deals nobody ever touched would otherwise be invisible — and they are
    # usually the most urgent ones.
    touched = client().search_deals(
        [*_base_filters(segment), stage_filter,
         {"propertyName": last, "operator": "LT", "value": cutoff}], _props())
    never = client().search_deals(
        [*_base_filters(segment), stage_filter,
         {"propertyName": last, "operator": "NOT_HAS_PROPERTY"},
         {"propertyName": "createdate", "operator": "LT", "value": cutoff}], _props())

    names = client().owners()
    items = []
    for d, never_touched in [(d, False) for d in touched] + [(d, True) for d in never]:
        ref = parse_ts(get(d, "createdate") if never_touched else get(d, last))
        items.append({
            "deal_id": d["id"],
            "name": get(d, "dealname"),
            "stage": config.stage_name(get(d, "dealstage")),
            "owner": names.get(str(get(d, config.prop("owner")))) or get(d, config.prop("owner")),
            "segment": get(d, config.prop("segment")),
            "days_without_activity": (now - ref).days if ref else None,
            "never_touched": never_touched,
        })
    items.sort(key=lambda x: -(x["days_without_activity"] or 0))
    recoverable = [i for i in items if (i["days_without_activity"] or 0) <= abandon]
    zombies = [i for i in items if (i["days_without_activity"] or 0) > abandon]
    return _with_source({
        "threshold_days": days_without_activity,
        "abandon_after_days": abandon,
        "total": len(recoverable),
        "never_touched": sum(i["never_touched"] for i in recoverable),
        "deals": recoverable,
        "abandoned": {
            "total": len(zombies),
            "oldest_days": max((z["days_without_activity"] for z in zombies), default=None),
        },
    })


def weekly_summary(weeks_ago: int = 0, segment: str | None = None) -> dict:
    """Deals created in a Monday–Sunday week (local time zone of the config),
    with how many of them are already won, lost or still open, next to the
    previous week. `weeks_ago=0` is the current, incomplete week.

    This is a raw snapshot, not a mature cohort: recent deals haven't had time
    to close. For conversion rates you can compare, use `funnel_snapshot`.
    """
    this_week = week_start(local_today(_zone())) - timedelta(weeks=weeks_ago)
    prev_week = this_week - timedelta(weeks=1)
    end = this_week + timedelta(weeks=1)
    deals = client().search_deals(
        [*_base_filters(segment), *_created_between(prev_week, end)], _props())
    won, lost = config.stage_id(_cfg()["pipeline"]["won_stage"]), config.stage_id(
        _cfg()["pipeline"]["lost_stage"])

    def summary(start, stop) -> dict:
        cohort = [d for d in deals if _in(d, start, stop)]
        w = sum(get(d, "dealstage") == won for d in cohort)
        lo = sum(get(d, "dealstage") == lost for d in cohort)
        return {"created": len(cohort), "won_so_far": w, "lost_so_far": lo,
                "open": len(cohort) - w - lo}

    return _with_source({
        "week": _window(this_week, end),
        "this_week": summary(this_week, end),
        "previous_week": summary(prev_week, this_week),
        "note": "Cohorts by creation date; outcomes are 'so far'. The current week is incomplete.",
    })


def funnel_snapshot(period_days: int = 28, segment: str | None = None) -> dict:
    """Stage-to-stage conversion for a mature cohort, against the previous one.

    The cohort is deals CREATED in a `period_days` window that ENDS
    `maturity_days` ago (config, typically 14). That lag is deliberate: every
    deal is measured at the same age, so the two windows are comparable. Each
    stage counts deals that reached it within that horizon, including deals
    that skipped it.

    Read `changes` to see which step moved; `biggest_drop` names the worst one.
    Don't treat small differences as news when `low_volume` is true.
    """
    horizon = _maturity()
    funnel = _cfg()["pipeline"]["funnel"]
    current, previous = mature_windows(local_today(_zone()), period_days, horizon)
    deals = client().search_deals(
        [*_base_filters(segment), *_created_between(previous[0], current[1])], _props())

    def measure(win) -> dict:
        cohort = [d for d in deals if _in(d, *win)]
        n = len(cohort)
        reached = [0] * len(funnel)
        for d in cohort:
            for i in range(_reached_index(d, horizon) + 1):
                reached[i] += 1
        stages = []
        for i, name in enumerate(funnel):
            stages.append({
                "stage": name,
                "reached": reached[i],
                "pct_of_created": _pct(reached[i], n),
                "step_conversion_pct": _pct(reached[i], reached[i - 1]) if i else None,
            })
        lost = sum(_is_lost(d, horizon) for d in cohort)
        return {"window": _window(*win), "created": n, "stages": stages,
                "lost_within_horizon": lost, "low_volume": n < LOW_VOLUME}

    cur, prev = measure(current), measure(previous)
    changes = []
    for i in range(1, len(funnel)):
        c, p = cur["stages"][i]["step_conversion_pct"], prev["stages"][i]["step_conversion_pct"]
        changes.append({
            "step": f"{funnel[i - 1]} → {funnel[i]}",
            "current_pct": c,
            "previous_pct": p,
            "delta_points": round(c - p, 1) if c is not None and p is not None else None,
        })
    drops = [c for c in changes if c["delta_points"] is not None]
    return _with_source({
        "maturity_days": horizon,
        "current": cur,
        "previous": prev,
        "changes": changes,
        "biggest_drop": min(drops, key=lambda c: c["delta_points"]) if drops else None,
        "overall_win_rate": {
            "current_pct": cur["stages"][-1]["pct_of_created"],
            "previous_pct": prev["stages"][-1]["pct_of_created"],
        },
    })


def loss_reasons(period_days: int = 28, segment: str | None = None) -> dict:
    """Why deals are lost: loss reasons grouped into families, for a mature
    cohort, against a baseline of the previous N weekly cohorts (config).

    Two numbers per family, and you need both:
    - `pct_of_created`: losses of that family over deals CREATED. Not over
      losses: over losses the families always add up to 100% and drag each
      other around (if ghosting is half of all losses, any move in it fakes a
      move in everything else).
    - `share_of_losses` vs `baseline_share`: whether the family gained weight
      *within* losses. When `overall.deviation_points` is large, every family
      rises or falls with it; a family whose share didn't move just rode the
      tide.

    Only call something an anomaly when `signal` is "alert" (enough volume AND
    over the threshold), and check its share before naming it a cause.
    Data lags by `maturity_days` on purpose; for what is happening this week,
    use `stalled_deals`.
    """
    cfg = _cfg()
    lr = cfg["loss_reasons"]
    horizon = _maturity()
    weeks = int(cfg["windows"]["baseline_weeks"])
    reason_prop = config.prop("loss_reason")
    index = {r: fam for fam, rs in lr["families"].items() for r in rs}
    families = list(lr["families"])

    current, _ = mature_windows(local_today(_zone()), period_days, horizon)
    base_start = current[0] - timedelta(weeks=weeks)
    deals = client().search_deals(
        [*_base_filters(segment), *_created_between(base_start, current[1])], _props())

    def group(win) -> dict:
        cohort = [d for d in deals if _in(d, *win)]
        lost = [d for d in cohort if _is_lost(d, horizon)]
        by_family = {f: 0 for f in families}
        by_reason: dict[str, int] = {}
        unmapped: set[str] = set()
        for d in lost:
            r = get(d, reason_prop) or "(empty)"
            fam = index.get(r)
            if fam is None:
                unmapped.add(r)
                fam = families[-1]  # last family is the catch-all
            by_family[fam] += 1
            by_reason[r] = by_reason.get(r, 0) + 1
        return {"created": len(cohort), "lost": len(lost), "by_family": by_family,
                "by_reason": by_reason, "unmapped": unmapped}

    now_g = group(current)
    base = [group((current[0] - timedelta(weeks=k + 1), current[0] - timedelta(weeks=k)))
            for k in range(weeks)]
    base = [b for b in base if b["created"]]

    def avg(values) -> float | None:
        values = [v for v in values if v is not None]
        return round(mean(values), 1) if values else None

    overall_now = _pct(now_g["lost"], now_g["created"])
    overall_base = avg(_pct(b["lost"], b["created"]) for b in base)
    out_families = []
    for f in families:
        n = now_g["by_family"][f]
        pct = _pct(n, now_g["created"])
        b_pct = avg(_pct(b["by_family"][f], b["created"]) for b in base)
        share = _pct(n, now_g["lost"])
        b_share = avg(_pct(b["by_family"][f], b["lost"]) for b in base)
        dev = round(pct - b_pct, 1) if pct is not None and b_pct is not None else None
        enough = n >= int(lr["min_volume"])
        over = dev is not None and dev >= float(lr["alert_threshold_points"])
        out_families.append({
            "family": f,
            "lost": n,
            "pct_of_created": pct,
            "baseline_pct": b_pct,
            "deviation_points": dev,
            "share_of_losses": share,
            "baseline_share": b_share,
            "share_deviation_points": (
                round(share - b_share, 1) if share is not None and b_share is not None else None),
            "enough_volume": enough,
            "signal": "alert" if enough and over else None,
        })
    out_families.sort(key=lambda x: -(x["pct_of_created"] or 0))

    labels = client().property_labels("deals", reason_prop)
    detail = sorted(
        ({"reason": labels.get(r, r), "internal_value": r,
          "family": index.get(r, families[-1]), "lost": n}
         for r, n in now_g["by_reason"].items()),
        key=lambda x: -x["lost"])

    return _with_source({
        "window": _window(*current),
        "maturity_days": horizon,
        "baseline": {"weekly_cohorts": len(base), "from": iso_day(base_start)},
        "created": now_g["created"],
        "lost_within_horizon": now_g["lost"],
        "overall": {"loss_pct": overall_now, "baseline_pct": overall_base,
                    "deviation_points": (round(overall_now - overall_base, 1)
                                         if overall_now is not None and overall_base is not None
                                         else None)},
        "families": out_families,
        "detail_by_reason": detail,
        "unmapped_reasons": sorted(now_g["unmapped"]),
        "low_volume": now_g["created"] < LOW_VOLUME,
    })


def owner_performance(period_days: int = 56, segment: str | None = None) -> dict:
    """Win rate per deal owner for a mature cohort, with a confidence interval,
    against the rest of the team. Restricted: it names people.

    `verdict` is the only field to repeat as a conclusion: "below team" or
    "above team" means the rest-of-team rate falls outside this person's
    interval; "not enough data" means no claim can be made, however striking
    the raw percentage looks. Never rank people by raw `win_rate_pct`.
    """
    cfg = _cfg()
    horizon = _maturity()
    conf = float(cfg["owners"]["confidence"])
    min_deals = int(cfg["owners"]["min_deals"])
    owner_prop = config.prop("owner")
    current, _ = mature_windows(local_today(_zone()), period_days, horizon)
    deals = client().search_deals(
        [*_base_filters(segment), *_created_between(*current)], _props())

    by_owner: dict[str, list[int]] = {}
    for d in deals:
        key = str(get(d, owner_prop) or "unassigned")
        stats = by_owner.setdefault(key, [0, 0])
        stats[0] += 1
        stats[1] += int(_is_won(d, horizon))
    total_n = sum(s[0] for s in by_owner.values())
    total_w = sum(s[1] for s in by_owner.values())
    names = client().owners()

    rows = []
    for oid, (n, w) in by_owner.items():
        rest_n, rest_w = total_n - n, total_w - w
        rest = rest_w / rest_n if rest_n else None
        ci = wilson(w, n, conf)
        if n < min_deals or ci is None or rest is None:
            verdict = "not enough data"
        elif rest < ci[0]:
            verdict = "above team"
        elif rest > ci[1]:
            verdict = "below team"
        else:
            verdict = "in line with team"
        rows.append({
            "owner": names.get(oid, oid),
            "deals": n,
            "won": w,
            "win_rate_pct": _pct(w, n),
            "interval_pct": [round(ci[0] * 100, 1), round(ci[1] * 100, 1)] if ci else None,
            "rest_of_team_pct": round(rest * 100, 1) if rest is not None else None,
            "verdict": verdict,
        })
    rows.sort(key=lambda r: -r["deals"])
    return _with_source({
        "window": _window(*current),
        "maturity_days": horizon,
        "confidence": conf,
        "min_deals": min_deals,
        "team": {"deals": total_n, "won": total_w, "win_rate_pct": _pct(total_w, total_n)},
        "owners": rows,
    })


TOOLS = (stalled_deals, weekly_summary, funnel_snapshot, loss_reasons, owner_performance)
