"""The client's English localization, for text the server writes itself (club chat lines, war news) where the client
shows its own localization of the key instead and English is only the readable fallback."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from arcane_server.game import Game


@cache
def _table(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            k, sep, v = line.rstrip("\n").partition("|")
            if sep:
                out[k] = v
    return out


def english(game: Game) -> dict[str, str]:
    """Every key of the content set's English localization (read once per file); none for code without a content
    set (the club import tools' club_import.Store: lines they post show their keys until the client localizes them)."""
    content = getattr(game, "content", None)
    return _table(content.localization_path("English")) if content is not None else {}


def language(game: Game, name: str | None) -> dict[str, str]:
    """Every key of one client language's localization (GameLanguage name), English where the set lacks the
    language or the key."""
    en = english(game)
    content = getattr(game, "content", None)
    if content is None or not name or name == "English":
        return en
    return {**en, **_table(content.localization_path(name))}


def render(game: Game, key: str, params: list[str] | tuple[str, ...] = (), localized: frozenset[int] = frozenset()) -> str:
    """`key` in English, string.Format'ed with `params` as the client does; the params at the `localized` indexes
    are keys themselves, shown in English."""
    table = english(game)
    text = table.get(key, key)
    for i, p in enumerate(params):
        text = text.replace("{" + str(i) + "}", table.get(p, p) if i in localized else p)
    return text
