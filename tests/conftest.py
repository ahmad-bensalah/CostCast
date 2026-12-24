"""A small warehouse built once per test session from config.ci.toml, in a temp folder."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from costcast import ROOT, config, generate, monitor


@pytest.fixture(scope="session")
def cfg(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("costcast")
    src = (ROOT / "config.ci.toml").read_text()
    src = src.replace('data = "data-ci"', f'data = "{tmp / "data"}"').replace(
        'reports = "reports-ci"', f'reports = "{tmp / "reports"}"'
    )
    p = Path(tmp / "config.toml")
    p.write_text(src)
    os.environ["COSTCAST_CONFIG"] = str(p)
    c = config.load(p)
    generate.write(c)
    monitor.dbt_build(c)
    return c
