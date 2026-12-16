"""Anvil book combines as recipes: 2x ENCHANTMENT_<E>_<N> -> 1x ENCHANTMENT_<E>_<N+1> (Hypixel's /av, Booster Cookie).

Seen in-game 2026-12-16 (bazaar/gui_record.txt, Rejuvenate I + I): combining two books costs 0 Exp Levels; the
"Apply Cost" in a book's lore is only for putting it on gear. The anvil menu: left book slot 29, right book slot 33,
result preview slot 13, 'Combine Items' slot 22 (after the click it becomes 'Anvil' / 'Claim the result item
above!' and slot 13 is clicked to take the book).

Which levels combine is NOT in any data we have (the official wiki closed in July 2026; 'Combinable in Anvil' in
lore only means "goes in an anvil", scrolls have it too). So:
- enchants with an enchanting-table max in NEU's constants/enchants.json combine only up to that max;
- ultimate enchants up to V;
- anything else is allowed, but only when the price gap looks like real arbitrage (output <= (1 + ROI_CAP) x two
  inputs): a level that only drops (Sharpness VII, Life Steal V) trades at 10-1000x two of the level below;
- an unverified pair whose two inputs cost more than PROBE_MAX is skipped (being wrong would be expensive);
- what the anvil itself says wins: a pair it refused is blocked, a pair it combined is verified (both remembered in
  anvil_learned.json) and skips the rules above.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import data

ROI_CAP = 5.0                 # unverified pairs: skip when the output sells for > (1 + ROI_CAP) x the two inputs
PROBE_MAX = 5_000_000         # unverified pairs: skip when the two input books cost more than this together (a wrong
                              # guess means reselling them: losing the spread + tax on a 250m pair would hurt). One
                              # successful combine verifies the pair; or add the output id to "ok" in anvil_learned.json.
ULTIMATE_MAX = 5
LEARNED_FILE = Path(__file__).resolve().parent.parent / "anvil_learned.json"
NEU_ENCHANTS_URL = "https://raw.githubusercontent.com/NotEnoughUpdates/NotEnoughUpdates-REPO/master/constants/enchants.json"

_BOOK = re.compile(r"^ENCHANTMENT_(.+)_(\d+)$")


def book_parts(pid: str):
    """'ENCHANTMENT_ULTIMATE_WISE_3' -> ('ULTIMATE_WISE', 3); anything else -> None."""
    m = _BOOK.match(pid or "")
    return (m.group(1), int(m.group(2))) if m else None


def book_id(ench: str, lvl: int) -> str:
    return f"ENCHANTMENT_{ench}_{lvl}"


def source_of(out: str):
    """The book two of which make `out` ('..._5' <- '..._4'), or None."""
    p = book_parts(out)
    return book_id(p[0], p[1] - 1) if p and p[1] > 1 else None


def load_table_max(refresh: bool = False) -> dict:
    """{enchant (lower case): highest enchanting-table level} from NEU (cached a week). {} when offline."""
    try:
        d = data.cached_json("neu_enchants.json", 7 * data.DAY_S,
                             lambda: json.loads(data.http_get(NEU_ENCHANTS_URL)), refresh)
        return {k.lower(): int(v) for k, v in (d.get("max_xp_table_levels") or {}).items()}
    except Exception:
        return {}


def load_learned(path: Path | None = None) -> dict:
    try:
        d = json.loads(Path(path or LEARNED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"ok": sorted(set(d.get("ok", []))), "blocked": sorted(set(d.get("blocked", []))),
            "suspect": sorted(set(d.get("suspect", [])))}


def remember(out: str, ok: bool, path: Path | None = None, sure: bool = True) -> str:
    """The anvil combined (ok) or didn't combine two of source_of(out) into `out`. A failure that might be lag
    (no preview, nothing saying why: sure=False) only makes the pair a suspect; a second one blocks it.
    -> the pair's state now: "ok" | "suspect" | "blocked"."""
    d = load_learned(path)
    if ok:
        state = "ok"
    elif sure or out in d["suspect"]:
        state = "blocked"
    else:
        state = "suspect"
    for k in ("ok", "blocked", "suspect"):
        d[k] = sorted((set(d[k]) | {out}) if k == state else (set(d[k]) - {out}))
    Path(path or LEARNED_FILE).write_text(json.dumps(d, indent=1), encoding="utf-8")
    return state


def allowed(out: str, products: dict, table_max: dict, learned: dict, roi_cap: float = ROI_CAP,
            probe_max: float = PROBE_MAX) -> tuple[bool, str]:
    """May the trader plan two of source_of(out) -> out? -> (yes, why)."""
    src = source_of(out)
    if not src:
        return False, "not a book above level I"
    if out in learned.get("blocked", ()):
        return False, "the anvil refused it before"
    if out in learned.get("ok", ()):
        return True, "verified in the anvil"
    ench, lvl = book_parts(out)
    cap = table_max.get(ench.lower())
    if cap is not None and lvl > cap:
        return False, f"above the enchanting-table max ({cap})"
    if ench.startswith("ULTIMATE_") and lvl > ULTIMATE_MAX:
        return False, f"ultimate above {ULTIMATE_MAX}"
    lo, hi = products.get(src), products.get(out)
    if lo is not None and hi is not None and lo.bid and hi.ask and hi.ask > (1 + roi_cap) * 2 * lo.bid:
        return False, f"output {hi.ask / (2 * lo.bid):.0f}x the inputs: probably a drop-only level"
    if lo is not None and lo.bid and 2 * lo.bid > probe_max:
        return False, f"unverified and the inputs cost {2 * lo.bid:,.0f} (> {probe_max:,.0f})"
    return True, "rules"


def recipes(products: dict, table_max: dict, learned: dict, roi_cap: float = ROI_CAP,
            probe_max: float = PROBE_MAX) -> list[dict]:
    """Anvil combines in the recipe format the engine uses ({output, count, ingredients, requires}, plus via)."""
    out = []
    for pid in products:
        src = source_of(pid)
        if src is None or src not in products:
            continue
        ok, _ = allowed(pid, products, table_max, learned, roi_cap, probe_max)
        if ok:
            out.append({"output": pid, "count": 1, "ingredients": {src: 2}, "requires": [], "via": "anvil"})
    return out
