"""Where the desktop app keeps the player's data: the OS's per-user app data folder.

    macOS    ~/Library/Application Support/arcane-server
    Windows  %LOCALAPPDATA%\\arcane-server
    Linux    $XDG_DATA_HOME/arcane-server (default ~/.local/share/arcane-server)

ARCANE_HOME overrides it. Inside: var/ (the database, the battle host, the battle secret, logs) and data/ (the
imported content set), the same two folders a checkout uses, plus upload/ while the setup page receives files.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "arcane-server"
HOME_ENV = "ARCANE_HOME"


def default_home(platform: str = sys.platform, environ: os._Environ | dict = os.environ) -> Path:
    if environ.get(HOME_ENV):
        return Path(environ[HOME_ENV])
    home = Path(environ.get("HOME") or Path.home())
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_NAME
    if platform == "win32":
        base = environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        return Path(base) / APP_NAME
    return Path(environ.get("XDG_DATA_HOME") or home / ".local" / "share") / APP_NAME


@dataclass(frozen=True)
class Home:
    root: Path

    @property
    def var_dir(self) -> Path:
        return self.root / "var"

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def upload_dir(self) -> Path:
        return self.root / "upload"

    @property
    def log_file(self) -> Path:
        return self.var_dir / "arcane-server.log"

    def environ(self) -> dict[str, str]:
        """The settings that put the servers' files here (read by config.py at import: set them before)."""
        return {"ARCANE_VAR_DIR": str(self.var_dir), "ARCANE_DATA_DIR": str(self.data_dir)}
