"""tools/android_package.py: the server as the patcher's offline variant embeds it — src/arcane_server, content and
proto at the zip root, no client data, no caches — and its sha256 next to it."""

from __future__ import annotations

import hashlib
import sys
import zipfile

from arcane_server.config import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / "tools"))

import android_package  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def engine_hosts(tmp_path, monkeypatch):
    """A built x86_64 Android cas_jit (its bytes: the zip must carry exactly them)."""
    out = tmp_path / "cas_jit_out"
    for built in android_package.ENGINE_HOSTS.values():
        (out / built).parent.mkdir(parents=True, exist_ok=True)
        (out / built).write_bytes(b"\x7fELF x86_64 android cas_jit")
    monkeypatch.setattr(android_package, "CAS_JIT_OUT", out)
    return out


def test_package_contains_no_client_files(tmp_path):
    z, sha = android_package.build(tmp_path)
    assert z.name == f"arcane-server-android-{android_package.version()}.zip"
    names = zipfile.ZipFile(z).namelist()
    assert names and all(n.split("/")[0] in {"src", "content", "proto", "native", "LICENSE", "README.md"}
                         for n in names)
    host = zipfile.ZipFile(z).getinfo("native/android-x64/cas_jit")
    assert zipfile.ZipFile(z).read(host) == b"\x7fELF x86_64 android cas_jit" and host.external_attr >> 16 == 0o755
    assert "LICENSE" in names
    assert any(n == "src/arcane_server/__main__.py" for n in names)
    assert "content/clients/v29.json" in names
    assert not any("__pycache__" in n or n.endswith((".pyc", ".DS_Store")) for n in names)
    assert not any(n.startswith(("data/", "var/")) for n in names)
    assert z.stat().st_size < 20 * 1024 * 1024
    assert sha.read_text(encoding="utf-8").split()[0] == hashlib.sha256(z.read_bytes()).hexdigest()


def test_package_is_reproducible(tmp_path):
    a, _ = android_package.build(tmp_path / "a")
    b, _ = android_package.build(tmp_path / "b")
    assert a.read_bytes() == b.read_bytes()


def test_untracked_files_stay_out(tmp_path):
    """Only tracked files are packed (a scratch git repository: the real tree is never touched)."""
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "content").mkdir()
    (tmp_path / "content" / "tracked.json").write_text("{}", encoding="utf-8")
    (tmp_path / "LICENSE").write_text("x", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "content/tracked.json", "LICENSE"], check=True)
    (tmp_path / "content" / "stray.json").write_text("{}", encoding="utf-8")
    assert android_package.files(tmp_path) == ["LICENSE", "content/tracked.json"]


def test_update_file_names_the_zip_and_the_oldest_app(tmp_path):
    """arcane-server-update.json: what the offline app reads to update its server (version, min_app, the zip)."""
    import json

    z, _ = android_package.build(tmp_path)
    update = json.loads((tmp_path / android_package.UPDATE_NAME).read_text(encoding="utf-8"))
    data = z.read_bytes()
    assert update == {"format": 1, "version": android_package.version(),
                      "min_app": android_package.read_recorded()["min_app"],
                      "zip": {"name": z.name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}}


def test_the_recorded_app_contract_is_the_trees():
    """tools/android_app.json matches the tree: a change to what the offline app brings for the server (packages,
    content pins, the account picker's tables and routes) needs a higher min_app (--record-app-contract)."""
    assert android_package.contract_problems() == []


def _contract_tree(root):
    import shutil

    (root / "content" / "clients").mkdir(parents=True)
    (root / "src" / "arcane_server").mkdir(parents=True)
    shutil.copy(PROJECT_ROOT / "pyproject.toml", root / "pyproject.toml")
    shutil.copy(PROJECT_ROOT / "content" / "clients" / "v29.json", root / "content" / "clients" / "v29.json")
    shutil.copy(PROJECT_ROOT / "src" / "arcane_server" / "account_picker.py",
                root / "src" / "arcane_server" / "account_picker.py")


def test_a_changed_contract_needs_a_higher_min_app(tmp_path):
    import pytest

    _contract_tree(tmp_path)
    path = tmp_path / "android_app.json"
    android_package.record("0.7.0", tmp_path, path)
    assert android_package.check_contract(tmp_path, path) == "0.7.0"
    py = tmp_path / "pyproject.toml"
    py.write_text(py.read_text(encoding="utf-8").replace('"segno>=1.6.6",', '"segno>=1.6.6",\n    "numpy>=2",'),
                  encoding="utf-8")
    with pytest.raises(android_package.ContractError, match="dependencies changed"):
        android_package.check_contract(tmp_path, path)
    with pytest.raises(android_package.ContractError, match="min_app must be above 0.7.0"):
        android_package.record("0.7.0", tmp_path, path)
    android_package.record("0.8.0", tmp_path, path)
    assert android_package.check_contract(tmp_path, path) == "0.8.0"


def test_changed_content_pins_or_picker_tables_need_a_higher_min_app(tmp_path):
    import json

    _contract_tree(tmp_path)
    path = tmp_path / "android_app.json"
    android_package.record("0.7.0", tmp_path, path)
    client = tmp_path / "content" / "clients" / "v29.json"
    release = json.loads(client.read_text(encoding="utf-8"))
    release["gamedata_sha256"] = "0" * 64
    client.write_text(json.dumps(release), encoding="utf-8")
    assert any(p.startswith("content_pins changed") for p in android_package.contract_problems(tmp_path, path))
    android_package.record("0.7.1", tmp_path, path)
    picker = tmp_path / "src" / "arcane_server" / "account_picker.py"
    picker.write_text(picker.read_text(encoding="utf-8").replace("LIST_SCHEMA_VERSION = 1", "LIST_SCHEMA_VERSION = 2"),
                      encoding="utf-8")
    assert any(p.startswith("account_picker changed") for p in android_package.contract_problems(tmp_path, path))


def test_a_package_without_its_engine_host_says_how_to_build_it(tmp_path):
    with pytest.raises(SystemExit, match=r"build.py host --android x86_64"):
        android_package.build(tmp_path / "out", tmp_path / "nothing")


def test_a_changed_engine_protocol_needs_a_higher_min_app(tmp_path):
    """The app's engine host speaks the protocol of the server it was built with; a server update keeps the app's
    host, so a server speaking another protocol must not reach an app built before it."""
    import shutil

    root = tmp_path / "tree"
    for rel in ("pyproject.toml", "src/arcane_server/account_picker.py", "native/cas_jit/src/protocol.h"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(PROJECT_ROOT / rel, root / rel)
    shutil.copytree(PROJECT_ROOT / "content" / "clients", root / "content" / "clients")
    recorded = tmp_path / "app.json"
    android_package.record("0.7.0", root, recorded)
    (root / "native/cas_jit/src/protocol.h").write_text("// another protocol\n", encoding="utf-8")
    assert any("engine_protocol changed" in p for p in android_package.contract_problems(root, recorded))
