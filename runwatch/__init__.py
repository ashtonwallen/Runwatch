import os
from pathlib import Path


def project_roots() -> list[Path]:
    """Folders that hold your projects. Set RUNWATCH_ROOTS (separated by ';') to change them."""
    env = os.environ.get("RUNWATCH_ROOTS", "").strip()
    if env:
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p.strip()]
    return [Path(r"D:\Projects"), Path.home() / "Documents" / "Projects"]
