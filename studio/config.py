"""Loads config.yml and gives back plain dictionaries."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_config(path: str | os.PathLike | None = None) -> dict:
    path = Path(path) if path else ROOT / "config.yml"
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault("video", {})
    cfg.setdefault("voice", {})
    cfg.setdefault("writer", {})
    cfg.setdefault("brands", {})
    return cfg


def get_brand(cfg: dict, key: str | None) -> dict:
    brands = cfg.get("brands", {})
    key = (key or "").strip().lower().replace(" ", "")
    if key and key not in brands:
        # Accept the display name too ("PRESSBOX DAILY", "SPORTS.PICKS1024").
        for k, b in brands.items():
            if b.get("name", "").lower().replace(" ", "") == key:
                key = k
                break
    if key not in brands:
        key = cfg.get("default_brand") or next(iter(brands))
    brand = dict(brands[key])
    brand["key"] = key
    return brand


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
