# bzauto crafting: next steps (written 2026-12-15)

## Where things stand

- `\bzauto` already crafts **one-ingredient** recipes (`CRAFTING=True`). It buys the ingredient by buy order, opens
  `/craft`, clicks the Quick Craft suggestion whose `sb_id` is the output once per craft, then lists the output.
  The code is `Trader.craft()`, `margin_for()`, the `craft_to/craft_q/craft_count` fields on the ledger's `ItemState`,
  and the craft branch in `cycle()` step 4.
- Crafting menu facts come from the user's recording (`bazaar/gui_record.txt`, 13:09):
  - `/craft` opens "Craft Item" (45 slots): the grid is 10-12/19-21/28-30 and the result is slot 23.
  - Quick Craft suggestions sit in slots 16/25/34 and carry `sb_id`. Their lore reads
    "Craftable: Nx / Ingredients: / 160x Cobblestone / Click to craft!".
  - "More Quick Craft Options" (slot 26) opens "Quick Crafting", which lists **every** recipe the inventory can make,
    from slot 10 on.
  - One click = one craft.
- The planner (`bz/engine.py`) already prices multi-ingredient recipes. The trader filters them out with
  `len(r["ingredients"]) == 1`.

## Why this matters (planner, 22m cap, 2026-12-15 ~14:10)

| Craft | Ingredients | Profit/day | Cost | ROI |
|---|---|---|---|---|
| Tarantula Silk | 2 | 13.7m | 22.0m | 9.7% |
| Precursor Apparatus | 6 | 8.7m | 10.5m | 23.6% |
| Box of Fishing Bait (Whale) | 3 | 7.2m | 2.6m | 27.3% |
| Molten Powder | 2 | 6.3m | 22.0m | 9.7% |
| Moondew | 2 | 3.6m | 1.4m | 21.0% |
| best one-ingredient craft (Absolute Ender Pearl) | 1 | 2.8m | 1.7m | 28.8% |
| current flips for comparison | 1 | 3.8-5.5m | | |

So multi-ingredient crafts (8 of the 24 viable crafts) beat the flips. One-ingredient crafts don't.
Recheck these numbers before building, because spreads move.

## Step 1: multi-ingredient crafts that use only Bazaar ingredients (BUILT 2026-12-15, awaiting live test)

Done as described below. Details and the 22m planner result are in PROGRESS.md (2026-12-15 afternoon). Differences from
the plan: the group key is `craft_to` itself (plus `craft_n` and `craft_stop`), multi-ingredient batches are capped at one
inventory, and the planner knows about that cap too (`Settings.multi_craft_units`).

1. **Planner slot cost.** A craft with k ingredients needs k buy orders plus 1 sell offer. Check that
   `engine`/`planner` charge `len(inputs) + 1` order slots (not 2). If they don't, a 6-ingredient craft looks far
   cheaper in slots than it is.
2. **Craft group in the ledger.** One craft plan → one ingredient `ItemState` per input, all pointing at the same
   `craft_to`, with per-input `craft_q`. Add a group/plan id so the rebuy, cancel and finish logic treats them as one
   unit. If one ingredient's order gets cancelled (outbid, not worth chasing), decide whether to sell the others
   back or keep chasing it. Simplest rule: keep chasing while the whole craft's margin, at current prices, is
   above `min_margin`.
3. **Margin.** `margin_for()` must price the whole recipe: the sum over inputs of `q × price` (the buy price for
   inputs being bought, the held cost for inputs already held) against the output's `ask − 0.1` after tax.
   `decide_buy` already accepts a `margin=` callback.
4. **Crafting.** Craft once every input is held: k = min over inputs of held // q. Quick Craft works for
   multi-ingredient recipes too, because it lists anything the inventory can make, so `craft()` barely changes.
   Count the used amounts of every input after closing, and set the output cost to the sum of the input costs.
5. **Inventory.** Size a batch so that the sum of the input stacks fits in the free slots (`CRAFT_MAX_LOADS`). Claim
   all inputs before crafting: a half-claimed set can block space.
6. **Tests.** Extend `bazaar/test_bzauto_sim.py` (FakeBazaar) with a 2-ingredient craft covering plan → both buys
   filled → craft → sell, and one ingredient outbid while the other is held.
7. **Live test.** `\bzauto dry`, then a small cap. Watch for `PLAN CRAFT` and "Crafted" in `bazaar/trader.log`.

## Step 2: multi-step chains (BUILT 2026-12-15 evening: planner + trader; awaiting a live chain)

Example chain: raw -> enchanted -> enchanted block, or an input that is itself cheaper to craft than to buy.

**Planner** (`bz/engine.py`):
- `enumerate_chains()` gives every item its cheapest source right now: a buy order (top bid +0.1), or crafting it from
  its own cheapest parts, recursively up to `CHAIN_DEPTH = 3` levels (memoised; recipe cycles end at the depth limit).
  A product gets a chain when at least one ingredient is crafted rather than bought (cheaper, or not on the Bazaar).
  - `Opportunity.inputs` = bought (leaf) items per final craft (summed across branches).
  - `steps` = intermediates in craft order, `(item, crafts per final, units per craft, ingredients)`, merged per
    intermediate.
  - `final` = the final recipe's own ingredients. At most 8 leaves; intermediates must come out in whole crafts.
- `chain_footprint()`: an item whose ONLY use is a one-ingredient step (raw -> enchanted) is compressed as it arrives.
  Everything else (inputs of multi-ingredient steps) must be held together. `size()` caps chains by that footprint, and
  raw compressed items by `chain_max_loads` (12) inventories.
- Hands-on time counts **Quick Craft clicks**: one click per craft, every step included, `secs_per_click` 1.1 s, for
  every craft (one-step too). One Absolute Ender Pearl from raw pearls = 81 clicks.
- `viable()`: chains have their own ROI ceiling `max_chain_roi` (500%). Raw compaction really returns 100-400% because
  raw items are dumped in bulk (Ender Pearl 176M/week, top bid 6.4; Iron Ingot 158M/week at 0.7). It's inventory and
  clicks that limit it, not fake markets.
- `python bazaar_analyser.py plan --chains`.

**Trader** (`scripts/bzauto.py`, `CHAINS = True`):
- Ledger: every leaf member carries `craft_steps` (the full craft list, the final last). Intermediates the trader
  crafts become members with `craft_mid=True` (never bought, never sold while the group runs). Cost moves step by step.
- `craft_chain()`: each cycle it goes deepest step first, crafting each step as far as held items allow and the plan
  still needs (`chain_plan`: top-down, intermediates already made are used first), then the final once a set is there.
  At most `MAX_CLICKS_PER_PASS = 150` clicks per pass (the rest next cycle). A dropped chain only crafts toward
  complete finals (`chain_sets`).
- Buy top-ups use what's missing after the intermediates already made. `margin_for` values the whole chain
  (`chain_cost`: everything held at cost + the missing leaves at the buy price).
- Sizing `chain_fit()`: what waits together + the product fits the free slots, and compressed raw items take
  <= `CHAIN_MAX_LOADS` inventories.
- One chain at a time (they share the inventory). Step items of a running chain are "busy" for other trades.
  `inventory_counts` recognises intermediates by SkyBlock id even when they aren't Bazaar products.
- When a group ends, intermediates the Bazaar doesn't sell are written off as a loss (and left to the player).
  Ones it does sell are listed.
- `pick_flips` builds the plan with and without chains and keeps the better one. The greedy allocation would otherwise
  let one chain push out two better flips.
- Tests: `ChainTest` in test_bzauto_sim.py (deep chain compressed on arrival, two-ingredient final, dropped chain
  write-off, chain_plan/sets, fit) and `ChainTest` in test_bazaar_analyser.py.

**Comparison, 2026-12-15 ~18:30, 38m, trader settings** (planner m/day; optimistic, it assumes 48 re-runs a day):

| Slots | Flips + crafts | With chains | Best chain (not chosen) |
|---|---|---|---|
| 14 | 41.5m | 41.5m | Ench Eye of Ender 4.2m/day, Absolute Ender Pearl 3.0m/day |
| 21 | 54.8m | 54.8m | same |
| 28 | 64.4m | 64.4m | same |

Before click time was modelled, chains added +1.0m/day at 21 slots and +6.6m/day at 28. With clicks they lose to the
weakest flip at every slot count on today's market. The trader picks them up automatically when that changes.
Bazaar Flipper is worth about +13m/day at 21 slots and +23m/day at 28 (same snapshot).

**Personal Compactor** (added later the same night): `COMPACTOR` in bzauto lists what the user's compactor makes
(Enchanted Ender Pearl). Its raw input is never flipped or one-step-crafted. In a chain, the compactor's step is booked by
`sync_compactor()` (no clicks), and the planner skips its click time (`Settings.auto_crafted`). That lets the Absolute
Ender Pearl chain (raw pearls) into the plan, worth ~+0.2m/day at 14 slots and ~+0.7m/day at 28.

**Unverified live:** that Quick Craft offers vanilla steps (Blaze Rod -> Blaze Powder, Coal -> Block of Coal) and NEU's
alternate recipes (160 Block of Coal -> 9 Enchanted Coal). The first live chain will show it. Two "not offered"
failures in a row drop the group as usual.

## Out of scope

- **Auction House crafts.** Coflnet's craft page (Terminator, Wolfhound, Hephaestus…) sells on the AH: slow volume,
  needs bidding and listing, and usually slayer requirements. That would be a separate project.
- **Forge, minion and anvil recipes.**
