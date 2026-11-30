"""Filesystem locations used by the application."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """Directory holding bundled resources (works for source and PyInstaller)."""
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        bundled = base / "pkuhpc_g16" / "resources"
        if bundled.exists():
            return bundled
        return base / "resources"
    return Path(__file__).resolve().parent / "resources"


def app_data_dir() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    path = base / "PKUHPC-Gaussian16-SuperAgent"
    path.mkdir(parents=True, exist_ok=True)
    return path


def app_log_dir() -> Path:
    path = app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_projects_dir() -> Path:
    if sys.platform.startswith("win"):
        documents = Path.home() / "Documents"
    else:
        documents = Path.home()
    path = documents / "PKUHPC-Gaussian16-SuperAgent Projects"
    path.mkdir(parents=True, exist_ok=True)
    return path


def settings_file() -> Path:
    return app_data_dir() / "settings.json"


def icon_file() -> Path | None:
    """Application icon: .ico on Windows, .png elsewhere; ``None`` when not bundled."""
    folder = resource_root() / "icons"
    for name in ("app.ico", "app-256.png"):
        candidate = folder / name
        if candidate.exists():
            return candidate
    return None


def sample_project_dir() -> Path:
    return app_data_dir() / "sample-project"


def viewer_dir() -> Path:
    return resource_root() / "viewer"


def multiwfn_recipe_dir() -> Path:
    return resource_root() / "multiwfn" / "recipes"


def multiwfn_work_root() -> Path:
    """Scratch root for Multiwfn runs: short, ASCII and outside the project tree."""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", app_data_dir()))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    path = base / "PKUHPC-Gaussian16-SuperAgent" / "multiwfn"
    path.mkdir(parents=True, exist_ok=True)
    return path


def skill_library_dir() -> Path:
    """Skill library root: repo ``skills/`` in source runs, bundled copy when frozen."""
    bundled = resource_root() / "skills"
    if is_frozen():
        return bundled
    repo_root = Path(__file__).resolve().parents[2]
    candidate = repo_root / "skills"
    return candidate if candidate.is_dir() else bundled
