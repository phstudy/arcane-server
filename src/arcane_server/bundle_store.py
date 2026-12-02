"""Where a content set's asset bundles are read from: its assets/ folder, or a zip that holds the set (Settings.content_zip).

A content set is normally a folder (content.py). It can also be read straight from a zip that holds it under
`<root>content/<client>/`, with the bundles stored (not compressed) in its assets/ or under another prefix of the zip
(ARCANE_CONTENT_ZIP_BUNDLES), e.g. the offline APK that carries the player's content set (ARCANE_CONTENT_ZIP=<the APK>,
ARCANE_CONTENT_ZIP_ROOT=assets/arcane_content/, ARCANE_CONTENT_ZIP_BUNDLES=assets/bundles/: where the client loads the
bundles shipped with the app itself, so they are on the phone once) or the player's content zip itself. Then:

  - the bundles (nearly all of the set's size) are never copied out: their sizes and CRCs are checked and their bytes
    served from their place in the zip (ZipBundles.span);
  - the set's other files (bundle list, gamedata, localization: a few percent of its size) are unpacked into the
    content folder (Settings.content_dir) on start when missing or different (unpack_rest), so everything that reads
    them reads files as before. That folder also keeps what the server writes about the set (its CRC cache, the
    validated stamp, startup.py).
"""

from __future__ import annotations

import json
import os
import struct
import threading
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Protocol

CRC_CACHE = ".crc_cache.json"
CRC_SEED = ".crc_seed.json"
UNPACKED = ".unpacked.json"  # unpack_rest's record: {path in the set: [zip CRC-32, size, mtime_ns of the unpacked file]}
_LOCAL_HEADER = struct.Struct("<IHHHHHIIIHH")
_LOCAL_SIG = 0x04034B50


class ContentZipError(RuntimeError):
    pass


class BundleStore(Protocol):
    def size(self, name: str) -> int | None:
        """The bundle's size in bytes, None if the set has no such file."""

    def cache_key(self, name: str) -> str:
        """Changes whenever the bundle's bytes may have changed (the CRC cache's key)."""

    def open(self, name: str) -> BinaryIO:
        """The bundle's bytes."""

    def span(self, name: str) -> tuple[Path, int, int]:
        """(file, offset, length): where the bundle's bytes lie, uncompressed, in a file on disk."""

    def seed(self) -> dict:
        """The set's .crc_seed.json ({name: [size, crc]}), {} without one."""

    def fingerprint(self) -> tuple:
        """Changes when bundles are added, removed or rewritten (Content.load's key)."""


@dataclass
class DirBundles:
    """The bundles of a content folder: <content dir>/assets/<name>."""

    assets_dir: Path

    def size(self, name: str) -> int | None:
        p = self.assets_dir / name
        return p.stat().st_size if p.is_file() else None

    def cache_key(self, name: str) -> str:
        st = (self.assets_dir / name).stat()
        return f"{st.st_size}:{st.st_mtime_ns}"

    def open(self, name: str) -> BinaryIO:
        return (self.assets_dir / name).open("rb")

    def span(self, name: str) -> tuple[Path, int, int]:
        p = self.assets_dir / name
        return p, 0, p.stat().st_size

    def seed(self) -> dict:
        try:
            return json.loads((self.assets_dir / CRC_SEED).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def fingerprint(self) -> tuple:
        try:
            st = self.assets_dir.stat()
        except OSError:
            return (str(self.assets_dir), -1, -1)
        return (str(self.assets_dir), st.st_mtime_ns, st.st_size)


def _data_offset(f: BinaryIO, info: zipfile.ZipInfo) -> int:
    """Where an entry's data starts: after its local header, whose name and extra lengths may differ from the central
    directory's."""
    f.seek(info.header_offset)
    head = f.read(_LOCAL_HEADER.size)
    rec = _LOCAL_HEADER.unpack(head)
    if rec[0] != _LOCAL_SIG:
        raise ContentZipError(f"{info.filename}: damaged local header")
    return info.header_offset + _LOCAL_HEADER.size + rec[9] + rec[10]


@dataclass
class ZipBundles:
    """The bundles of a content set inside a zip: entries `<bundle prefix><name>`, stored (they are compressed already),
    read in place; the prefix's .crc_seed.json is the set's CRC seed."""

    zip_path: Path
    bundle_prefix: str  # bundles_prefix(): "<root>content/<client>/assets/" or ARCANE_CONTENT_ZIP_BUNDLES
    _entries: dict[str, zipfile.ZipInfo] = field(default_factory=dict, repr=False)
    _offsets: dict[str, int] = field(default_factory=dict, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self):
        prefix = self.bundle_prefix
        with zipfile.ZipFile(self.zip_path) as z:
            infos = z.infolist()
        self._entries = {i.filename[len(prefix):]: i for i in infos
                         if i.filename.startswith(prefix) and not i.is_dir() and "/" not in i.filename[len(prefix):]}
        if packed := sorted(n for n, i in self._entries.items() if i.compress_type != zipfile.ZIP_STORED and n != CRC_SEED):
            raise ContentZipError(f"{self.zip_path}: {len(packed)} bundles are compressed in the zip (e.g. {packed[0]}); "
                                  "bundles must be stored, to be served from their place in it")
        st = self.zip_path.stat()
        self._stat = (st.st_mtime_ns, st.st_size)

    def size(self, name: str) -> int | None:
        i = self._entries.get(name)
        return i.file_size if i is not None else None

    def cache_key(self, name: str) -> str:
        i = self._entries[name]
        return f"{i.file_size}:zip-crc32:{i.CRC}"

    def span(self, name: str) -> tuple[Path, int, int]:
        i = self._entries[name]
        if i.compress_type != zipfile.ZIP_STORED:
            raise ContentZipError(f"{self.zip_path}: bundle {name} is compressed in the zip; bundles must be stored")
        with self._lock:
            off = self._offsets.get(name)
            if off is None:
                with self.zip_path.open("rb") as f:
                    off = self._offsets[name] = _data_offset(f, i)
        return self.zip_path, off, i.file_size

    def open(self, name: str) -> BinaryIO:
        path, off, length = self.span(name)
        return _Slice(path, off, length)

    def seed(self) -> dict:
        i = self._entries.get(CRC_SEED)
        if i is None:
            return {}
        try:
            with zipfile.ZipFile(self.zip_path) as z:
                return json.loads(z.read(i).decode("utf-8"))
        except (OSError, ValueError, zipfile.BadZipFile):
            return {}

    def fingerprint(self) -> tuple:
        return (str(self.zip_path), *self._stat)

    def names(self) -> Iterator[str]:
        return iter(self._entries)


class _Slice:
    """A read-only binary file over bytes [offset, offset + length) of a file."""

    def __init__(self, path: Path, offset: int, length: int):
        self._f = path.open("rb")
        self._start, self._end = offset, offset + length
        self._f.seek(offset)

    def read(self, n: int = -1) -> bytes:
        left = self._end - self._f.tell()
        return self._f.read(left if n is None or n < 0 else min(n, left))

    def seek(self, pos: int, whence: int = 0) -> int:
        base = {0: self._start, 1: self._f.tell(), 2: self._end}[whence]
        self._f.seek(min(max(base + pos, self._start), self._end))
        return self.tell()

    def tell(self) -> int:
        return self._f.tell() - self._start

    def close(self) -> None:
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def set_prefix(root: str, client: str) -> str:
    """The content set's prefix in a content zip: `<root>content/<client>/`."""
    return f"{root}content/{client}/"


def bundles_prefix(root: str, client: str, bundles: str = "") -> str:
    """Where the zip holds the set's bundles: ARCANE_CONTENT_ZIP_BUNDLES, else the set's assets/."""
    return bundles or set_prefix(root, client) + "assets/"


def zip_problems(zip_path: Path, root: str, client: str, bundles: str = "") -> list[str]:
    """What keeps a content zip from serving `client` (startup, config.settings_problems)."""
    if not zip_path.is_file():
        return [f"ARCANE_CONTENT_ZIP={zip_path}: no such file"]
    if root and not root.endswith("/"):
        return [f"ARCANE_CONTENT_ZIP_ROOT={root!r} must end with '/'"]
    if bundles and not bundles.endswith("/"):
        return [f"ARCANE_CONTENT_ZIP_BUNDLES={bundles!r} must end with '/'"]
    prefix = set_prefix(root, client)
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = set(z.namelist())
    except (OSError, zipfile.BadZipFile) as e:
        return [f"ARCANE_CONTENT_ZIP={zip_path}: not a zip file ({e})"]
    if prefix + "asset_bundle_metadata.json" not in names:
        return [f"ARCANE_CONTENT_ZIP={zip_path} holds no content set {prefix} (no {prefix}asset_bundle_metadata.json)"]
    return []


def unpack_rest(zip_path: Path, prefix: str, content_dir: Path) -> list[str]:
    """Unpack the set's files other than its bundles (bundle list, gamedata, localization) from the zip into
    `content_dir`, each only when it is missing or not the zip's (UNPACKED records what was unpacked: a file of the
    recorded size and mtime is the zip entry of the recorded CRC-32). Returns the paths unpacked."""
    record_file = content_dir / UNPACKED
    try:
        record = json.loads(record_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    done, changed = [], False
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            rel = info.filename[len(prefix):]
            if not info.filename.startswith(prefix) or info.is_dir() or rel.startswith("assets/") or not rel:
                continue
            if ".." in Path(rel).parts or rel.startswith("/"):
                raise ContentZipError(f"{zip_path}: unsafe path {info.filename}")
            out = content_dir / rel
            try:
                st = out.stat()
                if record.get(rel) == [info.CRC, st.st_size, st.st_mtime_ns]:
                    continue
            except OSError:
                pass
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_name(f"{out.name}.{os.getpid()}.tmp")
            with z.open(info) as src, tmp.open("wb") as dst:
                while block := src.read(1 << 20):
                    dst.write(block)
            tmp.replace(out)
            st = out.stat()
            record[rel] = [info.CRC, st.st_size, st.st_mtime_ns]
            done.append(rel)
            changed = True
    if changed:
        tmp = record_file.with_name(f"{record_file.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(record_file)
    return done
