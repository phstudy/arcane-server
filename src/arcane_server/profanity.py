"""The client's name filter (gamedata constants profanityBlackListFuzzy / profanityBlackListExact /
profanityWhiteList), so the server refuses the names the client refuses: USERNAME_IS_RESTRICTED, for which the
client shows "Please choose a different name.".

Matches the client:
- The text is first normalized: combining marks dropped (the accents of decomposed letters), lower case, look-alike
  digits and signs read as letters (! 1 -> i, $ 5 -> s, ( -> c, 0 -> o, 3 -> e, 4 @ -> a, 6 8 -> b, 7 -> l) and other
  punctuation as a space. When that changes the length, the text is used as it is.
- A fuzzy word matches the normalized text with each letter repeated and spaces between letters allowed
  ("f+\\s*u+\\s*..."); an exact word matches the original text, ignoring case, only as a whole word (whitespace or the
  text's ends around it).
- A match is not counted where a white-listed word containing the bad word covers it ("assassin", "scunthorpe").
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from arcane_server.gamedata import Gamedata

_LOOK_ALIKE = {"!": "i", "1": "i", "$": "s", "5": "s", "(": "c", "0": "o", "3": "e", "4": "a", "@": "a",
               "6": "b", "8": "b", "7": "l"}


def _is_mark(c: str) -> bool:
    return unicodedata.category(c) == "Mn"


def _is_punctuation(c: str) -> bool:
    return unicodedata.category(c) in ("Pc", "Pd", "Ps", "Pe", "Pi", "Pf", "Po")


def normalize(text: str) -> str:
    """The text the fuzzy words are matched against (same length as `text`)."""
    marked = "".join(" " if _is_mark(c) else c for c in text)
    out = []
    for c in unicodedata.normalize("NFD", marked):
        if _is_mark(c):
            continue
        if c in _LOOK_ALIKE:
            out.append(_LOOK_ALIKE[c])
            continue
        low = c.lower() if len(c.lower()) == 1 else c
        out.append(" " if _is_punctuation(low) else low)
    result = unicodedata.normalize("NFC", "".join(out))
    return result if len(result) == len(marked) else marked


@dataclass(frozen=True)
class _Word:
    word: str
    exact: bool
    pattern: re.Pattern[str]


class Filter:
    def __init__(self, fuzzy: list[str], exact: list[str], white: list[str]):
        self.words = [_Word(w, False, re.compile("".join(c + "+\\s*" for c in w[:-1]) + w[-1] + "+"))
                      for w in fuzzy if w]
        self.words += [_Word(w, True, re.compile(re.escape(w), re.IGNORECASE)) for w in exact if w]
        self.good = {w.word: [g for g in white if w.word in g] for w in self.words}

    def _false_positive(self, w: _Word, start: int, end: int, original: str, normalized: str) -> bool:
        if w.exact:
            before_ok = start == 0 or normalized[start - 1].isspace()
            after_ok = end >= len(original) or normalized[end].isspace()
            if not (before_ok and after_ok):
                return True
        text = (original if w.exact else normalized).lower()
        for good in self.good.get(w.word, ()):
            g = good.lower()
            i = text.find(g)
            while i >= 0:
                if i <= start < i + len(g):
                    return True
                i = text.find(g, i + 1)
        return False

    def restricted(self, text: str) -> bool:
        normalized = normalize(text)
        for w in self.words:
            subject = text if w.exact else normalized
            for m in w.pattern.finditer(subject):
                if not self._false_positive(w, m.start(), m.end(), text, normalized):
                    return True
        return False


@cache
def _filter(fuzzy: tuple[str, ...], exact: tuple[str, ...], white: tuple[str, ...]) -> Filter:
    return Filter(list(fuzzy), list(exact), list(white))


def is_restricted(gd: Gamedata, name: str) -> bool:
    """True when the client's filter refuses `name` (player or club name)."""
    c = gd.single("constants")
    return _filter(tuple(c.get("profanityBlackListFuzzy") or ()), tuple(c.get("profanityBlackListExact") or ()),
                   tuple(c.get("profanityWhiteList") or ())).restricted(name)
