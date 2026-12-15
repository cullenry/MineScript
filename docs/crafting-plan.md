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

## Step 2: multi-step chains (PLANNER DONE 2026-12-15; trader execution NOT built, on purpose)

Example chain: raw -> enchanted -> enchanted block, or an input that is itself cheaper to craft than to buy.

- **Planner (done).** `engine.enumerate_chains()` gives every item its cheapest source right now: a buy order at the
  top bid +0.1, or crafting it from its own cheapest parts, recursively up to `CHAIN_DEPTH = 3` levels (memoised; recipe
  cycles end at the depth limit). A product gets a chain opportunity when at least one ingredient is crafted rather
  than bought. `Opportunity.inputs` are the bought (leaf) items per final craft, and `Opportunity.steps` are the
  intermediates in craft order. So `size()` prices, times, slot-counts (leaves + 1) and load-counts the chain like any
  craft, and charges `craft_hours` per step. Intermediates must come out in whole crafts, and there are at most 8 leaves.
  Use it with `python bazaar_analyser.py plan --chains`. Tests: `ChainTest`.
- **Result on 2026-12-15 ~17:55 (38m, trader settings):** 38 chains enumerated, **none chosen**. The plan was the same
  with and without chains (33.5m/day, 13/14 slots, 15.5m used). Why:
  - Deep 160:1 chains (Ench Emerald/Diamond/Slime Block, Null Edge, Tessellated Ender Pearl) need 400-2,000 stacks of raw
    items per unit: hours of buy-order fills and 13-67 inventory loads per unit, for 2-25k profit per load.
  - Chains with a multi-ingredient intermediate (Molten Powder, Griffin stones, Water Orbs, Soulflow) need 5-17 buy
    orders. Order slots are the binding limit (a 2-slot flip earns 4-11m/day), so they lose.
  - The few that pass the trader's limits (raw Ender Pearl -> Absolute Ender Pearl, Ench Eye of Ender, Ench Iron)
    show 100-460% ROI: suspicious, low-volume NPC-priced raw items. They're rejected.
- **Trader execution, if a chain ever ranks:** store `steps` on the craft group; in `craft()`, Quick Craft each step's
  intermediate bottom-up (k sets x crafts per final), then the final; move the cost from the leaf lots to the product
  only at the end. Keep the "whole set fits in the inventory" rule (no partial intermediates in the ledger).
  Re-check now and then with `plan --chains` before building it.

## Out of scope

- **Auction House crafts.** Coflnet's craft page (Terminator, Wolfhound, Hephaestus…) sells on the AH: slow volume,
  needs bidding and listing, and usually slayer requirements. That would be a separate project.
- **Forge, minion and anvil recipes.**
