"""Entry point of the desktop app (PyInstaller): the code is the bundle's src/ tree, laid out as in the repository,
so the server finds content/ and proto/ beside it (config.PROJECT_ROOT) exactly as in a checkout."""

import os
import sys

sys.path.insert(0, os.path.join(sys._MEIPASS, "src"))

from arcane_server.desktop.launcher import main  # noqa: E402

sys.exit(main())
