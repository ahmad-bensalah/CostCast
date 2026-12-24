"""Load the TOML run settings."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    raw: dict[str, Any]
    path: Path

    def __getitem__(self, key: str) -> dict[str, Any]:
        return self.raw[key]

    @property
    def data_dir(self) -> Path:
        return _resolve(self.raw["paths"]["data"])

    @property
    def reports_dir(self) -> Path:
        return _resolve(self.raw["paths"]["reports"])

    @property
    def warehouse(self) -> Path:
        return self.data_dir / "warehouse.duckdb"


def _resolve(p: str) -> Path:
    path = Path(p)
    return path if path.is_absolute() else ROOT / path


def load(path: str | os.PathLike | None = None) -> Config:
    p = Path(path or os.environ.get("COSTCAST_CONFIG", ROOT / "config.toml"))
    if not p.is_absolute():
        p = ROOT / p
    with p.open("rb") as f:
        raw = tomllib.load(f)
    return Config(raw=raw, path=p)
