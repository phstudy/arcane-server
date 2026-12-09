"""Read-only access to static gamedata (the same content the client downloads as gamedata-static.bin).

The server reads the flatc JSON form (the content set's gamedata/gamedata-static.json, made with
`flatc --json --defaults-json --strict-json --raw-binary proto/gamedata.fbs -- gamedata-static.bin`), which carries
exactly the same data as the .bin served to clients.
Field names are camelCase as in proto/gamedata.fbs; ids are uint64 (JSON numbers). Union fields come as
`<name>_type` (member table name) + `<name>` (the table), e.g. inventoryItem.subData_type/subData.
"""

from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path
from typing import Any


_SHARED: dict[tuple[str, int, int], Gamedata] = {}

# Rewards the server pays as a different item than the client's row names. The 2021 Mistletokens (the Vacation Genie
# winter calendar, one 2020-21 passholder season) look exactly like the festival ones but nothing here spends them;
# the winter festival's coin (handlers/festivals.py "winter") is what its shop takes.
REWARD_ITEM_REPLACEMENTS = {7260808292467772: 3774104913733131}
# The tables whose reward entries carry those items (tests/test_login_calendars.py checks no other table does); the
# served .bin gets the same (served_gamedata.replace_reward_items).
_REWARD_TABLES = ("dailyReward", "passportSeason")


def _replace_reward_items(node: Any) -> Any:
    if isinstance(node, dict):
        out = {k: _replace_reward_items(v) for k, v in node.items()}
        if out.get("itemId") in REWARD_ITEM_REPLACEMENTS:
            out["itemId"] = REWARD_ITEM_REPLACEMENTS[out["itemId"]]
        return out
    if isinstance(node, list):
        return [_replace_reward_items(v) for v in node]
    return node


class Gamedata:
    def __init__(self, json_path: Path, locked_features: frozenset[str] = frozenset()):
        self.path = json_path
        self.locked_features = locked_features  # lockable features this server does not offer (with_legacy_features)

    @classmethod
    def shared(cls, json_path: Path) -> Gamedata:
        """One instance per file version in this process: what is derived from it (by_id tables, the caches other
        modules keep on it) is built once, not once per Game (tests start a Game per test). Read-only like any."""
        st = json_path.stat()
        key = (str(json_path.resolve()), st.st_mtime_ns, st.st_size)
        gd = _SHARED.get(key)
        if gd is None:
            _SHARED.clear()
            gd = _SHARED[key] = cls(json_path)
        return gd

    @cached_property
    def raw(self) -> dict[str, Any]:
        with self.path.open(encoding="utf-8") as f:
            raw = json.load(f)
        for name in _REWARD_TABLES:  # REWARD_ITEM_REPLACEMENTS
            if name in raw:
                raw[name] = _replace_reward_items(raw[name])
        return raw

    def table(self, name: str) -> list[dict[str, Any]]:
        """A top-level vector, e.g. table("unit"), table("campaign"). Empty list if absent."""
        v = self.raw.get(name)
        if v is None:
            return []
        return v if isinstance(v, list) else [v]

    def single(self, name: str) -> dict[str, Any]:
        """A top-level single struct/table, e.g. single("constants")."""
        v = self.raw.get(name)
        if isinstance(v, list):
            return v[0] if v else {}
        return v or {}

    def by_id(self, name: str) -> dict[int, dict[str, Any]]:
        cache = self.__dict__.setdefault("_by_id", {})
        if name not in cache:
            cache[name] = {int(row["id"]): row for row in self.table(name) if "id" in row}
        return cache[name]

    def lockable_feature_entries(self) -> list[dict[str, Any]]:
        """The lockable features in force (constants.lockableFeaturesRef's table, else the legacy list in constants)."""
        constants = self.single("constants")
        table = self.by_id("lockableFeatures").get(constants.get("lockableFeaturesRef", 0), {})
        return table.get("lockableFeaturesList") or constants.get("lockableFeaturesLegacy", [])

    def with_legacy_features(self, features: frozenset[str], locked: frozenset[str] = frozenset()) -> Gamedata:
        """This gamedata with the named lockable features' entries in force replaced by their entries in
        constants.lockableFeaturesLegacy (the rule an older release shipped), as served_gamedata.serve_legacy_features
        rewrites the .bin clients get, so the server evaluates what the clients were told; the `locked` features'
        entries never unlock (NeverUnlock: a feature this server does not offer; the client reads only the player's
        unlocked features). One instance per feature set (cached here): what is derived from it is built once."""
        if not features and not locked:
            return self
        variants = self.__dict__.setdefault("_legacy_variants", {})
        if (features, locked) not in variants:
            variants[(features, locked)] = self._legacy_variant(features, locked)
        return variants[(features, locked)]

    def _legacy_variant(self, features: frozenset[str], locked: frozenset[str] = frozenset()) -> Gamedata:
        constants = self.single("constants")
        legacy = {e.get("feature"): e for e in constants.get("lockableFeaturesLegacy", [])}
        missing = sorted(features - legacy.keys())
        if missing:
            raise ValueError(f"no legacy lockable feature entry for {', '.join(missing)}")
        ref = constants.get("lockableFeaturesRef", 0)
        tables = []
        for t in self.table("lockableFeatures"):
            if t.get("id") == ref:
                t = {**t, "lockableFeaturesList": [
                    dict(legacy[e["feature"]]) if e.get("feature") in features
                    else {**e, "unlockRequirement": "NeverUnlock"} if e.get("feature") in locked else e
                    for e in t.get("lockableFeaturesList", [])]}
            tables.append(t)
        out = Gamedata(self.path, locked)
        out.__dict__["raw"] = {**self.raw, "lockableFeatures": tables}
        return out
