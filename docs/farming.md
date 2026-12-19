# Garden farming: `\farm` + gear plan

Written 2026-12-15. Sources: the NEU item repo (item stats and requirements), the Hypixel wiki Farming Guide /
Garden / Farming Fortune / Pests / Sacks pages (read 2026-12-15), live Bazaar and Auction House prices at 19:50,
and the Kiwi profile from the API (Farming 17, Garden XP 360 = **Garden level 4**, 76m coins).

## 1. What `\farm` does

`scripts/farm.py` walks a lane farm in the Garden with left click held. It turns round at each lane end and
`/warp garden`s back to the start after each lap. Every 4-8 minutes it stops and runs **one `\bzauto` cycle**
through `/bz`, which needs a Booster Cookie (you have one). An order filling can end the farming stretch early,
after 2.5 minutes. Farming and Bazaar trading then earn at the same time.

Selling the crops: before each cycle it runs `/gfs <item> <n>` to move the crop's **enchanted** forms out of your
sacks, and books them in the trader's ledger at the instant-sell price. bzauto lists them with a sell offer
(Ench Carrot: ~261 by offer vs ~234 by instant sell, about +11%). There is one offer per item; the sack holds the
rest until that offer sells. Each pull is capped at 16 stacks, 5m coins, and about one hour of the item's Bazaar
buy flow. Farm stock does **not** count against the trader's coin cap. The trader never flips or crafts the
farm's crops.

Safety: it stops with the alarm (as bzauto does) if the camera turns without the farm doing it, you get
teleported, the held slot changes, a menu opens, you leave the Garden, or a DM or staff message shows in chat.
Pressing a key or moving the mouse just pauses it; it carries on from the farm start 5 s after you stop.
It takes breaks: every 50-100 farming minutes, 3-10 minutes, while the trader keeps trading.

### Quick start on a /desk preset (the Carrot or Potato preset, checked on Plot 1, 2026-12-16)
The default Carrot preset: crops x -45..44, z -143..-50, with a water channel under a wooden beam every 9th
column, so the strips are 4, 8 (x9) and 4 wide (80 columns of 94). Posts stick up from the beams on 2 rows in 3,
but never on the end rows. A cobblestone wall runs round the edge, with some one-block grass gaps.
`\farm auto carrot solo`: run it on the plot, and it tells you which corner is the start (the one nearest you). Stand
on that corner and run it again: it lines you up with WASD (sneaking), turns to the farming angle, sets your Garden
spawn there (`/setspawn`) and farms. It walks each column, ends each lane on the last carrot (so the grass gaps
don't matter), and jumps each beam on the wall-end row, where there are no posts. After the last column,
`/warp garden` brings you back to the start (no flying; flying back is the FLY_TO_START setting, off by default). A lap takes ~25 min at walking speed (faster with more speed), so "lost" means
no lane finished for 2 min, not no lap. Simulated in bazaar/test_farm_sim.py (CarrotPlotTest).
`\farm probe map` finds the crop layer itself and adds side views (heights of beams, posts and walls).

### Setup (once)
1. **Get an Agronomy Sack and a Personal Farming Compactor** (see the shopping list in section 3). Crops then
   go to the sack and get compacted there. **Without a sack, crops land in the inventory and it fills in about
   20 seconds.** The farm warns about this and stops. Your old Personal Compactor 4000 is a legacy item that
   "no longer compacts materials" (`/reclaim` swaps it for 6 Personal Skill Compactors).
2. **Get a tool with Replenish** for carrot, potato, wheat, wart or cocoa. The Advanced Gardening Hoe (SkyMart,
   5 + 20 Brass, needs Garden 3 and Farming 7) has Replenish I and +15 FF. The wiki calls the Garden currency
   "Brass"; it used to be Copper.
3. **Build a lane farm** on your plot. Either use stacked lanes, where you drop into the next lane at each end
   (`drop`, the default), or flat lanes, where you walk N blocks forward into the next lane (`step N`). The
   Elite SkyBlock guides (eliteskyblock.com/guides) have layouts with their speed, yaw and pitch.
   Or paste a `/desk` preset (e.g. Potato) and use `rows`: lanes run along the crop rows, a lane ends where
   the crops stop, and the step to the next column jumps the wooden beam between strips. Stand in the first
   column at one end, face across the rows, and look down steeply (~70 deg) at the crop you stand in.
   `\farm probe map` writes a top-down block map of the area to `farming/probe_map.txt` for checking a layout.
4. Stand at the start of the first lane, facing the crops at your farming angle, with the tool in hand:
   `\farm setup carrot left` (or `right`, `step 3`, ...).
5. **Set your Garden spawn on that spot**, so `/warp garden` lands there.
6. Walk to where the last lane ends: `\farm end`.
7. Test without trading: `\farm solo`. Watch one lap, then press END.
8. Run for real: `\farm run 40m` (same cap and options as `\bzauto run`; add `hours 3` to stop after 3 h).

Settings are at the top of `farm.py`. The log is `farming/farm.log`; trader lines still go to
`bazaar/trader.log`. Offline tests: `cd bazaar; python -m unittest test_farm_sim`.

### Visitors (`\visitors`, also run by `\farm`)
Visitors queue at the barn (up to 5; a new one every 15 min, less with Better Advertising; 0.1 s off per crop broken,
30 s per pest). Each accepted offer gives Garden XP (base 5 at Garden 5, x2 Rare, x5 Legendary+), Farming XP, Brass
and Bits, with rare drops: Flowering Bouquet 1/50, Green Bandana 1/250 (Rare+), Overgrown Grass 1/1000. Requests are
crops compacted to the highest tier, so at Garden 4-5 most offers cost only a few thousand to tens of thousands
of coins. Garden XP to level up: 240 for Garden 5, then 600, 1,500, 2,000...
`\farm` checks the tab list every 20-35 min, and if anyone is waiting it runs the pass: `/tptoplot barn`, walk to
each NPC under a "CLICK" tag, right click, read **Accept Offer**, then `/gfs`, Bazaar instant buy for any shortfall,
accept, and `/warp garden` back. Untested in game: `/tptoplot barn`, the menu names, the tab-list line, and whether
Hypixel takes items straight from sacks (then the /gfs step does no harm). Every offer screen is logged to
farming/visitors.log. Try `\visitors look` at the barn first.

### Pest hunting (from Garden 5)
When the scoreboard shows `PEST_KILL_AT` (3) pests, one below the 4-pest fortune penalty, the farm:
1. stops and switches to the vacuum in your hotbar (any `*VACUUM*` item);
2. starts flying (double-tap jump) and climbs 4 blocks above the farm start;
3. looks for pests within 96 blocks. A pest is an invisible armour stand wearing a `<NAME>_CREATURE` head, or
   its name tag (the pest symbol or name). If it sees none, it looks again from above the plot's middle;
4. flies to the nearest pest, following it with the camera at 140-260 deg/s (smooth, no snaps). Within 5 blocks
   it holds right click until the pest is gone. It moves on to the next pest and climbs 3 blocks if it gets stuck;
5. switches back to the hoe, `/warp garden`s to the farm start, stops flying, lands and farms on.

**Ported from V5 (2026-12-19):** the tab list's Pests widget (`Alive: N`, `Plots: 3, 7`) sets the count and says
which plots have pests. With none in sight it `/tptoplot`s to the next infested plot (30 s each, `PLOT_TIMEOUT`).
Pests are also found as their Silverfish / Bat entity (what V5 aims at). In vacuum range it stops and holds right
click, and turns only once the pest is 45+ degrees off (`PEST_TURN`). The range comes from the vacuum's item id
(`VACUUM_RANGES`: SkyMart 5, Turbo 7.5, Hyper 10, InfiniVacuum 12.5, Hooverius 15); if a pest survives 3 s in
"range" it closes in. Between segments: a Sprayonator in the hotbar is right-clicked when the tab says
`Spray: None` (`SPRAY`), and with fewer than 14 free slots the pest drops (V5's list, `PEST_JUNK`) are sold to
`/trades` (`JUNK_SELL`). `\visitors` refuses V5's blacklist (Vinyl Collector, Gold Forger, Rhys) and accepts on the
spot when the offer says "Click to give!" and the items are already in your inventory.

It gives up a pest after 25 s and the whole hunt after 150 s. If it killed none, it waits 5 minutes before
trying again. If flight isn't allowed it waits 30 minutes. If hunting hits an unexpected error, it switches
hunting off for that run and keeps farming. The watchdog stays on while it flies (with a looser teleport
limit). **Check first:** stand near some pests and run `\farm pests`. It shows the scoreboard's pest count, your
flight state, and which armour stands it takes for pests; all stands nearby go to `farming/farm.log`. Settings
start at `PEST_KILL`. If the vacuum only works closer than 5 blocks, lower `VACUUM_RANGE`.

**Untested in-game** (check on the first run):
- the `/gfs` syntax. It tries the item id, then the display name, and logs any "sack" chat lines;
- how the Garden spawn and `/warp garden` behave;
- whether the scoreboard shows "Garden" or "Plot";
- pest hunting: whether pests are spotted (`\farm pests`), flight, and the vacuum's real range.

## 2. Which crop now

Value per broken block at x1 fortune, at instant-sell prices on 2026-12-15 (crops sit on the NPC floor, so these
are stable):

| Crop | Unlocked at | Value per block at x1 | Notes |
|---|---|---|---|
| **Carrot** | Garden 2 (you have it) | **~4.4** | best now. Ench Carrot needs Carrot collection IV (you have V) |
| Potato | Garden 3 (you have it) | ~4.35 | Baked Potato compaction needs Potato VII (you have VI) |
| Wheat (+ seeds) | Garden 1 | ~3.8 | the wiki/meta pick for pest farming later (compact 1-plot loop) |
| Pumpkin | Garden 4 | ~2.9 | |
| Mushroom | Garden 9 | ~3.5 | best Farming XP (6 per block) up to Farming 40 |
| Nether Wart | Garden 10 | ~3.75 | |

Garden XP per level: 70 / 70 / 140 / 240 / 600 / 1,500 / 2,000 / 2,500 / 3,000, then 10,000 each to 15.
Garden XP comes from crop milestones (farming does this) and visitors. **Pests** start at Garden 5: from 4 pests,
Farming Fortune drops (-5%, up to -75% at 8), and they can only be killed with a SkyMart vacuum. The farm warns at 4.
Pest killing is automated (see "Pest hunting" above).

## 3. Exact shopping list (Kiwi: Farming 17, Garden 4, Wheat VII, Carrot V)

Rule of thumb: **each +100 Farming Fortune (FF) = about +285k coins/h on carrots** (assuming ~18 blocks/s,
which depends on your layout). **Most armour is locked by Farming level, not coins**: Tater 20, Cropie 30,
Squash 35, Fermento 40, Helianthus 50. So the first big investment is levels, and the macro itself gets those.
Prices are the lowest Auction House BIN or Bazaar price at 19:50 on 2026-12-15.

**Buying it:** `\ahshop` ranks every live Auction House listing of this gear by FF per coin for your level, and
`\ahshop plan <budget>` picks the best set. On 2026-12-15 at Farming 17 / Garden 4, the 10m plan was: Legendary
Mooshroom Cow Lvl 81 with a Green Bandana (7.7m, +97 FF), Sprout Chestplate (0.6m, +15), Squeaky Peony Belt (0.4m, +11)
and Squeaky Peony Bracelet (0.3m, +11): +134 FF for 9m, which pays back in about 24 h of farming. The pet is the
biggest single upgrade and has no level gate, so it moves ahead of the Farming 30 line in step 3.
Not counted in the ranking: gemstones, Green Thumb and set bonuses.

### Step 1: today, about 4m total
| # | Get | Where / how | Cost | Why |
|---|---|---|---|---|
| 1 | **Personal Farming Compactor 4000** | craft: 6 Enchanted Carrot (Carrot IV) | ~1.5k | compacts crops in your sacks. Put it in the accessory bag |
| 2 | **Beginner + Small Agronomy Sack** | craft: 8 Wheat + 1 Leather, then + 8 Enchanted Wheat (Wheat V) | ~5k | crops go here, not the inventory (2,240 per item) |
| 3 | **Advanced Gardening Hoe** | SkyMart: Basic (5 Brass), then upgrade (+20 Brass). Brass comes from Garden visitors | 25 Brass | **Replenish**, so carrots replant; +15 FF |
| 4 | Harvesting V on the hoe | enchanting table (you're Enchanting 36) | small | +62.5 FF |
| 5 | **SkyMart Vacuum in your hotbar** | you already own one | 0 | pest hunting (pests start at Garden 5) |
| 6 | Peony Bracelet / Belt / Necklace / Cloak | AH (rare, unreforged) | 0.2 + 0.3 + 0.5 + 1.1 ≈ **2.1m** | +5 FF each, growing with visitors served (Garden 3, Farming 10) |
| 7 | Sprout armour, 4 pieces | AH | ~0.6m each ≈ **2.4m** | +60 FF set (Farming 15) |
| 8 | Garden plots 2, 3, 4 | Desk; Compost on the Bazaar (2 + 4 + 8 = 14) | ~85k | +3 FF each, room for more farm |
| 9 | Pet: your **Legendary Rabbit** | already owned | 0 | Farming XP is the bottleneck until Farming 30 (the wiki says Rabbit until 40) |

**Wheat first, for one session:** farm wheat (`\farm setup wheat`) until Wheat collection VIII and then X,
and upgrade the sack to Medium (256 Enchanted Wheat) and then **Large** (512, 20,160 per item). That's about
300k of Enchanted Wheat, or farm it yourself. Then build the carrot farm.

### Step 2: when you can (about 1m + Brass)
| Get | Cost | Why |
|---|---|---|
| **Gauss Carrot Shovel Mk I** (SkyMart, Farming 10) | 250 Brass | the carrot tool you'll keep: it levels as you farm (Mk II at 15, Mk III at 30, up to +200 crop fortune) |
| on it: Harvesting V→VI, **Turbo-Carrot V**, **5x Farming for Dummies** | 1.0m + 0.72m + 0.62m | +12.5 / +25 / +25 FF. Put these on the Gauss, not the starter hoe |
| Green Bandana on your pet | 0.15m | +4 FF per Garden level |
| Garden plots 5-8 (intermediate: 16 + 24 + 32 + 48 Compost) | ~0.7m | +12 FF |

### Step 3: as the macro levels you
| At | Get | Cost (AH) |
|---|---|---|
| Farming 18 | Farmer Boots | 0.54m |
| Farming 20 | Tater armour (sell the Sprout) + Bustling reforges | ~0.7m a piece |
| Farming 21 | Rancher's Boots (sell the Farmer Boots): same FF, plus a speed cap you set exactly per farm | 2.05m |
| Garden 7 + Farming 20 | Blossom equipment (sell the Peony) | ~8-14m a piece |
| Farming 30 | **Legendary Mooshroom Cow Lvl 100** (from here coins matter more than XP) + Cropie armour | ~10m + ~3.5-5.8m a piece |
| Farming 30 | Cultivating on the Gauss (levels itself to +20) | 4.2m |
| Farming 35 / 40 | Squash, then Fermento armour; consider switching to wheat + pest farming (the meta at 40) | |

Rough FF and income by stage: ~250 after step 1 (~1m/h), ~320 after step 2 (~1.2m/h), ~700 at Farming 30
(~2.5m/h), ~1,100-1,300 at Farming 40 (~4-4.5m/h before pests). These are estimates: block rate and wisdom are
assumed, not measured. Farming XP needed: 17 → 30 is ~7.9M, about 20-25 macro hours. 30 → 40 is another ~17.5M.

**Spending more:** past this list, big money can't buy fortune until the level gates open. Coins do more in the
trader cap (it compounds) and the Bazaar Flipper upgrade until then.
