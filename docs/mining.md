# Mining: `\mine` and the HOTM → gemstone plan

Started 2026-12-19. Research behind it: PROGRESS.md 2026-12-19 (GitHub topic `skyblock-macro`, VeinForge, JellyLab) and
the community wiki's "Mining Guide" plus a 2021 forum progression guide that the user shared.

## Plan

| Phase | What | State |
|---|---|---|
| 1 | **Block miner**: stand in a spot and mine target blocks in reach (`\mine here`). Every later phase reuses it | built, untested in-game |
| 2 | Commissions: read them from the tab list (`\mine comms` already parses them), mine for the picked one, claim at an Emissary | parsing done |
| 3 | Travel between Dwarven Mines areas: `/warp forge` + walking a waypoint graph (VeinForge ships one: 144 nodes, 330 edges) | todo |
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
