"""Which recipes YOUR account can craft: collection tiers, slayer levels and reputation, from unlocks.json.

Recipes carry `requires` lists (parsed from the NEU repo, see data.parse_requirements):
    ["collection", "Sand", 7] | ["slayer", "Enderman", 2] | ["reputation", "Mage", 500] | ["other", "<text>", 0]
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "unlocks.json"
ROMAN_OUT = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV"]


def _lower_keys(d) -> dict[str, int]:
    return {str(k).strip().lower(): int(v) for k, v in (d or {}).items() if not str(k).startswith("_")}


@dataclass
class Unlocks:
    all_unlocked: bool = False          # ignore requirements entirely
    default_collection: int = 0         # tier for any collection not listed
    default_slayer: int = 0             # level for any slayer not listed
    allow_other: bool = False           # requirements we can't parse ("other")
    collections: dict[str, int] = field(default_factory=dict)
    slayers: dict[str, int] = field(default_factory=dict)
    reputation: dict[str, int] = field(default_factory=dict)
    source: str = "defaults"

    def have(self, kind: str, name: str) -> int:
        key = name.lower()
        if kind == "collection":
            return self.collections.get(key, self.default_collection)
        if kind == "slayer":
            return self.slayers.get(key, self.default_slayer)
        if kind == "reputation":
            return self.reputation.get(key, 0)
        return 0

    def missing(self, recipe: dict) -> list[list]:
        if self.all_unlocked:
            return []
        out = []
        for req in recipe.get("requires") or []:
            kind, name, need = req
            if kind == "other":
                if not self.allow_other:
                    out.append(req)
            elif self.have(kind, name) < need:
                out.append(req)
        return out

    def allows(self, recipe: dict) -> bool:
        return not self.missing(recipe)


def load_unlocks(path: str | Path | None = None, all_unlocked: bool = False) -> Unlocks:
    p = Path(path) if path else DEFAULT_PATH
    if all_unlocked:
        return Unlocks(all_unlocked=True, source="--all-unlocked")
    if not p.exists():
        return Unlocks(source=f"{p.name} missing: assuming no unlocks")
    d = json.loads(p.read_text(encoding="utf-8"))
    return Unlocks(all_unlocked=bool(d.get("all_unlocked", False)),
                   default_collection=int(d.get("default_collection_tier", 0)),
                   default_slayer=int(d.get("default_slayer_level", 0)),
                   allow_other=bool(d.get("allow_unknown_requirements", False)),
                   collections=_lower_keys(d.get("collections")),
                   slayers=_lower_keys(d.get("slayers")),
                   reputation=_lower_keys(d.get("reputation")),
                   source=p.name)


def split_recipes(recipes: list[dict], unlocks: Unlocks) -> tuple[list[dict], list[dict]]:
    allowed, locked = [], []
    for r in recipes:
        (allowed if unlocks.allows(r) else locked).append(r)
    return allowed, locked


def fmt_req(req) -> str:
    kind, name, need = req
    if kind == "collection":
        return f"{name} {ROMAN_OUT[need] if 0 < need < len(ROMAN_OUT) else need}"
    if kind == "slayer":
        return f"{name} Slayer {need}"
    if kind == "reputation":
        return f"{name} rep {need:,}"
    return name


def fmt_reqs(reqs) -> str:
    return " + ".join(fmt_req(r) for r in reqs) if reqs else "nothing"


def unlock_value(products, names, locked: list[dict], unlocks: Unlocks, *, tax: float, share: float,
                 capital: float) -> list[dict]:
    """Rank what you're missing by the best quick-scan craft (order->offer) it would open up.
    -> [{"needs": str, "best": item name, "profit_day": float, "recipes": int}] sorted by profit_day."""
    from .scan import compute_crafts
    groups: dict[str, dict] = {}
    for r in locked:
        crafts = compute_crafts(products, names, [r], tax=tax, share=share, capital=capital,
                                show_suspicious=False)
        if not crafts:
            continue
        c = crafts[0]
        key = fmt_reqs(unlocks.missing(r))
        g = groups.setdefault(key, {"needs": key, "best": c.name, "profit_day": 0.0, "recipes": 0})
        g["recipes"] += 1
        if c.est_profit_day > g["profit_day"]:
            g["profit_day"], g["best"] = c.est_profit_day, c.name
    return sorted(groups.values(), key=lambda g: g["profit_day"], reverse=True)
