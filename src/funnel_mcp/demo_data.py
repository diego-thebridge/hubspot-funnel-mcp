"""Synthetic deals for demo mode.

Deterministic (fixed seed) but anchored to *today*, so the mature windows always
have data. It also plants two stories for the tools to find:

- "price" losses climb over the last ~7 weeks (loss_reasons should flag it);
- one rep converts clearly below the team (owner_performance should flag it,
  and should refuse to flag reps with too few deals).

Everything here is fictional: companies, people and ids.
"""

from __future__ import annotations

import random
from datetime import timedelta

from funnel_mcp import config
from funnel_mcp.hubspot import DemoClient
from funnel_mcp.timeutil import now_utc

SEED = 42
WEEKS = 30

OWNERS = {
    "71001": "Avery Stone",
    "71002": "Jordan Blake",
    "71003": "Riley Chen",
    "71004": "Sam Ortiz",
    "71005": "Taylor Kim",
    "71006": "Morgan Reyes",   # the under-performer
    "71007": "Casey Park",     # joined recently: too few deals to judge
}
WEAK_OWNER = "71006"
NEW_OWNER = "71007"


def NEW_OWNER_SINCE(now):  # noqa: N802 — joined four weeks before "today"
    return now - timedelta(weeks=4)

TIERS = ["Starter", "Growth", "Enterprise"]
_A = ["North", "Blue", "Bright", "Iron", "Silver", "Green", "Swift", "Atlas", "Nova", "Cedar"]
_B = ["wind", "field", "stone", "path", "bridge", "point", "works", "forge", "line", "gate"]
_C = ["Labs", "Systems", "Group", "Logistics", "Health", "Retail", "Studio", "Energy"]

REASONS = {  # internal value -> (label, base weight)
    "no_response": ("No response", 45),
    "price_too_high": ("Price too high", 10),
    "no_budget": ("No budget this year", 5),
    "later": ("Maybe later", 12),
    "next_quarter": ("Next quarter", 6),
    "competitor": ("Chose a competitor", 8),
    "missing_feature": ("Missing feature", 6),
    "wrong_profile": ("Not our customer profile", 4),
    "other": ("Other", 4),
}


def _iso(t) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def generate() -> list[dict]:
    cfg = config.load_config()
    stages = cfg["pipeline"]["stages"]
    tpl = cfg["properties"]["stage_entered_template"]
    entered = {name: tpl.format(stage_id=sid) for name, sid in stages.items()}

    now = now_utc().replace(minute=0, second=0, microsecond=0)
    day = (now - timedelta(weeks=WEEKS)).replace(hour=0)
    deals: list[dict] = []

    while day < now:
        # One RNG per calendar day: a given day always produces the same deals,
        # whatever "today" is. Running the demo tomorrow adds a day of history
        # instead of reshuffling the past.
        rnd = random.Random(f"{SEED}-{day.date().isoformat()}")
        did = int(day.strftime("%Y%m%d")) * 100
        per_day = rnd.randint(12, 18) if day.weekday() < 5 else rnd.randint(2, 5)
        for _ in range(per_day):
            did += 1
            created = day + timedelta(hours=rnd.randint(7, 20), minutes=rnd.randint(0, 59))
            if created >= now:
                continue
            age_days = (now - created).days
            owner = rnd.choice([o for o in OWNERS if o != NEW_OWNER])
            if created >= NEW_OWNER_SINCE(now) and rnd.random() < 0.05:
                owner = NEW_OWNER
            weak = owner == WEAK_OWNER
            price_wave = age_days < 45

            props: dict = {
                "dealname": f"{rnd.choice(_A)}{rnd.choice(_B)} {rnd.choice(_C)}",
                "pipeline": cfg["pipeline"]["id"],
                "createdate": _iso(created),
                "hubspot_owner_id": owner,
                "product_tier": rnd.choices(TIERS, weights=[5, 3, 2])[0],
                entered["qualified"]: _iso(created),
            }
            stage, t = "qualified", created
            outcome = None
            steps = ((("discovery", 0.60, 0, 4), ("proposal", 0.50, 1, 7), ("won", 0.25, 1, 8))
                     if weak else
                     (("discovery", 0.74, 0, 4), ("proposal", 0.64, 1, 7), ("won", 0.52, 1, 8)))
            for nxt, p, lo, hi in steps:
                if rnd.random() < p:
                    t2 = t + timedelta(days=rnd.randint(lo, hi), hours=rnd.randint(1, 8))
                    if t2 >= now:
                        break
                    stage, t = nxt, t2
                    props[entered[nxt]] = _iso(t)
                    if nxt == "won":
                        outcome = "won"
                else:
                    if rnd.random() < 0.88:
                        t2 = t + timedelta(days=rnd.randint(2, 20), hours=rnd.randint(1, 8))
                        if t2 < now:
                            stage, t, outcome = "lost", t2, "lost"
                            props[entered["lost"]] = _iso(t)
                            weights = {k: w for k, (_, w) in REASONS.items()}
                            if price_wave:
                                weights["price_too_high"] *= 3.0
                                weights["no_budget"] *= 2.0
                            props["loss_reason"] = rnd.choices(
                                list(weights), weights=list(weights.values()))[0]
                    break

            props["dealstage"] = stages[stage]
            if outcome:
                props["closedate"] = _iso(t)
            # Last activity: most deals have some; ~6% of open ones were never touched.
            if outcome or rnd.random() > 0.06:
                last = t + timedelta(days=rnd.randint(0, 25 if not outcome else 1))
                props["notes_last_updated"] = _iso(min(last, now - timedelta(hours=1)))
            deals.append({"id": str(did), "properties": props})
        day += timedelta(days=1)

    # A few test records that the configured exclusion must keep out.
    for i in range(6):
        deals.append({"id": f"9{i}", "properties": {
            "dealname": f"TEST - integration check {i}", "pipeline": cfg["pipeline"]["id"],
            "dealstage": stages["qualified"], "createdate": _iso(now - timedelta(days=20 + i)),
            "hubspot_owner_id": "71001", entered["qualified"]: _iso(now - timedelta(days=20 + i)),
        }})
    return deals


def build_demo_client() -> DemoClient:
    labels = {"loss_reason": {k: label for k, (label, _) in REASONS.items()}}
    return DemoClient(generate(), OWNERS, labels)
