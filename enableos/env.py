"""Settings from a .env file, which is git-ignored and never built into the exe."""
from __future__ import annotations

import os
import sys
from pathlib import Path

NAMES = ("OPENAI_API_KEY", "ENABLEOS_MODEL", "ENABLEOS_SCREENSHOTS", "ENABLEOS_LEARN", "ENABLEOS_TASK_BUDGET", "ENABLEOS_TASK_MODEL")


def places() -> list[Path]:
    """Beside the exe, or the project folder. An exe in dist/ also finds its project's file."""
    if not getattr(sys, "frozen", False):
        return [Path(__file__).resolve().parent.parent]
    here = Path(sys.executable).resolve().parent
    project = here.parent.parent
    return [here] + ([project] if (project / "packaging" / "EnableOS.spec").exists() else [])


def screenshots() -> str:
    """allow (default), ask or never. A typo means ask, the safer reading."""
    value = os.environ.get("ENABLEOS_SCREENSHOTS", "").strip().lower() or "allow"
    return value if value in ("allow", "ask", "never") else "ask"


def budget() -> float:
    """Dollars one task may spend before it pauses."""
    try:
        return max(0.01, float(os.environ.get("ENABLEOS_TASK_BUDGET", "").strip().lstrip("$") or 0.5))
    except ValueError:
        return 0.5


def learning() -> bool:
    return os.environ.get("ENABLEOS_LEARN", "").strip().lower() not in ("off", "no", "false", "0", "never")


def load(folders: list[Path] | None = None) -> Path | None:
    """The first .env found wins over Windows' own settings; blank values are ignored."""
    for folder in places() if folders is None else folders:
        file = folder / ".env"
        if not file.is_file():
            continue
        for line in file.read_text("utf-8-sig").splitlines():
            name, eq, value = line.strip().partition("=")
            value = value.strip().strip("\"'").strip()
            if eq and name.strip() in NAMES and value:
                os.environ[name.strip()] = value
        return file
    return None
