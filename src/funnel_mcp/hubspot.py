"""Thin, read-only HubSpot client, plus a demo client with the same interface.

The tools never know which one they are talking to. That is what lets every
tool run (and be tested) without credentials.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from funnel_mcp import config
from funnel_mcp.timeutil import ISO, parse_ts, to_epoch_millis

API = "https://api.hubapi.com"
PAGE_SIZE = 200
# The Search API stops paginating at 10,000 results and answers 400 without
# saying why. We check `total` on the first page and raise a useful error.
SEARCH_LIMIT = 10_000
# HubSpot's limit of filters inside one filter group.
MAX_FILTERS_PER_GROUP = 6
# Waits between retries on 429. The limit you hit is the per-second Search API
# limit, not the daily quota: from a cloud runner close to HubSpot, chained
# requests take milliseconds and trip it easily.
RETRY_WAITS = (1, 2, 4, 8)


class SearchTooLarge(RuntimeError):
    pass


class Client(Protocol):
    mode: str

    def search_deals(self, filters: list[dict], properties: list[str]) -> list[dict]: ...
    def owners(self) -> dict[str, str]: ...
    def property_labels(self, object_type: str, prop: str) -> dict[str, str]: ...


def get(obj: dict, prop: str | None) -> Any:
    return obj.get("properties", {}).get(prop) if prop else None


def with_429_retry(send: Callable[[], httpx.Response], sleep=time.sleep) -> httpx.Response:
    """Retry only on 429. Any other error is a bad query or an outage, and
    retrying would just delay seeing it. `Retry-After` wins when present."""
    r = send()
    for wait in RETRY_WAITS:
        if r.status_code != 429:
            return r
        ra = r.headers.get("Retry-After", "")
        sleep(int(ra) if ra.isdigit() else wait)
        r = send()
    return r


def normalize_date_filters(filters: list[dict]) -> list[dict]:
    """Turn date-looking filter values into epoch millis (see timeutil rule 2)."""
    cfg = config.load_config()
    date_only = set(cfg.get("date_only_properties") or [])
    from zoneinfo import ZoneInfo

    zone = ZoneInfo(cfg["timezone"])
    out = []
    for f in filters:
        v = f.get("value")
        if isinstance(v, str) and ISO.match(v):
            f = {**f, "value": to_epoch_millis(v, date_only=f["propertyName"] in date_only, zone=zone)}
        out.append(f)
    return out


class HubSpotClient:
    mode = "live"

    def __init__(self, token: str, http: httpx.Client | None = None) -> None:
        self._http = http or httpx.Client(
            base_url=API, headers={"Authorization": f"Bearer {token}"}, timeout=30
        )
        self._labels: dict[tuple[str, str], dict[str, str]] = {}

    def search_deals(self, filters: list[dict], properties: list[str]) -> list[dict]:
        group = normalize_date_filters(filters)
        if len(group) > MAX_FILTERS_PER_GROUP:
            raise ValueError(
                f"{len(group)} filters in one group; HubSpot allows {MAX_FILTERS_PER_GROUP}. "
                "Trim `exclusions` in your config."
            )
        body: dict = {"filterGroups": [{"filters": group}], "properties": properties,
                      "limit": PAGE_SIZE}
        results: list[dict] = []
        while True:
            r = with_429_retry(lambda b=body: self._http.post("/crm/v3/objects/deals/search", json=b))
            r.raise_for_status()
            data = r.json()
            if not results and (data.get("total") or 0) > SEARCH_LIMIT:
                raise SearchTooLarge(
                    f"Query matches {data['total']} deals; the Search API pages only "
                    f"{SEARCH_LIMIT}. Use a shorter period."
                )
            results.extend(data.get("results", []))
            after = data.get("paging", {}).get("next", {}).get("after")
            if not after:
                return results
            body = {**body, "after": after}

    def owners(self) -> dict[str, str]:
        """owner_id → display name, resolved live and never stored.

        Names of people don't belong in a repo or a cache table; a table of ids,
        on the other hand, is useless in a conversation. The compromise: the
        name exists only for the life of the response. Without the
        `crm.objects.owners.read` scope this returns {} instead of failing.
        """
        names: dict[str, str] = {}
        params: dict = {"limit": 100}
        while True:
            r = with_429_retry(lambda p=params: self._http.get("/crm/v3/owners", params=p))
            if r.status_code >= 400:
                return {}
            data = r.json()
            for o in data.get("results", []):
                full = f"{o.get('firstName') or ''} {o.get('lastName') or ''}".strip()
                names[str(o["id"])] = full or o.get("email") or str(o["id"])
            after = data.get("paging", {}).get("next", {}).get("after")
            if not after:
                return names
            params = {**params, "after": after}

    def property_labels(self, object_type: str, prop: str) -> dict[str, str]:
        """Internal enum value → visible label. They differ more often than you'd
        think, and filtering by the label matches nothing, silently."""
        key = (object_type, prop)
        if key not in self._labels:
            r = self._http.get(f"/crm/v3/properties/{object_type}/{prop}")
            if r.status_code >= 400:
                return {}  # not cached: a missing scope may be fixed later
            self._labels[key] = {o["value"]: o["label"].strip()
                                 for o in r.json().get("options", [])}
        return self._labels[key]


class DemoClient:
    """Same interface, backed by synthetic deals (see demo_data.py)."""

    mode = "demo"

    def __init__(self, deals: list[dict], owners: dict[str, str], labels: dict[str, dict] | None = None):
        self._deals = deals
        self._owners = owners
        self._labels = labels or {}

    def search_deals(self, filters: list[dict], properties: list[str]) -> list[dict]:
        return apply_filters(self._deals, filters)

    def owners(self) -> dict[str, str]:
        return dict(self._owners)

    def property_labels(self, object_type: str, prop: str) -> dict[str, str]:
        return self._labels.get(prop, {})


def _cmp_value(v):
    t = parse_ts(v) if isinstance(v, str) and ISO.match(v) else None
    return t if t else v


def apply_filters(objs: list[dict], filters: list[dict]) -> list[dict]:
    """The subset of HubSpot search operators the tools use, for demo mode."""
    out = []
    for o in objs:
        ok = True
        for f in filters:
            v, op = get(o, f["propertyName"]), f["operator"]
            if op == "EQ":
                ok = v == f["value"]
            elif op == "NEQ":
                ok = v != f["value"]
            elif op == "IN":
                ok = v in f["values"]
            elif op == "NOT_IN":
                ok = v not in f["values"]
            elif op in ("GT", "GTE", "LT", "LTE"):
                if v in (None, ""):
                    ok = False
                else:
                    a, b = _cmp_value(v), _cmp_value(f["value"])
                    ok = {"GT": a > b, "GTE": a >= b, "LT": a < b, "LTE": a <= b}[op]
            elif op == "HAS_PROPERTY":
                ok = v not in (None, "")
            elif op == "NOT_HAS_PROPERTY":
                ok = v in (None, "")
            elif op == "CONTAINS_TOKEN":
                ok = f["value"].lower() in str(v or "").lower()
            elif op == "NOT_CONTAINS_TOKEN":
                ok = f["value"].lower() not in str(v or "").lower()
            else:
                raise ValueError(f"operator {op} not supported in demo mode")
            if not ok:
                break
        if ok:
            out.append(o)
    return out


_client: Client | None = None


def client() -> Client:
    global _client
    if _client is None:
        token = config.hubspot_token()
        if token:
            _client = HubSpotClient(token)
        else:
            from funnel_mcp.demo_data import build_demo_client

            _client = build_demo_client()
    return _client


def reset_client() -> None:
    """For tests and for switching mode inside one process."""
    global _client
    _client = None
    config.load_config.cache_clear()
