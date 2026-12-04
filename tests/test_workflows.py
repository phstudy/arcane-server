"""GitHub workflow files stay valid YAML: a plain scalar must not contain ": " (GitHub rejects the whole file, and the
error only shows on the next push)."""

from __future__ import annotations

import re
from pathlib import Path

from yaml_lines import colon_in_plain_values

from arcane_server.battle_host import host as bh
from arcane_server.desktop import names

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def test_no_plain_value_holds_a_colon_space():
    files = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
    assert files, f"no workflow files in {WORKFLOWS}"
    bad = [f"{f.name}:{line}" for f in files for line in colon_in_plain_values(f.read_text(encoding="utf-8"))]
    assert not bad, "quote these values:\n" + "\n".join(bad)


RELEASE = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
CI = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
PLATFORMS = {"linux-x64", "linux-arm64", "macos-arm64", "macos-x64", "windows-x64"}


def _matrix(text: str) -> set[str]:
    return set(re.findall(r"- \{os: [\w.-]+, name: ([\w-]+)\}", text))


def test_ci_and_release_build_and_test_on_all_five_platforms():
    """Both build cas_jit, run its unit tests and the suite (the helper's tests may not skip) on every platform the
    desktop app ships for, named as the battle host names them."""
    names = {bh.platform_name(p) for p in [("Linux", "x86_64"), ("Linux", "aarch64"), ("Darwin", "arm64"),
                                            ("Darwin", "x86_64"), ("Windows", "AMD64")]}
    assert names == PLATFORMS
    for text in (CI, RELEASE):
        assert _matrix(text) == PLATFORMS
        assert "python native/cas_jit/build.py host" in text and "python native/cas_jit/build.py test" in text
        assert 'ARCANE_REQUIRE_CAS_JIT: "1"' in text and "uv run pytest -q" in text
        assert 'PYTHONWARNDEFAULTENCODING: "1"' in text  # text I/O without an encoding fails the suite


def test_the_guest_part_is_built_once_with_the_pinned_ndk():
    for text in (CI, RELEASE):
        assert re.search(r"^\s+NDK: android-ndk-r\d+[a-z]?$", text, re.MULTILINE)
        assert re.search(r"^\s+NDK_SHA1: [0-9a-f]{40}$", text, re.MULTILINE)
        assert "sha1sum -c -" in text and 'echo "ANDROID_NDK=' in text  # build.py guest reads ANDROID_NDK
        assert re.search(r"^\s+- run: python3 native/cas_jit/build.py guest$|^\s+run: python3 native/cas_jit/build.py "
                         r"guest$", text, re.MULTILINE)
        assert "needs: guest" in text


def test_the_release_attaches_the_helper_setup_downloads():
    """cas_jit-<platform>-<version>[.exe] with its sha256 (`<hex>  <name>`, what downloads.published_sha256 reads),
    the name tools/battle_host.py setup asks for (helper_asset)."""
    assert bh.helper_asset("VER", ("Linux", "x86_64")).name == "cas_jit-linux-x64-VER"
    assert 'helper="cas_jit-${{ matrix.name }}-$ver"' in RELEASE
    assert "hexdigest()+'  '+n+'\\n'" in RELEASE


def test_the_macos_app_is_signed_with_allow_jit_notarized_and_stapled():
    assert 'codesign -d --entitlements - "dist/$MACOS_APP/Contents/Frameworks/cas_jit" | grep -q ' \
           "com.apple.security.cs.allow-jit" in RELEASE
    assert "xcrun notarytool submit" in RELEASE and 'xcrun stapler staple "dist/$MACOS_APP"' in RELEASE
    for secret in ("MACOS_SIGN_P12", "MACOS_SIGN_P12_PASSWORD", "ASC_KEY_P8", "ASC_KEY_ID", "ASC_ISSUER_ID"):
        assert f"secrets.{secret}" in RELEASE
    plist = (WORKFLOWS.parents[1] / "packaging" / "cas_jit.entitlements.plist").read_text(encoding="utf-8")
    assert "<key>com.apple.security.cs.allow-jit</key>" in plist


def test_the_release_smoke_tests_each_app_and_lists_checksums():
    assert '"$exe" --self-check' in RELEASE
    assert "sha256sum -- * > SHA256SUMS.txt" in RELEASE


def test_the_release_attaches_the_offline_update_file_and_names_its_min_app():
    """android_package.py writes arcane-server-update.json into release/, which is attached whole; the notes say which
    offline apps update themselves to this server (MIN_APP, from tools/android_app.json)."""
    assert "tools/android_package.py --out release" in RELEASE
    assert 'gh release create "$GITHUB_REF_NAME" release/*' in RELEASE
    assert "tools/android_app.json" in RELEASE and '-e "s/MIN_APP/$min_app/g"' in RELEASE
    notes = (WORKFLOWS.parent / "release-notes.md").read_text(encoding="utf-8")
    assert "arcane-server-update.json" in notes and "MIN_APP" in notes


def test_actions_are_pinned_to_commits():
    for text in (CI, RELEASE):
        for ref in re.findall(r"uses: (\S+)", text):
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", ref), f"pin {ref} to a commit"


def test_uv_uses_the_python_set_up_in_each_job():
    """A job that sets up CPython (python.org's builds: the window's Tk, the release's interpreter) points UV_PYTHON
    at it before its first uv command: `uv run` otherwise follows .python-version and swaps the environment for
    another Python (on Windows it then tested on 3.12 instead of the 3.14 the release ships)."""
    for f in sorted(WORKFLOWS.glob("*.yml")):
        jobs = re.split(r"^  [\w-]+:\n", f.read_text(encoding="utf-8").split("\njobs:\n", 1)[1], flags=re.MULTILINE)
        for job in jobs:
            if "actions/setup-python@" not in job:
                continue
            lines = [line for line in job.splitlines() if not line.strip().startswith("#")]
            set_at = [i for i, line in enumerate(lines) if "UV_PYTHON=$(python -c 'import sys; print(sys.executable)')" in line]
            uv_at = [i for i, line in enumerate(lines) if re.search(r"\buv (?:sync|run)\b", line)]
            assert set_at, f"{f.name}: set UV_PYTHON from the job's setup-python"
            assert not uv_at or set_at[0] < uv_at[0], f"{f.name}: set UV_PYTHON before the first uv command"


def test_arcane_play_has_one_name_everywhere():
    """Players download Arcane Play; the names come from desktop/names.py, and the release workflow, the setup page,
    the release page and the README use the same ones (the server and its Android zip stay arcane-server)."""
    root = WORKFLOWS.parents[1]
    assert f"      APP: {names.APP_NAME}\n" in RELEASE and f"      MACOS_APP: {names.MACOS_APP}\n" in RELEASE
    assert not re.search(r"arcane-server[-.](?!android)", RELEASE), "the desktop program's files are named by $APP"
    page = (root / "src" / "arcane_server" / "desktop" / "setup.html").read_text(encoding="utf-8")
    assert f"<title>{names.DISPLAY_NAME} setup</title>" in page and f"<h1>Set up {names.DISPLAY_NAME}</h1>" in page
    notes = (root / ".github" / "release-notes.md").read_text(encoding="utf-8")
    assert "--notes-file" in RELEASE and ".github/release-notes.md" in RELEASE
    readme = (root / "README.md").read_text(encoding="utf-8")
    for text, version in ((notes, "VERSION"), (readme, "<version>")):
        assert f"## {names.DISPLAY_NAME}: download and play" in text and "## Arcane Server: host it" in text
        for platform in sorted(PLATFORMS - {"linux-arm64"}):
            ext = {"windows": ".exe", "macos": ".zip", "linux": ".tar.gz"}[platform.split("-")[0]]
            assert f"`{names.APP_NAME}-{version}-{platform}{ext}`" in text
    assert f"`{names.MACOS_APP}`" in readme


def test_release_notes_say_whats_new_in_this_version():
    """The release page opens with "What's new in <this version>": the bot announces a release from that section
    when the page goes public and never looks again, so it must be there before the tag. A version bump that keeps
    the last release's section fails here."""
    import tomllib

    root = WORKFLOWS.parents[1]
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    notes = (root / ".github" / "release-notes.md").read_text(encoding="utf-8")
    assert notes.startswith(f"## What's new in {version}\n"), (
        f"write the first section of .github/release-notes.md, \"## What's new in {version}\", for players (fixed "
        "issues as (#N)), in the commit that sets the version")
