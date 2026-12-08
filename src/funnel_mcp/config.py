"""Configuration: one YAML file describes *your* portal; the code knows no ids.

Two modes, decided by a single fact — whether HUBSPOT_TOKEN is set:

- **demo**: no token. Uses the bundled `demo.yaml` and synthetic data, so anyone
  can run every tool in two minutes without a HubSpot account.
- **live**: token set. Requires FUNNEL_CONFIG pointing to your own YAML
  (start from `config/config.example.yaml`). Missing config fails loudly: a
  server that silently fell back to demo data while holding a real token would
  be the worst possible failure.
"""

from __future__ import annotations

import os
from functools import lru_cache
from importlib import resources
from pathlib import Path

import yaml

DEMO_CONFIG = "demo.yaml"


def hubspot_token() -> str | None:
    return os.getenv("HUBSPOT_TOKEN") or None


def is_demo() -> bool:
    return hubspot_token() is None


@lru_cache
def load_config() -> dict:
    if is_demo():
        text = resources.files("funnel_mcp").joinpath(DEMO_CONFIG).read_text("utf-8")
        cfg = yaml.safe_load(text)
    else:
        path = os.getenv("FUNNEL_CONFIG")
        if not path:
            raise RuntimeError(
                "Live mode (HUBSPOT_TOKEN is set) needs FUNNEL_CONFIG pointing to your "
                "config YAML. Start from config/config.example.yaml."
            )
        cfg = yaml.safe_load(Path(path).read_text("utf-8"))
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    """Fail at startup, not in the middle of a conversation.

    Every check here exists because the alternative is a tool that returns an
    empty table without raising anything — the most expensive kind of bug in
    analytics, because nobody notices.
    """
    for key in ("timezone", "pipeline", "properties", "windows", "loss_reasons"):
        if key not in cfg:
            raise ValueError(f"config: missing top-level key '{key}'")
    p = cfg["pipeline"]
    stages = p.get("stages") or {}
    for key in ("id", "stages", "funnel", "won_stage", "lost_stage"):
        if key not in p:
            raise ValueError(f"config: pipeline.{key} is required")
    for name in [*p["funnel"], p["won_stage"], p["lost_stage"]]:
        if name not in stages:
            raise ValueError(f"config: stage '{name}' is used but not defined in pipeline.stages")
    if p["funnel"][-1] != p["won_stage"]:
        raise ValueError("config: pipeline.funnel must end with the won stage")
    if "{stage_id}" not in cfg["properties"].get("stage_entered_template", ""):
        raise ValueError("config: properties.stage_entered_template must contain '{stage_id}'")

    seen: dict[str, str] = {}
    for family, reasons in cfg["loss_reasons"].get("families", {}).items():
        for r in reasons:
            if r in seen:
                raise ValueError(
                    f"config: loss reason '{r}' is in two families ({seen[r]}, {family})"
                )
            seen[r] = family


# ---------------------------------------------------------------- shortcuts
def stage_id(name: str) -> str:
    return load_config()["pipeline"]["stages"][name]


def stage_name(stage_id_: str) -> str:
    inverse = {v: k for k, v in load_config()["pipeline"]["stages"].items()}
    return inverse.get(stage_id_, stage_id_)


def open_stage_ids() -> list[str]:
    p = load_config()["pipeline"]
    return [p["stages"][s] for s in p["funnel"] if s != p["won_stage"]]


def prop(name: str) -> str | None:
    """Logical property name → HubSpot internal property name (or None)."""
    return load_config()["properties"].get(name)


def entered_prop(stage: str) -> str:
    """Property holding the timestamp a deal first entered `stage`."""
    tpl = load_config()["properties"]["stage_entered_template"]
    return tpl.format(stage_id=stage_id(stage))
