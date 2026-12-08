import httpx
import pytest

from funnel_mcp.hubspot import (
    HubSpotClient,
    SearchTooLarge,
    apply_filters,
    normalize_date_filters,
    with_429_retry,
)


def deal(**props):
    return {"id": "1", "properties": props}


def test_apply_filters_operators():
    deals = [deal(a="x", t="2026-07-10T10:00:00Z"), deal(a="y"), deal(a="TEST thing")]
    assert len(apply_filters(deals, [{"propertyName": "a", "operator": "IN", "values": ["x", "y"]}])) == 2
    assert len(apply_filters(deals, [{"propertyName": "t", "operator": "GTE", "value": "2026-07-10"}])) == 1
    assert len(apply_filters(deals, [{"propertyName": "t", "operator": "NOT_HAS_PROPERTY"}])) == 2
    no_test = {"propertyName": "a", "operator": "NOT_CONTAINS_TOKEN", "value": "test"}
    assert len(apply_filters(deals, [no_test])) == 2


def test_dates_become_epoch_millis():
    f = normalize_date_filters([{"propertyName": "createdate", "operator": "GTE", "value": "2026-07-20"},
                                {"propertyName": "dealname", "operator": "EQ", "value": "x"}])
    assert isinstance(f[0]["value"], int) and f[1]["value"] == "x"


def test_retry_only_on_429_and_honours_retry_after():
    responses = iter([httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200)])
    slept = []
    r = with_429_retry(lambda: next(responses), sleep=slept.append)
    assert r.status_code == 200 and slept == [3]
    r = with_429_retry(lambda: httpx.Response(500), sleep=slept.append)
    assert r.status_code == 500 and slept == [3]


def _client(handler):
    return HubSpotClient("t", http=httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler)))


def test_search_paginates():
    def handler(req):
        after = __import__("json").loads(req.content).get("after")
        if after is None:
            page = {"total": 2, "results": [{"id": "1"}], "paging": {"next": {"after": "1"}}}
            return httpx.Response(200, json=page)
        return httpx.Response(200, json={"total": 2, "results": [{"id": "2"}]})
    assert [d["id"] for d in _client(handler).search_deals([], ["dealname"])] == ["1", "2"]


def test_search_over_limit_raises_useful_error():
    c = _client(lambda req: httpx.Response(200, json={"total": 12000, "results": []}))
    with pytest.raises(SearchTooLarge, match="shorter period"):
        c.search_deals([], [])


def test_too_many_filters_rejected_before_calling_hubspot():
    c = _client(lambda req: pytest.fail("should not call"))
    with pytest.raises(ValueError, match="allows 6"):
        c.search_deals([{"propertyName": "a", "operator": "EQ", "value": "1"}] * 7, [])
