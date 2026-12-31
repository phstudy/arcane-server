"""Where the desktop app keeps the player's data: the OS's per-user app data folder.

    macOS    ~/Library/Application Support/arcane-play
    Windows  %LOCALAPPDATA%\\arcane-play
    Linux    $XDG_DATA_HOME/arcane-play (default ~/.local/share/arcane-play)

ARCANE_HOME overrides it. Inside: var/ (the database, the battle host, the battle secret, logs) and data/ (the
imported content set), the same two folders a checkout uses, settings.json (the app's own choices), plus upload/ while
the setup page receives files.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from arcane_server.desktop.names import APP_NAME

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
    def settings_file(self) -> Path:
        """What the player chose in the app (friends_page.py)."""
        return self.root / "settings.json"

    @property
    def log_file(self) -> Path:
        return self.var_dir / f"{APP_NAME}.log"

    def environ(self) -> dict[str, str]:
        """The settings that put the servers' files here (read by config.py at import: set them before)."""
        return {"ARCANE_VAR_DIR": str(self.var_dir), "ARCANE_DATA_DIR": str(self.data_dir)}
