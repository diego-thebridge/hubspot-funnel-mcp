import copy

import pytest

from funnel_mcp import config


def base():
    config.load_config.cache_clear()
    return copy.deepcopy(config.load_config())


def test_demo_config_is_valid():
    config.validate(base())


def test_reason_in_two_families_fails():
    cfg = base()
    cfg["loss_reasons"]["families"]["price"].append("no_response")
    with pytest.raises(ValueError, match="two families"):
        config.validate(cfg)


def test_funnel_must_end_with_won():
    cfg = base()
    cfg["pipeline"]["funnel"] = ["qualified", "discovery"]
    with pytest.raises(ValueError, match="end with the won"):
        config.validate(cfg)


def test_undefined_stage_fails():
    cfg = base()
    cfg["pipeline"]["funnel"] = ["qualified", "ghost", "won"]
    with pytest.raises(ValueError, match="ghost"):
        config.validate(cfg)


def test_live_mode_without_config_fails_loudly(monkeypatch):
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat-xxx")
    config.load_config.cache_clear()
    with pytest.raises(RuntimeError, match="FUNNEL_CONFIG"):
        config.load_config()


def test_example_config_is_valid():
    import pathlib

    import yaml

    path = pathlib.Path(__file__).parent.parent / "config" / "config.example.yaml"
    config.validate(yaml.safe_load(path.read_text()))
