# Bazaar analyser

A read-only Hypixel SkyBlock Bazaar planner. It's plain Python 3 using only the standard library. It needs **no API key, no Minecraft
and no account**, and it never places orders. It reads public data and tells you what to trade, how much, and how long each step should take.

Background on how the Bazaar works: `../docs/bazaar-how-it-works.md`.

## Commands (run from this folder)

```powershell
python bazaar_analyser.py plan  --capital 10m                    # best portfolio for your bankroll + exact orders
python bazaar_analyser.py grow  --capital 10m --target 300m      # compounding simulation / time to target
python bazaar_analyser.py trend ENCHANTED_COAL                   # 7-day price trend, volatility, spike score
python bazaar_analyser.py item  ENCHANTED_DIAMOND                # order book + flip/recipe maths for one item
python bazaar_analyser.py unlocks                                # which missing collections/slayers would earn most
python bazaar_analyser.py flips | crafts                         # quick unsized market scans
python bazaar_analyser.py execution                              # the auto-trader's quoted vs realised spread (trader.log)
python -m unittest -v                                            # offline tests
```

Common options:
- `--capital 10m`
- `--flipper 0|1|2`: tax 1.25 / 1.125 / 1% and order slots 14 / 21 / 28 (override slots with `--slots`).
- `--unlocks FILE` (default `unlocks.json`) / `--all-unlocked`: which crafts your account can make.
- `--tax X`: overrides the base tax.
- `--no-mayor`: skips the Derpy 4× check.
- `--share 5`: % of an item's flow you'd win with no rivals.
- `--refresh`
- `--watch 60`

Planning options (plan/grow):
- `--max-hours 12`: longest acceptable cycle.
- `--slots 14`: your order limit.
- `--cycles-per-day 4`
- `--risk 0.5`: 0 = ignore volatility.
- `--max-position 25`: % of capital in one position.
- `--min-roi 2`
- `--min-daily-coins 5m`: real-flow floor per leg.
- `--show-suspicious`
- `--chains`: also consider multi-step crafts (an ingredient crafted from its own cheapest parts, up to 3 levels).
- `--no-anvil`: leave out anvil book combines (see below). They're included by default in plan/grow/crafts.
- `--no-trends`
- `--no-execution`: plan at the quoted spread instead of the costs measured from `trader.log`.
- `--alternatives 5`
- `--csv`

## Anvil book combines (`bz/anvil.py`, `anvil_learned.json`)

Two books of level N make one of level N+1 in the anvil (`/av`, needs the Booster Cookie). Combining two books costs
**0 XP levels**; the "Apply Cost" on a book is only paid when you put it on gear. These combines become recipes
(`2x ENCHANTMENT_X_N -> ENCHANTMENT_X_N+1`), so the engine ranks them alongside normal crafts. With `--chains`, it also
plans several levels at once, e.g. 72x Rejuvenate II -> 36 III -> 18 IV -> 9 V.

No data source lists how high each enchant can be combined (the official wiki closed in July 2026), so a pair is
planned only when all of these hold:
- the enchant isn't above its enchanting-table max from NEU, e.g. Sharpness stops at V because VI and VII only drop;
- ultimates go up to V at most;
- the output isn't priced at more than 6x its two inputs (that price gap means a drop-only level);
- an unverified pair's inputs cost 5m or less in total.

Whatever the anvil itself does overrides these rules. A combine that works is saved as verified ("ok") and a refused
one as blocked, in `anvil_learned.json`. To unlock an expensive pair you know works, add its output id to "ok".
Book combines may return up to 500% (`Settings.max_anvil_roi`; normal crafts are capped at 100%). Books count as one
item per inventory slot.

## Craft requirements (`unlocks.json`)

Most recipes need something unlocked first:
- a **collection tier**, e.g. Enchanted Glass needs Sand VII;
- a **slayer level**, e.g. Null Ovoid needs Enderman Slayer 2;
- or **reputation** (a few Crimson Isle items).

These come from the NEU repo (`crafttext`, `slayer_req`, `reputation_req`) and are stored on every recipe as `requires`.

**Import them automatically** (best):
1. Get a Hypixel API key at https://developer.hypixel.net.
2. Run `python bazaar_analyser.py import-unlocks <player> <profile> --key YOUR_KEY`.
   The key is saved to the git-ignored `hypixel_key.txt`, so later runs need just `import-unlocks <player> <profile>`.
   In-game you can run `\bazaar import <player> <profile>`.
3. The import reads your co-op collection counts and unlocked tiers, skill XP, slayer XP and claimed levels, and Mage/Barbarian rep.
   The profile's Collections and Skills API settings must be on.

Or edit `unlocks.json` by hand:
- per-collection tiers, slayer levels and reputation;
- `default_collection_tier` and `default_slayer_level` for anything you don't list.

The shipped file has everything at 0, so only recipes with no requirement and plain flips are used.
`plan`, `grow` and `crafts` skip locked recipes. `item` marks each recipe LOCKED/unlocked. `unlocks` ranks what you're missing
by the best craft it would open.

Caveats:
- Recipe data is community-maintained, so a few items have empty requirement text. Check `/recipes` in-game before buying.
- Forge recipes (which need Heart of the Mountain) aren't used at all, only crafting-table recipes.

## How `plan` decides

1. **Opportunities:** every order flip, plus four routes (Order/Insta → Offer/Insta) for each crafting recipe whose
   ingredients and product all trade on the Bazaar (about 328 recipes).
2. **Sizing** (`engine.size`): the largest batch that fits ALL of these limits:
   - the capital cap;
   - a fill time within `--max-hours`. Fill rate = the side's flow × share × crowd/(crowd + competing orders),
     using the CORRECT flow: buy orders fill from `sellMovingWeek`, sell offers from `buyMovingWeek`;
   - ≤2% of weekly flow per leg;
   - ≤50% of visible depth for instant legs;
   - inventory handling time (35×64 items per load, about 20 s each).

   Several batch sizes are tried per item.
3. **Pricing:** instant legs walk the order book (slippage). Queued legs use the *true* top ±0.1: tiny "ghost" levels holding
   less than 10% of your quantity are skipped. Tax applies to sales only.
   **Execution costs** (when `trader.log` has fills; `--no-execution` to turn off): the orders are still placed at those
   prices, but cost and revenue use what the auto-trader really got on each item (`bz/execution.py`). That means
   buy × (1 + outbid chase) and sell × (1 + adverse-selection markout + undercut slip). Each item's estimate is
   shrunk toward the all-item average, and only costs are applied, never lucky gains. Background:
   `../docs/bazaar-how-it-works.md` "Spread economics".
4. **Reality checks:**
   - every leg needs ≥5m coins/day of real flow at our price (this kills lowball-bait markets);
   - flips over 30% or crafts over 100% per cycle count as suspicious;
   - `FALLING` items are dropped.
5. **Trends** (Coflnet 7-day history, fetched only for the shortlist):
   - value = the lower of today's margin and the 7-day-median margin (`TRANSIENT` when today's is more than 2× the norm);
   - `SPIKE` (today's price is more than 2σ above its mean) prices the sale at the median;
   - the drift is the slope × fit R²;
   - the risk charge is volatility × √horizon, capped by the NPC floor (`NPC-SAFE` when the floor ≥ cost).
6. **Allocation** (`planner.build_plan`):
   - rank products by daily profit per share of the scarcest resource (capital, order slots, sell-offer value);
   - for each product, take the batch size with the highest daily profit that still fits;
   - one position per product, and never two positions buying the same ingredient by order.
7. **Growth** (`grow`): re-plans every day with the new capital and banks that day's risk-adjusted profit. It uses today's market for every
   day, so it shows how the strategy scales, not a forecast.

Treat the numbers as **optimistic ceilings**. Real fills, undercutting, price moves, recipe unlocks and your own time will cut them.
Re-run `plan` every session.

## Code layout (`bz/`)

| Module | Role |
|---|---|
| `data.py` | HTTP + caching, Bazaar parsing (side-inversion handled), item names + NPC prices, mayor/Derpy, NEU recipes |
| `book.py` | depth walking (`walk`) and ghost-resistant top of book (`true_top`) |
| `history.py` | Coflnet history → `Trend` (slope, R², volatility, z-score, 24h change, demand/supply change) |
| `engine.py` | `Settings`, `Opportunity` enumeration, `size()` (pricing, timing, trends, risk, flags), `viable()` |
| `planner.py` | variants, resource-aware allocation, shortlist → trends two-pass, growth simulation |
| `scan.py` | quick top-of-book `flips`/`crafts` scans |
| `unlocks.py` | `unlocks.json` loading, which recipes you can craft, ranking missing unlocks by value |
| `anvil.py` | anvil book combines as recipes, which levels are trusted, `anvil_learned.json` |
| `cli.py` | argparse + output |

Cache: `.cache/` (git-ignored). Bazaar data is cached for 20 s, items 24 h, recipes 7 days, history 30 min, mayor 1 h.
