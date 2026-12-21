"""Shared building blocks for all Steady Lift modules."""

from __future__ import annotations

import os
from pathlib import Path


def repo_root() -> Path:
    """Return the repository root, the folder that holds config/sources.yaml.

    Search order: the STEADY_LIFT_HOME environment variable, the current folder
    and its parents, then the source tree of this package.
    """
    env = os.environ.get("STEADY_LIFT_HOME")
    if env:
        return Path(env).resolve()
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / "config" / "sources.yaml").is_file():
            return folder
    return Path(__file__).resolve().parents[3]
