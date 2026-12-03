"""Configuration: config.yaml for settings, .env for secrets."""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


class Config:
    def __init__(self, data: dict, root: Path = ROOT):
        self.data = data
        self.root = Path(root)

    def get(self, *path, default=None):
        cur = self.data
        for p in path:
            if not isinstance(cur, dict) or p not in cur:
                return default
            cur = cur[p]
        return cur if cur is not None else default

    def env(self, name: str, default: str = "") -> str:
        return os.environ.get(name, default).strip()

    def path(self, *parts) -> Path:
        return self.root.joinpath(*parts)

    @property
    def categories(self) -> dict:
        return self.get("categories", default={}) or {}

    def kind_of(self, category_key: str) -> str:
        return (self.categories.get(category_key) or {}).get("kind", "seasonal")

    def label_of(self, category_key: str) -> str:
        return (self.categories.get(category_key) or {}).get("label", category_key or "Other")


def load_config(path: str | Path | None = None) -> Config:
    cfg_path = Path(path) if path else ROOT / "config.yaml"
    load_dotenv(cfg_path.parent / ".env")
    data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return Config(data, cfg_path.parent)
