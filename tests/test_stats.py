import pytest

from funnel_mcp.stats import wilson


def test_wilson_known_value():
    lo, hi = wilson(5, 10, 0.95)
    assert lo == pytest.approx(0.2366, abs=1e-3) and hi == pytest.approx(0.7634, abs=1e-3)


def test_wilson_stays_in_bounds_at_small_n():
    lo, hi = wilson(0, 3)
    assert lo == 0.0 and 0 < hi < 1


def test_wilson_empty_and_bad_confidence():
    assert wilson(0, 0) is None
    with pytest.raises(ValueError):
        wilson(1, 2, 0.8)
