"""Which recipes YOUR account can craft: collection tiers, slayer levels and reputation, from unlocks.json.

Recipes carry `requires` lists (parsed from the NEU repo, see data.parse_requirements):
    ["collection", "Sand", 7] | ["slayer", "Enderman", 2] | ["reputation", "Mage", 500] | ["other", "<text>", 0]
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "unlocks.json"
ROMAN_OUT = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV"]


KEY_FILE = Path(__file__).resolve().parent.parent / "hypixel_key.txt"     # git-ignored
SLAYER_BOSSES = {"zombie": "Zombie", "spider": "Spider", "wolf": "Wolf", "enderman": "Enderman",
                 "blaze": "Blaze", "vampire": "Vampire"}
SLAYER_XP = {"zombie": [5, 15, 200, 1000, 5000, 20000, 100000, 400000, 1000000],
             "spider": [5, 25, 200, 1000, 5000, 20000, 100000, 400000, 1000000],
             "wolf": [10, 30, 250, 1500, 5000, 20000, 100000, 400000, 1000000],
             "enderman": [10, 30, 250, 1500, 5000, 20000, 100000, 400000, 1000000],
             "blaze": [10, 30, 250, 1500, 5000, 20000, 100000, 400000, 1000000],
             "vampire": [20, 75, 240, 840, 2400]}


def norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _lower_keys(d) -> dict[str, int]:
    return {norm(k): int(v) for k, v in (d or {}).items() if not str(k).startswith("_")}


@dataclass
class Unlocks:
    all_unlocked: bool = False          # ignore requirements entirely
    default_collection: int = 0         # tier for any collection not listed
    default_slayer: int = 0             # level for any slayer not listed
    allow_other: bool = False           # requirements we can't parse ("other")
    collections: dict[str, int] = field(default_factory=dict)
    slayers: dict[str, int] = field(default_factory=dict)
    reputation: dict[str, int] = field(default_factory=dict)
    account: dict = field(default_factory=dict)       # coins, bazaar_flipper, cookie_buff... from the import
    source: str = "defaults"

    def have(self, kind: str, name: str) -> int:
        key = norm(name)
        if kind == "collection":
            for k in (key, "raw" + key, key.removeprefix("raw")):      # "Salmon" vs "Raw Salmon"
                if k in self.collections:
                    return self.collections[k]
            return self.default_collection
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
                   account=d.get("account") or {},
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


# ---------------------------------------------------------------- import from the Hypixel API

def read_key(key: str | None = None) -> str | None:
    """--key (saved to hypixel_key.txt for next time) > HYPIXEL_API_KEY env var > hypixel_key.txt."""
    if key:
        KEY_FILE.write_text(key.strip(), encoding="utf-8")
        return key.strip()
    if os.environ.get("HYPIXEL_API_KEY"):
        return os.environ["HYPIXEL_API_KEY"].strip()
    return KEY_FILE.read_text(encoding="utf-8").strip() if KEY_FILE.exists() else None


def _get_json(url: str, key: str | None = None) -> dict:
    import urllib.request
    from .data import USER_AGENT
    headers = {"User-Agent": USER_AGENT}
    if key:
        headers["API-Key"] = key
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return json.loads(r.read())


def player_uuid(name: str) -> str:
    return _get_json(f"https://api.mojang.com/users/profiles/minecraft/{name}")["id"]


def _tier_from(amount: float, tiers: list[dict]) -> int:
    return max([t["tier"] for t in tiers if amount >= t["amountRequired"]], default=0)


def unlocks_from_profile(profile: dict, uuid: str, coll_res: dict, skill_res: dict) -> tuple[dict, list[str]]:
    """Hypixel profile JSON -> unlocks.json fields. Returns (fields, warnings)."""
    warnings: list[str] = []
    members = profile.get("members") or {}
    me = members.get(uuid) or {}
    # collections: co-op total counts -> tiers, and the tiers the game says are unlocked; take the higher
    totals: dict[str, float] = {}
    for m in members.values():
        for cid, n in (m.get("collection") or {}).items():
            totals[cid] = totals.get(cid, 0) + n
    if not totals:
        warnings.append("No collection data: the Collections API setting is probably off for this profile.")
    unlocked: dict[str, int] = {}
    for entry in (me.get("player_data") or {}).get("unlocked_coll_tiers") or []:
        cid, _, t = entry.rpartition("_")
        if t.lstrip("-").isdigit() and int(t) > 0:
            unlocked[cid] = max(unlocked.get(cid, 0), int(t))
    collections: dict[str, int] = {}
    for cat in coll_res["collections"].values():
        for cid, info in cat["items"].items():
            collections[info["name"]] = max(_tier_from(totals.get(cid, 0), info["tiers"]), unlocked.get(cid, 0))
    # skills (a few recipes say "Requires: Enchanting 10"): stored alongside collections, same lookup
    exp = (me.get("player_data") or {}).get("experience") or {}
    if not exp:
        warnings.append("No skill data: the Skills API setting is probably off.")
    for sid, info in skill_res["skills"].items():
        xp = exp.get(f"SKILL_{sid}", 0)
        collections[info["name"]] = max([l["level"] for l in info["levels"] if xp >= l["totalExpRequired"]], default=0)
    # slayers: highest of XP thresholds and claimed levels
    slayers = {}
    bosses = (me.get("slayer") or {}).get("slayer_bosses") or {}
    for boss, label in SLAYER_BOSSES.items():
        b = bosses.get(boss) or {}
        by_xp = sum(1 for need in SLAYER_XP[boss] if b.get("xp", 0) >= need)
        claimed = [int(m.group(1)) for k in (b.get("claimed_levels") or {}) if (m := re.match(r"level_(\d+)", k))]
        slayers[label] = max([by_xp] + claimed)
    nether = me.get("nether_island_player_data") or {}
    reputation = {"Mage": int(nether.get("mages_reputation", 0)), "Barbarian": int(nether.get("barbarians_reputation", 0))}
    # account: spendable coins (purse + personal bank + co-op bank if visible), Bazaar Flipper tier, cookie
    prof = me.get("profile") or {}
    purse = float((me.get("currencies") or {}).get("coin_purse", 0))
    bank = float(prof.get("bank_account", 0)) + float((profile.get("banking") or {}).get("balance", 0) or 0)
    upgrades = (profile.get("community_upgrades") or {}).get("upgrade_states") or []
    flipper = max([u.get("tier", 0) for u in upgrades if "bazaar" in str(u.get("upgrade", "")).lower()
                   or "flipper" in str(u.get("upgrade", "")).lower()], default=0)
    account = {"coins": round(purse + bank), "purse": round(purse), "bank": round(bank),
               "bazaar_flipper": min(flipper, 2), "cookie_buff": bool(prof.get("cookie_buff_active", False)),
               "skyblock_level": int((me.get("leveling") or {}).get("experience", 0)) // 100,
               "coop_members": len(members)}
    if (profile.get("banking") or {}).get("balance") is None and len(members) > 1:
        warnings.append("Co-op bank not visible (Banking API off?); counted purse + personal bank only.")
    return {"collections": dict(sorted(collections.items())), "slayers": slayers, "reputation": reputation,
            "account": account}, warnings


def import_unlocks(player: str, profile_name: str | None, key: str, path: Path = DEFAULT_PATH) -> tuple[dict, list[str]]:
    """Fetch the player's SkyBlock profile and rewrite unlocks.json from it."""
    uuid = player_uuid(player)
    data = _get_json(f"https://api.hypixel.net/v2/skyblock/profiles?uuid={uuid}", key)
    profiles = data.get("profiles") or []
    if not profiles:
        raise RuntimeError(f"No SkyBlock profiles for {player}.")
    if profile_name:
        chosen = next((p for p in profiles if p.get("cute_name", "").lower() == profile_name.lower()), None)
        if chosen is None:
            raise RuntimeError(f"No profile '{profile_name}'. Profiles: {', '.join(p.get('cute_name', '?') for p in profiles)}")
    else:
        chosen = next((p for p in profiles if p.get("selected")), profiles[0])
    coll_res = _get_json("https://api.hypixel.net/v2/resources/skyblock/collections")
    skill_res = _get_json("https://api.hypixel.net/v2/resources/skyblock/skills")
    fields, warnings = unlocks_from_profile(chosen, uuid, coll_res, skill_res)
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    out = {"_help": old.get("_help", []),
           "_imported": {"player": player, "profile": chosen.get("cute_name"), "at": time.strftime("%Y-%m-%d %H:%M")},
           "all_unlocked": False, "default_collection_tier": 0, "default_slayer_level": 0,
           "allow_unknown_requirements": bool(old.get("allow_unknown_requirements", False)), **fields}
    path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    return out, warnings
