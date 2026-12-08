import pytest

from funnel_mcp.access import Lists, level, read_lists

L = Lists(pilot=frozenset({"ana@example.com"}), privileged=frozenset({"boss@example.com"}))
D = ["example.com"]


def c(email, verified="true"):
    return {"email": email, "email_verified": verified}


def test_levels():
    assert level(c("ana@example.com"), L, D) == "member"
    assert level(c("boss@example.com"), L, D) == "privileged"
    assert level(c("bob@example.com"), L, D) == "outside_pilot"


@pytest.mark.parametrize("claims", [
    None, c("ana@example.com", "false"), c("ana@example.com", 1),
    c("x@evil-example.com"), c("x@example.com.evil.io"), c("no-at-sign"),
])
def test_fails_closed(claims):
    assert level(claims, L, D) == "outside_domain"


def test_no_pilot_means_whole_domain():
    assert level(c("bob@example.com"), Lists(None, frozenset()), D) == "member"


def test_missing_list_variable_refuses_to_start():
    with pytest.raises(RuntimeError, match="ALLOWED_EMAILS"):
        read_lists({"PRIVILEGED_EMAILS": ""})
    assert read_lists({"ALLOWED_EMAILS": "", "PRIVILEGED_EMAILS": ""}).pilot is None
