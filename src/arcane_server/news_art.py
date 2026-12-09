"""Images of the news page: the art the client itself shows for a scheduled item (event tiles, Summoner Showdown
banners, passholder previews, store packs), taken from the content set's asset bundles.

An image id is the client's "<bundle>/<texture>" (the same ids the server sends in its responses). Its file is a
small image under `art_dir(settings)` (cache/news_art/<client>/v<ART_VERSION>/<bundle>/<texture>.webp beside the
database: regenerable), at the aspect ratio the client shows it at (`FAMILIES`), scaled down, never cropped or padded.

Unity stored the textures resized to power-of-two sizes (1024 x 1024, 2048 x 1024, ...) and the client stretches them
back through its UI layout: the shape is the layout size of the image that shows them, not the texture's. Every
image the schedules can show belongs to one family of `FAMILIES` (the one list: client slot, display size, ids);
`family` fails on an id no family claims (tests/test_news.py runs it over every image the schedules show). The page
lays an image out from its family's shape (`layout_size`), so it never waits for a file: the art route extracts an
image the first time it is asked for (`fetch`), and the server extracts the rest in the background after startup
(news.warm_art), one image at a time on `EXECUTOR`. Extraction uses UnityPy/Pillow (the `art` extra) when installed;
without them (such as the Android offline build) a built-in pure-Python fallback reads the bundle with lz4 and
decodes ETC1/ETC2 textures directly to PNG.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import struct
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from arcane_server import bundle_crc

if TYPE_CHECKING:
    from arcane_server.config import Settings
    from arcane_server.game import Game

log = logging.getLogger(__name__)

ART_VERSION = 3  # in the cache path: bump when the extraction changes (v1: 480 px square box; v2: texture aspect)
MAX_WIDTH = 640  # px: a phone-width card (banners span it); the textures are up to 2048
MAX_HEIGHT = 800  # px: tall portraits (1024 x 2048) stay readable without a huge file
FALLBACK_MAX_WIDTH = 320  # px: pure-Python phone fallback (smaller & faster, still >2x retina on phone cards)
FALLBACK_MAX_HEIGHT = 400
QUALITY = 70
_SAFE = re.compile(r"^[A-Za-z0-9_.-]+$")
_LOCK = threading.Lock()  # one extraction at a time (a bundle is loaded whole)
_MISSING: set[tuple[str, str]] = set()  # (client, image id) not extractable: don't retry per request
# Every extraction of a running server, one at a time: the art route's and the background warmer's share one queue,
# so a viewer's image waits for at most the image being extracted, and no other executor thread waits on _LOCK.
EXECUTOR = ThreadPoolExecutor(1, thread_name_prefix="news-art")
WARMED = ".warmed.json"  # in art_dir: the inputs (news.warm_key) whose every image the warmer went through


@dataclass(frozen=True)
class Family:
    """Images the client shows in one UI slot. `display`: that image's size in the client's layout (its own
    size, or the parent's size plus its offset for stretched anchors; the whole texture is shown, never fitted to its
    aspect): the shape the art was drawn at. `kinds`: the schedule kinds (schedule.KINDS) that show it."""
    slot: str  # where the client shows it, the source of `display`
    display: tuple[float, float]  # width, height in the prefab's units
    kinds: tuple[str, ...]
    ids: tuple[str, ...]  # regular expressions over the whole image id "<bundle>/<texture>"

    @property
    def aspect(self) -> float:
        return self.display[0] / self.display[1]


_EVENTS = r"icons_scheduled_events_[^/]+"
FAMILIES: dict[str, Family] = {
    # The home screen's event portal: a square quad in the home scene (uniform scale, material tiling 1, 1).
    # Event_portal_*, the event group's marqueeImage (the page shows it only for a group without an image).
    "event_portal": Family("home screen: active event portal", (1, 1),
                           ("event", "permanent_event", "trial", "tower"),
                           (rf"{_EVENTS}/(?i:[a-z0-9_]*portal[a-z0-9_]*)",)),
    # An event's tile in an event group (and the Summoner Challenges): a tile of 815 x 790 whose image is stretched
    # with sizeDelta -29.132 x -430.4. Covers and the daily challenges' art.
    "event_cover": Family("events screen: event tile", (815 - 29.132, 790 - 430.4), ("daily",),
                          (rf"{_EVENTS}/[A-Za-z0-9_]*_cover(_[A-Za-z0-9_]+)?", r"icons_daily_events/challenge_[a-z0-9_]+")),
    # An event group's card on the events screen (scheduled events, towers, Sorcerer's Trials, leaderboard contests,
    # Summoner Showdown: every kind of event group): the card's image, 555 x 880.
    # (The tower select screen shows tower art at 416 x 763.1, a little narrower.)
    "event_group": Family("events screen: event group card", (555, 880),
                          ("event", "permanent_event", "trial", "tower", "contest", "showdown"),
                          (rf"{_EVENTS}/(?!passport_)[A-Za-z0-9_]*meta[A-Za-z0-9_]*",
                           rf"{_EVENTS}/event_platinum_mickey_bookcover")),
    # Passholder season showcase (passportSeason.homeShowcaseImage) on the home screen: 552.96 x 1021 (its top half
    # shows through a 553.2 x 535.7 clip mask).
    "passport_showcase": Family("home screen: passholder season showcase",
                                (552.96, 1021), ("passport",),
                                (rf"{_EVENTS}/passport_(homescreen_[a-z0-9_]+|[a-z0-9_]+_homescreen|"
                                 r"home_banner_[a-z0-9_]+|[a-z0-9_]+_offer_banner)",)),
    # Raid and Club Expedition cards on the raid select screen (raid imageAssetPath; raidConstants
    # clubExpeditionDefaultPreviewImagePath): the card's parallax background, 2048 x 880 (clipped to the 800 or 1750
    # wide card, sliding with the scroll).
    "raid_select": Family("raid select screen: raid card background", (2048, 880),
                          ("raid", "expedition", "festival_bonus"),
                          (r"raids_[a-z0-9_]+/[A-Za-z0-9_]+", r"icons_club_expeditions/club_expeditions_default")),
    # Special offers and Mystic Leap in the store and the offer popup: the special offer card's main image,
    # 1875.7 x 652.
    "store_special_offer": Family("store: special offer card", (1875.7, 652),
                                  ("special_offer", "mystic_leap"), (r"store_special_[a-z0-9_-]+/[A-Za-z0-9_-]+",)),
    # Festival chests/pouches and medium-card special offers (outfit & talisman packs): the medium store card's main
    # image, 650 x 709.
    "store_medium": Family("store: medium pack card", (650, 709), ("festival", "special_offer"),
                           (r"store_(chest|pouch|char_2x|2x_character)_[a-z0-9_]+/[A-Za-z0-9_]+",)),
}
_PATTERNS = [(name, re.compile(rx)) for name, f in FAMILIES.items() for rx in f.ids]


class UnknownArt(ValueError):
    """An image id no family of FAMILIES claims: find the client slot that shows it and add it there."""


def family(image_id: str) -> str:
    """The FAMILIES name of an image id (the first family whose pattern matches the whole id)."""
    for name, rx in _PATTERNS:
        if rx.fullmatch(image_id):
            return name
    raise UnknownArt(f"news art: no image family for {image_id!r} (news_art.FAMILIES)")


def display_size(
    texture: tuple[int, int],
    aspect: float,
    *,
    max_width: int = MAX_WIDTH,
    max_height: int = MAX_HEIGHT,
) -> tuple[int, int]:
    """Pixel size of a texture shown at `aspect` (width / height): stretched back to that shape without making
    either side larger than the texture's, then scaled down into max_width x max_height."""
    w, h = texture
    w, h = min(w, h * aspect), min(h, w / aspect)
    k = min(1.0, max_width / w, max_height / h)
    return max(1, round(w * k)), max(1, round(h * k))


def layout_size(image_id: str) -> tuple[int, int]:
    """Pixel size the page lays an image out at: its family's display shape scaled into MAX_WIDTH x MAX_HEIGHT. The
    file has that shape too (display_size), so the layout is the same before and after the file exists."""
    return display_size((4 * MAX_WIDTH, 4 * MAX_HEIGHT), FAMILIES[family(image_id)].aspect)


def art_dir(settings: "Settings") -> Path:
    """The cache beside the database, the one place every way of running the server keeps across updates: the phone
    runs a downloaded server release from a new folder per version (its code folder's var/ starts empty after each
    update) but keeps the database where the app put it (ARCANE_DB); a hosted server and the desktop program keep the
    database in var/ (or ARCANE_VAR_DIR), so the cache stays in their var/cache."""
    return settings.db_path.parent / "cache" / "news_art" / settings.client / f"v{ART_VERSION}"


def split(image_id: str) -> tuple[str, str] | None:
    """(bundle, texture) of an image id, None if it is not one (or not a safe file name)."""
    bundle, _, name = image_id.partition("/")
    if not name or not _SAFE.match(bundle) or not _SAFE.match(name):
        return None
    return bundle, name


def path_of(settings: "Settings", image_id: str) -> Path | None:
    parts = split(image_id)
    return art_dir(settings) / parts[0] / f"{parts[1]}.webp" if parts else None


def _unitypy_available() -> bool:
    try:
        import UnityPy  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        return False
    return True


def extractor_available() -> bool:
    if _unitypy_available():
        return True
    try:
        import lz4.block  # noqa: F401
    except ImportError:
        return False
    return True


def available(game: "Game", image_id: str) -> bool:
    """The image can be served: its file exists, or it can be extracted here (bundle in the content set)."""
    p = path_of(game.settings, image_id)
    if p is None or not game.settings.toggles.serve_client_files:  # a hosted server shows no art of the client
        return False
    try:
        family(image_id)
    except UnknownArt as e:  # tests/test_news.py keeps this from happening; shown without image, not a broken page
        log.error("%s", e)
        return False
    if p.is_file():
        return True
    return ((game.settings.client, image_id) not in _MISSING and extractor_available()
            and image_id.split("/")[0] in game.content.bundle_sizes)


def image(game: "Game", image_id: str) -> bytes | None:
    """The WebP of an image id (extracted and cached on first use), None if there is none."""
    p = path_of(game.settings, image_id)
    if p is None or not game.settings.toggles.serve_client_files:
        return None
    if p.is_file():
        return p.read_bytes()
    if not available(game, image_id):
        return None
    with _LOCK:
        if not p.is_file():
            data = extract(game.content.bundle_bytes(image_id.split("/")[0]), image_id.split("/")[1],
                           FAMILIES[family(image_id)].aspect)
            if data is None:
                _MISSING.add((game.settings.client, image_id))
                log.warning("news art: no texture %s", image_id)
                return None
            store(p, data)
    return p.read_bytes()


async def fetch(game: "Game", image_id: str) -> bytes | None:
    """`image` on EXECUTOR (an extraction takes up to a second, several on a phone): off the event loop."""
    return await asyncio.get_running_loop().run_in_executor(EXECUTOR, image, game, image_id)


def warmed(settings: "Settings", key: str) -> bool:
    """The warmer already went through every image for these inputs (news.warm_key)."""
    try:
        return key in json.loads((art_dir(settings) / WARMED).read_text(encoding="utf-8")).get("keys", [])
    except (OSError, ValueError, AttributeError):
        return False


WARMED_KEYS_KEPT = 8  # inputs remembered (game speeds / server versions sharing one cache)


def mark_warmed(settings: "Settings", key: str) -> None:
    p = art_dir(settings) / WARMED
    try:
        keys = json.loads(p.read_text(encoding="utf-8")).get("keys", [])
    except (OSError, ValueError, AttributeError):
        keys = []
    keys = [k for k in keys if k != key] + [key]
    try:
        store(p, json.dumps({"keys": keys[-WARMED_KEYS_KEPT:]}).encode())
    except OSError as e:  # a read-only cache: fine, the next start goes through the images again (finding the files)
        log.warning("news art: cannot write %s: %s", p, e)


def store(p: Path, data: bytes) -> None:
    """Write a cache file whole (readers never see part of it). Several processes may extract the same image at once
    (servers and test workers share the cache; _LOCK only covers this process): each writes its own temporary file and
    the last rename wins. On Windows a rename onto a file another process is renaming or reading at that moment is
    refused: after a few tries the other writer's whole file stands (the same image)."""
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, 0o644)
        for attempt in range(10):
            try:
                os.replace(tmp, p)
                return
            except PermissionError:
                if attempt == 9 or os.name != "nt":
                    if os.name == "nt" and p.is_file():
                        Path(tmp).unlink(missing_ok=True)
                        return
                    raise
                time.sleep(0.01)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def extract(bundle: bytes | None, texture: str, aspect: float) -> bytes | None:
    """The texture (or sprite) named `texture` in a bundle (its bytes) at `aspect` (width / height: its family's
    display shape): WebP via UnityPy/Pillow when installed, else PNG via the pure-Python UnityFS/ETC1-ETC2 fallback."""
    if bundle is None:
        return None
    if _unitypy_available():
        return _extract_unitypy(bundle, texture, aspect)
    return _extract_pure(bundle, texture, aspect)


def _extract_unitypy(bundle: bytes, texture: str, aspect: float) -> bytes | None:
    import UnityPy
    from PIL import Image

    env = UnityPy.load(bundle)
    found = {}
    for obj in env.objects:  # the client looks assets up by name ignoring case (e.g. special_offer_BH6_team)
        if obj.type.name in ("Texture2D", "Sprite"):
            data = obj.read()
            name = getattr(data, "m_Name", "")
            if name.lower() == texture.lower():
                found[(name != texture, obj.type.name != "Texture2D")] = data
    if not found:
        return None
    img = found[min(found)].image  # exact name first, Texture2D before Sprite
    img = img.resize(display_size(img.size, aspect), Image.LANCZOS)
    out = io.BytesIO()
    img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB").save(out, "WEBP", quality=QUALITY)
    return out.getvalue()


# --- pure-Python fallback (Android offline build: lz4 + stdlib only) ------------------------------------------------

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_FMT_RGB24, _FMT_RGBA32, _FMT_ETC_RGB4, _FMT_ETC2_RGBA8 = 3, 4, 34, 47


def _cstr(data: bytes, pos: int) -> tuple[str, int]:
    end = data.index(b"\0", pos)
    return data[pos:end].decode("utf-8", "replace"), end + 1


def _align4(pos: int) -> int:
    return (pos + 3) & ~3


def _unpack_unityfs(data: bytes) -> dict[str, bytes]:
    sig, pos = _cstr(data, 0)
    if sig != "UnityFS":
        return {}
    (version,) = struct.unpack_from(">I", data, pos)
    pos += 4
    _, pos = _cstr(data, pos)  # unity version
    _, pos = _cstr(data, pos)  # revision
    _, csize, usize, flags = struct.unpack_from(">qIII", data, pos)
    pos += 20
    if version >= 7:
        pos = (pos + 15) & ~15
    if flags & 0x80:
        info_raw = data[len(data) - csize:]
    else:
        info_raw = data[pos:pos + csize]
        pos += csize
    info = bundle_crc._decompress(flags & 0x3F, info_raw, usize)
    (bcount,) = struct.unpack_from(">i", info, 16)
    ipos = 20
    blocks = []
    for _ in range(bcount):
        usz, csz, bflags = struct.unpack_from(">IIH", info, ipos)
        ipos += 10
        blocks.append((usz, csz, bflags))
    (ncount,) = struct.unpack_from(">i", info, ipos)
    ipos += 4
    nodes = []
    for _ in range(ncount):
        off, sz, _nflags = struct.unpack_from(">qqI", info, ipos)
        ipos += 20
        path, ipos = _cstr(info, ipos)
        nodes.append((path, off, sz))
    if flags & 0x200:
        pos = (pos + 15) & ~15
    chunks = []
    for usz, csz, bflags in blocks:
        chunks.append(bundle_crc._decompress(bflags & 0x3F, data[pos:pos + csz], usz))
        pos += csz
    blob = b"".join(chunks)
    return {path: blob[off:off + sz] for path, off, sz in nodes}


def _unity_ver_tuple(ver_str: str) -> tuple[int, int]:
    m = re.match(r"(\d+)\.(\d+)", ver_str)
    return (int(m.group(1)), int(m.group(2))) if m else (2020, 3)


def _find_texture2d(files: dict[str, bytes], texture: str) -> tuple[int, int, int, bytes] | None:
    """Locate Texture2D (class id 28) matching `texture` (exact case first, then case-insensitive)."""
    target_lower = texture.lower()
    best: tuple[bool, tuple[int, int, int, bytes]] | None = None
    for fname, raw in files.items():
        if fname.endswith((".resS", ".resource")) or len(raw) < 48:
            continue
        _meta_size, _file_size, version, data_offset = struct.unpack_from(">IIII", raw, 0)
        if version >= 22:
            _meta_size, _file_size, data_offset, _unk = struct.unpack_from(">IQQq", raw, 20)
            pos = 48
        elif version >= 17:
            pos = 20
        else:
            continue
        if data_offset > len(raw):
            continue
        bo = ">" if raw[16] != 0 else "<"
        unity_ver_str, pos = _cstr(raw, pos)
        unity_ver = _unity_ver_tuple(unity_ver_str)
        has_mips_stripped = unity_ver >= (2020, 1)
        has_platform_blob = unity_ver >= (2020, 2)
        pos += 4  # targetPlatform
        enable_tt = raw[pos] != 0
        pos += 1
        (type_count,) = struct.unpack_from(bo + "i", raw, pos)
        pos += 4
        class_ids: list[int] = []
        for _ in range(type_count):
            cid, _is_stripped, _script_type_idx = struct.unpack_from(bo + "iBh", raw, pos)
            pos += 7
            if cid == 114:
                pos += 16
            pos += 16
            if enable_tt:
                node_count, str_size = struct.unpack_from(bo + "ii", raw, pos)
                pos += 8 + node_count * (32 if version >= 19 else 24) + str_size
            if version >= 21:
                (dep_count,) = struct.unpack_from(bo + "i", raw, pos)
                pos += 4 + dep_count * 4
            class_ids.append(cid)
        (obj_count,) = struct.unpack_from(bo + "i", raw, pos)
        pos += 4
        for _ in range(obj_count):
            pos = _align4(pos)
            if version >= 22:
                _path_id, byte_start, _byte_size, type_id = struct.unpack_from(bo + "qQIi", raw, pos)
                pos += 24
            else:
                _path_id, byte_start, _byte_size, type_id = struct.unpack_from(bo + "qIIi", raw, pos)
                pos += 20
            if not (0 <= type_id < len(class_ids) and class_ids[type_id] == 28):
                continue
            obj_pos = data_offset + byte_start
            (nlen,) = struct.unpack_from(bo + "i", raw, obj_pos)
            obj_pos += 4
            name = raw[obj_pos:obj_pos + nlen].decode("utf-8", "replace")
            if name.lower() != target_lower:
                continue
            obj_pos = _align4(obj_pos + nlen)
            obj_pos += 8  # m_ForcedFallbackFormat (4) + m_DownscaleFallback / m_IsAlphaChannelOptional (align4)
            if has_mips_stripped:
                w, h, _complete_size, _mips_stripped, fmt, _mip_count = struct.unpack_from(bo + "6i", raw, obj_pos)
                obj_pos += 24 + 48  # flags(4) + priority/count/dim(12) + GLTextureSettings(24) + lightmap/colorspace(8)
            else:
                w, h, _complete_size, fmt, _mip_count = struct.unpack_from(bo + "5i", raw, obj_pos)
                obj_pos += 20 + 48
            if has_platform_blob:
                (pblen,) = struct.unpack_from(bo + "i", raw, obj_pos)
                obj_pos = _align4(obj_pos + 4 + pblen)
            (ilen,) = struct.unpack_from(bo + "i", raw, obj_pos)
            obj_pos += 4
            img_bytes = raw[obj_pos:obj_pos + ilen]
            obj_pos = _align4(obj_pos + ilen)
            if not img_bytes and obj_pos + 12 <= len(raw):
                if version >= 22:
                    s_off, s_size = struct.unpack_from(bo + "QI", raw, obj_pos)
                    obj_pos += 12
                else:
                    s_off, s_size = struct.unpack_from(bo + "II", raw, obj_pos)
                    obj_pos += 8
                (slen,) = struct.unpack_from(bo + "i", raw, obj_pos)
                obj_pos += 4
                spath = raw[obj_pos:obj_pos + slen].decode("utf-8", "replace")
                sdata = files.get(spath.rsplit("/", 1)[-1])
                if sdata is not None:
                    img_bytes = sdata[s_off:s_off + s_size]
            cand = (name != texture, (w, h, fmt, img_bytes))
            if best is None or cand[0] < best[0]:
                best = cand
                if not cand[0]:
                    return cand[1]
    return best[1] if best is not None else None


def _ext4(v: int) -> int:
    return (v << 4) | v


def _ext5(v: int) -> int:
    return (v << 3) | (v >> 2)


def _ext6(v: int) -> int:
    return (v << 2) | (v >> 4)


def _etc2_block_rgb(data: bytes, off: int) -> tuple[int, int, int]:
    """Average RGB of one 8-byte ETC1/ETC2 color block (used when downsampling 4x4 blocks to card size)."""
    b0, b1, b2, b3 = data[off], data[off + 1], data[off + 2], data[off + 3]
    if (b3 & 2) == 0:  # individual mode
        return (
            (_ext4(b0 >> 4) + _ext4(b0 & 0xF)) >> 1,
            (_ext4(b1 >> 4) + _ext4(b1 & 0xF)) >> 1,
            (_ext4(b2 >> 4) + _ext4(b2 & 0xF)) >> 1,
        )
    r1, dr = b0 >> 3, (b0 & 7) - ((b0 & 4) << 1)
    g1, dg = b1 >> 3, (b1 & 7) - ((b1 & 4) << 1)
    b1v, db = b2 >> 3, (b2 & 7) - ((b2 & 4) << 1)
    r2, g2, b2v = r1 + dr, g1 + dg, b1v + db
    if not (0 <= r2 <= 31):  # T mode
        ra = ((b0 >> 1) & 0xC) | (b0 & 3)
        return (
            (_ext4(ra) + _ext4(b2 >> 4)) >> 1,
            (_ext4(b1 >> 4) + _ext4(b2 & 0xF)) >> 1,
            (_ext4(b1 & 0xF) + _ext4(b3 >> 4)) >> 1,
        )
    if not (0 <= g2 <= 31):  # H mode
        ra = (b0 >> 3) & 0xF
        ga = ((b0 & 7) << 1) | (b1 >> 7)
        ba = ((b1 >> 3) & 8) | ((b1 >> 1) & 7)
        rb = ((b1 & 1) << 3) | (b2 >> 5)
        gb = (b2 >> 1) & 0xF
        bb = ((b2 & 1) << 3) | (b3 >> 5)
        return (_ext4(ra) + _ext4(rb)) >> 1, (_ext4(ga) + _ext4(gb)) >> 1, (_ext4(ba) + _ext4(bb)) >> 1
    if not (0 <= b2v <= 31):  # Planar mode
        b4, b5, b6, b7 = data[off + 4], data[off + 5], data[off + 6], data[off + 7]
        ro = (b0 >> 1) & 0x3F
        go = ((b0 & 1) << 6) | ((b1 >> 1) & 0x3F)
        bo = ((b1 & 1) << 5) | ((b2 >> 3) & 0x18) | ((b2 & 3) << 1) | (b3 >> 7)
        rh = ((b3 >> 1) & 0x3E) | (b3 & 1)
        gh = (b4 >> 1) & 0x7F
        bh = ((b4 & 1) << 5) | (b5 >> 3)
        rv = ((b5 & 7) << 3) | (b6 >> 5)
        gv = ((b6 & 0x1F) << 2) | (b7 >> 6)
        bv = b7 & 0x3F
        gavg = (go + gh + gv) // 3
        return _ext6((ro + rh + rv) // 3), (gavg << 1) | (gavg >> 6), _ext6((bo + bh + bv) // 3)
    return (_ext5(r1) + _ext5(r2)) >> 1, (_ext5(g1) + _ext5(g2)) >> 1, (_ext5(b1v) + _ext5(b2v)) >> 1


def _encode_png(w: int, h: int, rows: bytes, *, has_alpha: bool) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6 if has_alpha else 2, 0, 0, 0)
    return _PNG_SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(rows, 3)) + chunk(b"IEND", b"")


def _extract_pure(bundle: bytes, texture: str, aspect: float) -> bytes | None:
    files = _unpack_unityfs(bundle)
    if not files:
        return None
    tex = _find_texture2d(files, texture)
    if tex is None:
        return None
    w, h, fmt, raw = tex
    if w <= 0 or h <= 0 or not raw:
        return None
    tw, th = display_size((w, h), aspect, max_width=FALLBACK_MAX_WIDTH, max_height=FALLBACK_MAX_HEIGHT)
    rows = bytearray()
    if fmt in (_FMT_ETC_RGB4, _FMT_ETC2_RGBA8):
        bw, bh = max(1, w >> 2), max(1, h >> 2)
        stride = 16 if fmt == _FMT_ETC2_RGBA8 else 8
        if len(raw) < bw * bh * stride:
            return None
        has_alpha = fmt == _FMT_ETC2_RGBA8
        rgb_off = 8 if has_alpha else 0
        x_map = [min(bw - 1, (ox * bw) // tw) * stride for ox in range(tw)]
        for oy in range(th):
            by = bh - 1 - min(bh - 1, (oy * bh) // th)  # Unity textures are stored bottom-up
            row_base = by * bw * stride
            rows.append(0)
            if has_alpha:
                for bx_off in x_map:
                    off = row_base + bx_off
                    r, g, b = _etc2_block_rgb(raw, off + rgb_off)
                    rows.extend((r, g, b, raw[off]))
            else:
                for bx_off in x_map:
                    r, g, b = _etc2_block_rgb(raw, row_base + bx_off)
                    rows.extend((r, g, b))
        return _encode_png(tw, th, bytes(rows), has_alpha=has_alpha)
    if fmt in (_FMT_RGB24, _FMT_RGBA32):
        bpp = 4 if fmt == _FMT_RGBA32 else 3
        if len(raw) < w * h * bpp:
            return None
        x_map = [min(w - 1, (ox * w) // tw) * bpp for ox in range(tw)]
        for oy in range(th):
            sy = h - 1 - min(h - 1, (oy * h) // th)
            row_base = sy * w * bpp
            rows.append(0)
            for sx_off in x_map:
                off = row_base + sx_off
                rows.extend(raw[off:off + bpp])
        return _encode_png(tw, th, bytes(rows), has_alpha=bpp == 4)
    return None


def content_type(data: bytes) -> str:
    """MIME type of cached news art bytes (PNG for pure-Python fallback, WebP for UnityPy/Pillow)."""
    return "image/png" if data.startswith(_PNG_SIG) else "image/webp"


def image_size(head: bytes) -> tuple[int, int] | None:
    """Pixel size from a cached WebP or PNG file's first 30 bytes (tests check the files' shape with it)."""
    if len(head) >= 24 and head[:8] == _PNG_SIG and head[12:16] == b"IHDR":
        return struct.unpack_from(">II", head, 16)
    return webp_size(head)


def webp_size(head: bytes) -> tuple[int, int] | None:
    """Pixel size from a WebP file's first 30 bytes (lossy VP8, lossless VP8L or extended VP8X)."""
    if len(head) < 30 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
        return None
    chunk = head[12:16]
    if chunk == b"VP8 ":
        return int.from_bytes(head[26:28], "little") & 0x3FFF, int.from_bytes(head[28:30], "little") & 0x3FFF
    if chunk == b"VP8L":
        b = int.from_bytes(head[21:25], "little")
        return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
    if chunk == b"VP8X":
        return int.from_bytes(head[24:27], "little") + 1, int.from_bytes(head[27:30], "little") + 1
    return None


def prebuild(game: "Game", image_ids: set[str]) -> tuple[int, list[str]]:
    """Extract every image id into art_dir (build time: the offline payload). Returns (files, missing ids). Fails,
    listing them all, when an id belongs to no family."""
    unknown = []
    for image_id in sorted(image_ids):
        try:
            family(image_id)
        except UnknownArt:
            unknown.append(image_id)
    if unknown:
        raise UnknownArt(f"news art: no image family (news_art.FAMILIES) for {unknown}")
    missing = []
    for image_id in sorted(image_ids):
        if image(game, image_id) is None:
            missing.append(image_id)
    return len(image_ids) - len(missing), missing
