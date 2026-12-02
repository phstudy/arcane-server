"""The desktop program's names, in one place: what players see (Arcane Play) and what files and folders are called
(arcane-play). The server, the package and the repository stay arcane-server / arcane_server: the desktop program is
the players' download, the server is what hosts run. packaging/arcane-play.spec, packaging/build.py, paths.py and the
window read these; tests/test_workflows.py checks the release workflow's env and the setup page against them."""

DISPLAY_NAME = "Arcane Play"
APP_NAME = "arcane-play"  # the program, its download files and its data folder
# macOS shows a bundle's file-system name in Finder when it differs from its display name, so the bundle carries the
# display name itself; its executable inside keeps the name without a space
MACOS_APP = f"{DISPLAY_NAME}.app"
BUNDLE_ID = "io.github.phstudy.arcane-play"
