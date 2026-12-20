# Mining: `\mine` and the HOTM → gemstone plan

Started 2026-12-19. Research behind it: PROGRESS.md 2026-12-19 (GitHub topic `skyblock-macro`, VeinForge, JellyLab) and
the community wiki's "Mining Guide" plus a 2021 forum progression guide that the user shared.

## Plan

| Phase | What | State |
|---|---|---|
| 1 | **Block miner**: stand in a spot and mine target blocks in reach (`\mine here`). Every later phase reuses it | works (27 mithril/min on the first run) |
| 2 | Commissions: `\mine comm` = V5's CommissionMacro, ported: pick (V5 costs), walk to a vein, mine, claim (Royal Pigeon or nearest Emissary / King), lobby swap | built 2026-12-19, untested in-game |
| 3 | Travel: `scripts/pathing.py`, an A* over the real blocks (V5's pathfinder is native code, so this is ours) + a walker that turns once per leg. `\mine path X Y Z` tests it | built 2026-12-19, untested in-game |
| 4 | Hand over to `\bzauto` between commissions, as `\farm` does | todo |
| 5 | Gemstones (Crystal Hollows, HOTM 3+): the same miner on routes. Import routes in the Soopy/Coleweight JSON format, `[{"x":..,"y":..,"z":..,"options":{"name":1}}, ...]`, so community routes work | todo |

Why commissions first: the wiki says most mining methods need **HOTM VII** and recommends commissions until then. The forum guide
says HOTM 3→5 takes 85k HOTM XP, about 15 days on daily commissions alone, and doing ~10 extra commissions a day roughly doubles the pace.
HOTM 3 opens the Crystal Hollows (gemstones). Kiwi was at HOTM 1 on 2026-12-17.

## `\mine here`: how it works

1. Scan a 13x11x13 box around you (`get_block_region`, one call).
2. Keep target blocks you could hit: within 4.4 blocks of your eyes, with an open face pointing toward you, and a straight line
   from your eye to a point on that face that passes through nothing else (a voxel walk). The block you stand on is never mined.
3. Score = value / (break time + turn time + reaction). This is blocks per second weighted by worth, so it sweeps a vein near the
   crosshair rather than flicking across the room. It usually takes the best block and sometimes a near-equal second.
4. Turn with `bzauto.curve_turn` (curved, minimum-jerk, now snapped to whole mouse counts, at pace 0.55-0.85 for short flicks).
   It then checks that the crosshair (`player_get_targeted_block`) is really on the block; otherwise it tries another point,
   then skips the block for 10 s.
5. Hold left click until the block changes (Dwarven mithril turns to bedrock, gems turn to air). Wait a human-shaped reaction
   (0.07-0.24 s, log-normal), then go to the next block. Left click stays held between blocks, as a person sweeping does.
6. Mining Speed Boost: right click when ready, driven by the chat lines ("You used your ... Pickaxe Ability!",
   "... is now available!", "... cooldown for Ns"). With 3 presses and no answer, it stops using the ability.
7. Nothing in reach: let go of the button and wait for respawns. Stop after 45 s with none.
8. A target that times out 3 times with no success (e.g. titanium with too little breaking power) is dropped for the run.

**Learning your Mining Speed.** It starts from (in order) `speed N`, `mining/mine.json`, the tab list's "Mining Speed", or 450.
Each break slower than 5.5 ticks gives an estimate (strength x 30 / ticks). It uses the median of the last 15 and saves it at
the end of the run. Breaks during a boost aren't used.

**Safety**, the same rules as `\farm` (docs/human-like-input.md):
- END stops it.
- A key or mouse press pauses it, and it carries on 5 s after you stop.
- These stop it with the alarm: a camera turn it didn't make, being moved more than 2.5 blocks at once or ending up more than
  5 blocks from the start, a menu opening, the hotbar slot changing, DMs or staff in chat.
- New: a camera move *during* one of its own turns is caught too (`curve_turn(watch=True)`). Before this, a turn that was in
  progress simply overwrote the move.
- Short breaks every 40-80 min (2-6 min).

## Ported from V5 (2026-12-19)

The friend's "ChatTriggers" folder is V5 (github.com/V5-Client/V5, GPL-3.0). Its mining logic was ported into `mine.py`:
- **Data:** Jasper is *pink* stained glass (it was magenta here); Glacite Tunnels blocks (glacite = packed ice 6000, umber,
  tungsten) and presets `glacite umber tungsten tunnel ores`; V5's commission table (names, costs, vein waypoints, all 14 for
  the generic "Mithril Miner"/"Titanium Miner"), Emissary positions.
- **Break timing:** ping is read from the tab list and taken out of each learned break, the boost multiplier is learned
  (V5: 3.0, or 3.5 with COTM 2+), and Cold slows the estimate (0.5% per point over your resistance).
- **Tick glide** (V5's TICKGLIDE): once the speed is known (5+ breaks, or `speed N`), it moves to the next block when the
  current one should be broken, instead of waiting a round trip for the server. Glided blocks are confirmed afterwards
  (block-update events); a block still standing 1.2 s later is a miss, slows the estimate 5%, and 3 misses in 10 turn
  glide off. Instant break detection comes from the `block_update` event (the same packet V5 reads).
- **Ability:** the tab list's "Pickaxe Ability" widget says ready / cooldown (chat is the fallback); left click is let
  go a tick before the right click, as V5 does.
- **Failsafes (V5's failsafes only alert; ours stop with the alarm):** a player standing inside you; a push of more than
  1.2 blocks with no damage event and no player close enough to shove you (velocity check); a teleport to 0,0,0
  (null-position packet). Teleports after our own `/warp` or a "Warping..." line are allowed for 10 s. Players within
  3 blocks only get a warning (public lobbies). Chat events stop it: inventory full, drill out of fuel, tool broke
  (Pickonimbus), death, Limbo.
- **Commission macro:** not in the Dwarven Mines → `/warpforge`; claims at the Royal Pigeon (hotbar) or walks to the
  nearest Emissary (King if no Emissary is there) and clicks the COMPLETED commissions (slots 9-16); a vein with a
  player within 10 blocks is skipped (V5 avoidance); all veins taken / 3 failed walks → `/hub` then `/warpforge`
  (a new lobby). Slayer commissions are left to you.

**Walking (ours, 2026-12-19):** the movement check allows for SkyBlock Speed while walking (up to 25 blocks/s
between two checks), the walker measures your speed and starts corners earlier when fast, and with an **Aspect of the
Void / End** in the hotbar it right-clicks along long, nearly level straights (looking 1.5-6 deg up so it doesn't hit the
floor), 0.12-0.3 s between clicks. Two clicks without a teleport (or a "not enough mana" line) = run for 12-20 s, then
try again. `AOTV = False` turns it off. After walking, mining switches back to the pickaxe.

**Safer routes (2026-12-19):** hostile mobs (any armour-stand name tag showing ❤ health, plus vanilla hostile types)
make routes keep up to 4.5 blocks away, and a mob stepping onto the next 10 blocks of route makes it stop and plan around
it (up to 8 times per trip). Straightened legs may not pass closer to a mob than the route they replace. Steering aims at a
point 2.5 + speed x 0.25 blocks ahead on the route line (fixes drift), corners are cut early only when the cut is clear
for the whole body, and routes keep off walls (`WALL_COST` 0.45). Chunks the game hasn't loaded count as unknown: a far
goal gets a route to the loaded edge (well under a second, it used to search 10 s), then it plans again from there.

**Steering by clear lines (2026-12-20):** when walking it aims at the farthest route point a straight line reaches over
the route's floor with room for your body (no turning into a stairwell wall before the top). Stuck spots are saved
to `mining/stuck/` for offline replay (`test_pathing.load_dump`).

**Slabs, stairs, corners, AOTV (2026-12-20, later):** steps are measured against the floor just before them (a slab
staircase is half steps, no jumps); stairs have a facing (front +0.5, back +1); on-ground = on a block/slab height
with a floor under any part of your feet; routes keep off walls and drop edges; the Aspect of the Void is used on any
open straight line to a route point a teleport away, across legs. See PROGRESS.md for details.

**Walker rebuilt (2026-12-20)** after "gets stuck, can't make consecutive jumps":
- **Real physics in the tests.** `bazaar/mcphys.py` is vanilla player movement tick by tick (20 ticks/s, gravity 0.08,
  drag 0.98, jump 0.42, sprint-jump +0.2, step-up 0.6, ground friction, the 0.6 x 1.8 hitbox, SkyBlock Speed as the
  movement_speed attribute). It reproduces vanilla exactly (walk 4.32, sprint 5.61, sprint-jump 7.11 blocks/s, jump
  1.252). The old test body was a constant-speed toy, which is why tests passed while the game failed.
- **One executor** (`Walker.walk`): pure-pursuit steering on the route; jumps when the ground ahead *on the route*
  rises more than a slab, and holds jump through a run of steps (the hops chain like a player's); no sprint near steps
  (sprint-jumping overshoots 1-block steps); at SkyBlock Speed it holds sneak on the run-up to steps (the whole way on
  narrow steps, only on the ground on wide ones: sneaking in the air kills air control). Corners: no cutting unless the
  cut is clear for the whole body; at speed it coasts into sharp corners; on narrow staircases it lands on the corner
  step, stops, turns, and goes on. It waits until you've landed before planning (mid-air starts gave "no way through").
- **Results (offline, real physics):** rough ground (1-4 block rises/dips, boulders), 40 maps x speeds 1-4: 0 failures,
  ~half need one hop to recover. Straight staircases, L corridors, 1-wide zigzags: clean at every speed. Worst case,
  1-wide floating spiral stairs: 25/25 at vanilla speed, 23/25 at 4x (the rest recover with one repath).
- **Baritone plans, we walk** (`pathing.baritone_route`, `BARITONE = True` in mine.py): if Baritone's *unoptimized*
  fabric jar is installed, its A* (`AStarPathFinder`) plans the route on a Java thread of its own, with walk-only
  settings (no break/place/parkour/dig-down/bucket, mob avoidance on) set just for the search and put back after. Its
  positions and movement types become our nodes; our walker does all the moving and camera turns. Not installed, or
  it fails: our own A*. Baritone 1.20.0 is for MC 26.3 only (a 26.3 test profile; see PROGRESS 2026-12-20).
- The "player standing inside you" alarm needs 3 s inside you, and never fires within the warp grace or while walking
  (warp spawns stack players: the Forge spawn false alarm).

Not ported: V5's Precision Miner particle aim and its vacuum particle trail (Minescript has no particle events), its
native pathfinder, ESP/rendering, and its websocket/backend parts.

## Facts from the wiki "Mining Guide"

- **Ticks to break = round(strength x 30 / mining speed).** Under half a tick is instant (1 tick); otherwise it takes at least
  4 ticks. Speed needed for a tick count: strength x 30 / (tick + 0.5). One tick faster is worth about 150 fortune.
- Strengths: gray mithril 500, green 800, blue 1500, titanium 2000, Ruby 2300, Amber/Sapphire/Jade/Amethyst/Opal 3000,
  Topaz 3800, Jasper 4800, Onyx/Aquamarine/Citrine/Peridot 5200 (VeinForge's table, which matches the wiki's speed examples:
  Jade 8348 speed = 11 ticks, Ruby 9201 = 7/8, blue wool 6923 = 6).
- Instamine: gray mithril 30,000; prismarine 48,000 (Magma Fields with a Bal pet); Divan gold 36,000.
- **"Block efficiency"**, the downtime between blocks, is what separates miners. Hence the scorer's turn-time term.
- Tools by HOTM: 0-1 Fractured Mithril Pickaxe or Pickonimbus 2000 (AH); 2 Bandaged/Mithril Pickaxe; 3 Titanium Pickaxe,
  Ruby Drill TX-15 for gems; 4 Gemstone Drill LT-522; 5 Topaz Drill or keep the LT-522; 6-7 Gemstone Gauntlet / Titanium
  DR-X655 / Divan's Drill. The Pickonimbus can't break Topaz or Jasper.
- The forum guide's (Ironman) order: a pet (Armadillo then), grind commissions for HOTM, Yog armour, Gemstone Drill, Pristine,
  Gemstone Gauntlet. Royal Mines is good for gold.

**Unverified:** which stained-glass colour is which gem. The code uses Amber = orange and Topaz = yellow; VeinForge has them the
other way round. `\mine probe` lists the block colours around you, so check one vein before trusting a gem name.

## Testing it in-game (first time)

1. `\mine comms` in the Dwarven Mines. Is your commission list right? If not, send the tab-list dump from `mining/mine.log`.
2. `\mine probe` facing a mithril wall. Does it see the blocks? Are the break times plausible?
3. `\mine here minutes 2` with the pickaxe in hand. Watch the turns. Then send the chat output and the end of `mining/mine.log`
   (each break is logged with the actual vs the estimated time).
