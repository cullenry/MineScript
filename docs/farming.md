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

### Setup (once)
1. **Get an Agronomy Sack.** Sizes: Small 2,240 / Medium 6,720 / Large 20,160 per item. Also get a **Personal
   Farming Compactor**, set to the crop's enchanted forms. Your Personal Compactor 4000 is a legacy item that
   "no longer compacts materials"; `/reclaim` swaps it for 6 Personal Skill Compactors. A Farming Compactor 4000
   is also ~100k on the AH. **Without a sack, crops land in the inventory and it fills in about 20 seconds.**
   The farm warns about this and stops.
2. **Get a tool with Replenish** for carrot, potato, wheat, wart or cocoa. The Advanced Gardening Hoe (SkyMart,
   5 + 20 Brass, needs Garden 3 and Farming 7) has Replenish I and +15 FF. The wiki calls the Garden currency
   "Brass"; it used to be Copper.
3. **Build a lane farm** on your plot. Either use stacked lanes, where you drop into the next lane at each end
   (`drop`, the default), or flat lanes, where you walk N blocks forward into the next lane (`step N`). The
   Elite SkyBlock guides (eliteskyblock.com/guides) have layouts with their speed, yaw and pitch.
4. Stand at the start of the first lane, facing the crops at your farming angle, with the tool in hand:
   `\farm setup carrot left` (or `right`, `step 3`, ...).
5. **Set your Garden spawn on that spot**, so `/warp garden` lands there.
6. Walk to where the last lane ends: `\farm end`.
7. Test without trading: `\farm solo`. Watch one lap, then press END.
8. Run for real: `\farm run 40m` (same cap and options as `\bzauto run`; add `hours 3` to stop after 3 h).

Settings are at the top of `farm.py`. The log is `farming/farm.log`; trader lines still go to
`bazaar/trader.log`. Offline tests: `cd bazaar; python -m unittest test_farm_sim`.

**Untested in-game** (check on the first run):
- the `/gfs` syntax. It tries the item id, then the display name, and logs any "sack" chat lines;
- how the Garden spawn and `/warp garden` behave;
- whether the scoreboard shows "Garden" or "Plot".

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
Killing pests is not automated yet.

## 3. Gear: what to buy, in order

Rule of thumb: **each +100 Farming Fortune (FF) = about +285k coins/h on carrots.** That assumes about 18 blocks/s
(~65k blocks/h), which depends on your layout. **Most armour is locked by Farming level, not coins**: Tater 20,
Cropie 30, Squash 35, Fermento 40, Helianthus 50. So the first big investment is levels, and the macro itself
gets those.

### Now (Farming 17, Garden 4), about 15m total
| Item | Cost (AH / Bazaar, 19:50) | FF | Payback |
|---|---|---|---|
| Agronomy Sack + Farming Compactor | craft / ~100k | needed | needed |
| Advanced Gardening Hoe | 25 Brass | +15, Replenish | needed |
| Harvesting V on the hoe | enchanting table (cheap) | +62.5 | at once |
| Turbo-Carrot V | 0.72m | +25 (carrot) | ~10 h |
| Farming for Dummies x5 | 5 x 0.12m | +25 | ~8 h |
| **Mooshroom Cow, Legendary Lvl 100** | **~10m** | +100 (+0.7 per 20 Strength) + mushroom drops | **~35 h** |
| Sprout armour (Farming 15) | ~0.6m a piece | +60 set | ~14 h |
| Peony equipment (Garden 3, Farming 10) | ~0.2-1.1m a piece | +5 each, grows with visitors | ~35 h |
| Garden plots | Compost 5.8k each on the Bazaar | +3 per plot | |

Pet choice: the wiki says Mooshroom Cow makes ~700k/h more than Elephant at endgame, from extra mushrooms. It is
also cheaper (Elephant: Legendary Lvl 100 18m for +150, Mythic 50m for +200). Expected FF with all of the above:
~330, so carrots ≈ **1.2m/h**, plus ~11% from selling by offer, plus the trader.

### Next steps, as the macro levels you
- **Farming 18:** Farmer Boots, 0.54m. +1 FF per Farming level on the Garden.
- **Farming 20:** Tater armour, ~0.7m a piece, Bustling reforge. After that, Gauss Carrot Shovel Mk I
  (250 Brass, Farming 10+). It levels as you farm: Mk II at tool level 15, Mk III at 30, and crop fortune rises
  from +4 to +200. Then Cultivating (4.2m; it levels itself up to +20).
- **Farming 21:** Rancher's Boots, 2.05m. Same FF as Farmer Boots, plus a speed cap you set exactly per farm.
- **Garden 7 + Farming 20:** Blossom equipment, ~8-14m a piece, +7 each and up to +29.5 with visitors.
- **Farming 30:** Cropie armour, ~3.5-5.8m a piece. **Farming 35:** Squash. **Farming 40:** Fermento. At that
  point the meta moves to pest farming on wheat (+25-50%, per the pasted guide; not checked).

Rough FF and income by stage: ~330 now (~1.2m/h), ~700 at Farming 30 (~2.5m/h), ~1,100-1,300 at Farming 40
(~4-4.5m/h before pests). These are estimates: block rate and wisdom are assumed, not measured.
Farming XP needed: 17 → 30 is ~7.9M, about 20-25 macro hours. 30 → 40 is another ~17.5M.

**Spending more:** past this list, big money can't buy fortune until the level gates open. Coins do more in the
trader cap (it compounds) and the Bazaar Flipper upgrade, until Farming 30/40 makes Cropie and Fermento buyable.
