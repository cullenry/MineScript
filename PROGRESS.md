# PROGRESS / session log

Newest entry at the top. Every AI session: read this first, and append an entry before finishing.
Each entry records the date, what changed, decisions made, and what's next.

## Open tasks / known issues
- [x] Profile on MC 26.4 + Minescript 5.1 + Fabric API 26.4. The game launched and `system/version.txt` = 5.1 (2026-12-14).
- [ ] After the first 26.4 launch: re-diff `system/lib/minescript.py` against `docs/minescript-api-v5.1.md`, and test each script (MC 26.x may change entity names and behaviour).
- [ ] Existing scripts use `except KeyboardInterrupt` for cleanup, which never runs in Minescript. Migrate them to the
      stop-key + `finally` pattern in `templates/python_script.py`.
- [ ] The SkyBlock Enhanced profile's `emanAimbot.py` differs from the main profile's copy. It is saved as `archive/emanAimbot_sbe.py`.
      Reconcile the two.
- [ ] Test the rebuilt walker in-game (2026-12-20): `\mine path X Y Z` over rough ground and up stairs; then the Baritone
      planner on a 26.3 test profile (steps in the 2026-12-20 entry).
- [ ] Test the V5 ports in-game (2026-12-19 night entry): `\mine path X Y Z` first (the walker), then `\mine comm`, tick
      glide on `\mine here`, and `\farm`'s plot-by-plot pest hunt / Sprayonator / pest-junk selling. Check mining/mine.log
      and farming/farm.log afterwards.

## Script inventory (scripts/)
| Script | Purpose (inferred) |
|---|---|
| eman.py, eman1.py, emanAimbot.py, emanAimbot2.py (+ archive/emanAimbot_sbe.py) | Enderman slayer helpers / aim tracking |
| zombieSlayer.py | finds the nearest zombie, walks to it, aims and attacks |
| fanatic_hunter.py | mob hunter (SkyBlock) |
| farm.py | Garden lane-farm macro that hands over to bzauto for a Bazaar cycle every 4-8 min (docs/farming.md). Old version: archive/farm_old.py |
| ahshop.py | ranks Auction House farming gear by Farming Fortune per coin (bazaar/bz/ah.py) and buys named listings via /viewauction |
| visitors.py | Garden visitors: tp to barn, open each offer, decide on cost vs rewards, /gfs + Bazaar instant buy, accept; called by \farm |
| ahflip.py | Auction House flipper: scan (bz/ahflip.py) / buy (via ahshop) / sell (Create BIN Auction) / claim / run loop |
| fish.py | auto-reels when the "!!!" bite indicator entity appears |
| mine.py | block miner (`here`) + commission macro (`comm`, V5's, ported) + `path X Y Z`; learns Mining Speed, ping-aware tick glide; `comms` / `probe` diagnostics (docs/mining.md) |
| pathing.py | library: routes from Baritone (if installed) or our A* over the real blocks + a human-looking Walker (pure pursuit, terrain-based jumps, sneak at speed, corner handling). Used by \mine comm / path |
| check_names.py | diagnostic: prints the type and name of nearby endermen |
| test.py | scratch |

---

## 2026-12-20 (later still): no turning into the wall halfway up a staircase; stuck spots are saved
In-game: "halfway up the stairs it tries to turn left" (the route turns left at the top). The walker steered at a point
up to ~4 blocks ahead on the route (more at SkyBlock Speed); halfway up, that point was round the corner, and corners
were only checked at bends over 35 degrees, while Baritone's routes up stairs are 1-block zigzags of smaller bends.
- **Steering by clear lines** (`Walker.chord_ok` / `pick_aim`): when walking (no 1-block jump ahead), it aims at the
  farthest route point within the look-ahead that a straight line reaches over floor that follows the route (within
  a step of a straight ramp, floor checked under the whole 0.6-wide body) with shoulder room each side. Round a corner
  that's a wall, so it keeps going up first. Jump climbs (real 1-block steps) keep the old corner rules.
- Route points on top of each other are merged (a zero-length leg hid the corner next to it).
- **Stuck spots are saved** to `mining/stuck/stuck-*.json` (blocks around you as kinds, the route, your last few
  seconds of positions/yaw/keys; newest 12 kept). `bazaar/test_pathing.load_dump(path)` loads one for the physics
  sim, so an in-game stuck spot can be rebuilt offline exactly.
- Tests: new `StairwellTest` (enclosed flight, then a left/right turn at the top; stairs and slabs, 1-3 wide, speeds 1/2/4:
  no stuck, no repath, 0 jumps), `DumpTest`; the new courses turn the camera gradually like curve_turn. 41 pathing tests,
  13/13 suites pass; sweeps same or slightly better. Deployed to both profiles.

## 2026-12-20 (later): slabs and stairs walked up, not hopped; routes off walls and edges; AOTV on any open line
In-game on 26.3 with Baritone: the routes were good ("baritone success_to_goal"), but the walker spammed jumps on
slabs and ran into corners. Causes and fixes (all in `scripts/pathing.py`):
- **Jumped on slabs:** steps were measured against your current height, so slab + block (two half steps) looked
  like a 1-block step. Now each step is measured against the floor just before it.
- **Stairs were one half-height block:** stairs now have a facing (`STAIR_N/S/E/W`): front half +0.5, back half +1,
  so a staircase is half steps all the way (`stair_rise`, `surface`). A* and the Baritone parser use the same
  rules; Baritone's "Ascend" is no longer a jump by itself (only a real rise over 0.6 or a parkour gap is).
- **"In the air" right after a step-up:** the on-ground check looked only under your centre and needed a small
  height change since the last read. Now: on a block/slab height with a floor anywhere under your 0.6 x 0.6
  feet (`support_h`). The "block right in front" check also scans the half steps on the way.
- **Corners and edges:** a drop beside a block now costs like a wall in A*, and straightened lines keep 0.45
  (was 0.32) each side, so routes run down the middle instead of brushing corners/edges.
- **Aspect of the Void:** used only when the current leg was 9+ blocks, and Baritone's open-ground routes are
  many short legs. Now `tp_target` finds the farthest route point a teleport away that a straight line reaches
  through open air (route within 0.9 of the line, about level), across any number of legs.
- Tests: `bazaar/mcphys.py` models stairs (slab + full back half); new `HalfStepTest` (slab and stair
  staircases, straight / L-corner / 1-wide, speeds 1, 2 and 4: must arrive with **0 jumps**) and a teleport-line test.
  Sweeps: rough ground 0 fails at every speed (clean runs 33/29/22/23 of 40, was 29/19/23/18); stairs/corridors
  as before. 13/13 test suites pass. Deployed to both profiles (`minescript` and `Minescript (1)` = 26.3 + Baritone).
- The 26.3 profile `Minescript (1)` was set up: its config.txt pointed at the Windows Store python stub (kept as
  config.txt.orig); now the same Python 3.13 as the main profile. Deploy there with `-Profile "Minescript (1)"`.

## 2026-12-20: walker rebuilt against real Minecraft physics; Baritone as the route planner
User: the pathing "gets stuck and can't make consecutive jumps"; human-looking movement is a must; Baritone's output
with our movement on top is fine, and a 26.3 profile for testing is OK.
- **Root cause:** the test body was a constant-speed toy (no gravity, momentum, step-up or hitbox), so tests passed
  while the game failed. New `bazaar/mcphys.py` simulates vanilla player movement tick by tick (matches vanilla:
  4.32/5.61/7.11 blocks/s, jump 1.252) and every walker test now runs on it. It reproduced the in-game failures at once.
- **pathing.py:** `Walker.walk` rewritten as one executor (the separate leg-by-leg jump rules are gone): pure pursuit
  on the route, terrain-based jumping held through step runs, no sprint near steps, sneak at SkyBlock Speed near steps,
  coast into sharp corners at speed, stop-turn-go on narrow staircase corners, land before planning, progress measured
  along the route (circling isn't progress). Details and offline results: docs/mining.md "Walker rebuilt".
- **Baritone bridge:** `baritone_route()` runs Baritone's `AStarPathFinder` from a Pyjinn script on its own Java thread
  (walk-only settings applied only while the search is set up, then restored) and parses positions + movement types into
  our nodes. `Walker(planner=...)`; mine.py uses it when `BARITONE = True` and Baritone is loaded, else our A*. Needs
  Baritone's **unoptimized** fabric jar (the normal jars obfuscate the internal classes we call). Untested in-game.
- **mine.py:** "standing inside you" needs 3 s, never within the warp grace or while walking (Forge warp spawn alarm).
- Tests: test_pathing 31 (new: staircases incl. spiral at 1/2/4x, rough ground 8 maps at 1x and 4x, Baritone parsing
  and fallback), test_mine +2. All 13 modules pass.
- **To test Baritone (26.3 profile):** Modrinth App → new profile, Minecraft 26.3, Fabric; add Fabric API (26.3) and
  Minescript 5.1 for 26.3; add `baritone-unoptimized-fabric-1.20.0.jar` from github.com/cabaletta/baritone/releases
  (v1.20.0) to its mods folder; copy `minescript/config.txt` (the python path) from the main profile; then
  `powershell -File tools/deploy.ps1 -Profile "<profile name>"`. On 26.4 everything works without Baritone (our A*).
- Next: in-game test of `\mine path` on rough ground and stairs (26.4, our A*), then on the 26.3 profile with Baritone
  (mine.log says "routes: Baritone plans, we walk" and "baritone success_to_goal" per route).

## 2026-12-19 (late night, even later): safer walking: mobs, walls, no 10 s thinking pauses
User: "runs into enemies (could die), runs into walls and blocks". From the log: every long route spent the full
10 s search budget (the goal area wasn't loaded), corners were cut 3-4 blocks early at SkyBlock speed (into walls),
and a 10 deg heading slop drifted it into tunnel sides.
- `pathing`: UNKNOWN block kind for unloaded chunks (`void_air`, plus `BlockWorld(loaded=...)`, fed by a Pyjinn
  `hasChunk` check in 8x8 batches); the search returns a route to the loaded edge soon after reaching it.
  `MAX_SECS` 10 -> 4.
- Mobs: `mine.hostile_mobs()` = armour-stand tags with ❤ health + vanilla hostile types. `BlockWorld.set_avoid` adds
  up to 6 cost per block within 4.5 blocks; smoothing may not cut closer to a mob than the raw route (the first
  version straightened the detour right back through the mob, caught by the test). While walking, a mob within 3
  blocks of the next 10 blocks of route = stop and replan (max 8 per trip).
- Walls: pure-pursuit steering (aim 2.5 + v x 0.25 ahead on the line), heading slop 3.5-6.5 deg, early corner turns
  only if `_clear_line` (body-width) says the cut is clear, `WALL_COST` 0.18 -> 0.45, walls at feet height count too.
- Tests: test_pathing +5 (mob detour, mob stepping onto the route, unloaded goal, unloaded chunk blanking, 1-wide
  zigzag at 3x speed with no stuck/repath), test_mine +1. All 13 modules pass.

## 2026-12-19 (late night, later still): fast walking isn't a teleport; Aspect of the Void while walking
- User: sprinting was treated as teleporting. Log: "moved 8.8 blocks at once" while walking. With SkyBlock Speed you run
  ~20 blocks/s, and a camera turn (no watchdog checks during it) takes ~0.4 s. While walking, the allowed jump now grows
  with the time since the last check (`WALK_MAX_SPEED` 25 b/s). Keys are released while it plans the next partial route.
- The walker measures your speed: corners start `speed * 0.21` blocks earlier, the off-route and arrival tolerances grow
  with speed. (An "let go of W early" idea undershot in the sim and was dropped.)
- A key press during `\mine path` crashed it (UserActive escaped travel). Now it pauses and walks on from where you are.
- New (user request): **Aspect of the Void** while walking: on a straight, nearly level stretch longer than one teleport,
  it holds the AOTV/AOTE, looks slightly up along the route and right-clicks every 0.12-0.3 s. A click that doesn't move
  you twice, or a "not enough mana" line, means low mana: it runs for 12-20 s, then tries again. Teleport range is
  learned (8, up to 12 tuned). Our own clicks open a 1 s teleport grace for the watchdog.
- Tests: test_pathing +3 (18 b/s corner, AOTV with mana running out, no teleport on short legs), test_mine +2.

## 2026-12-19 (late night, later): first in-game tries of \mine comm / \mine path: three fixes
From mining/mine.log:
- `\mine path` crashed (IndexError in Walker.walk) when the start already counted as arrived (route with no legs).
  Now "Arrived"; the target is logged.
- `\mine comm` found no route from (13,128,42) to the Royal Mines (~130 blocks): 120k-node search used up in ~8 s, three
  times, then a pointless lobby swap. `pathing.search` now returns the path to the closest node when the goal can't be
  reached (Baritone's "best so far"); the walker walks it and plans again from there (chunks load as you go), up to 15
  segments. Failures log the closest point and how far it was from the goal.
- The `/hub` lobby swap raised the alarm: "a menu opened: LevelLoadingScreen". Loading / connecting screens are now
  allowed (and extend the teleport grace); any non-container screen is allowed inside the teleport grace.
- Tests: test_pathing +3 (already there, partial search, 100-block walk with 40-block "render distance"), test_mine +1.

## 2026-12-19 (late night): V5's logic ported into \mine, \farm and \visitors (+ a pathfinder)
The user asked to bring our scripts up to V5's level ("reference that code 1 to 1, keep where we're better"). V5 is
GPL-3.0; the ported code is credited in the docstrings and stays in this private repo.
- **New `scripts/pathing.py`.** V5's pathfinder is native C++ in its loader, so this is ours: block classes (air / solid / slab /
  fence / water / lava ...), weighted A* (8 directions, no corner cutting, step 0.6, jump 1.25 with headroom, drops to 3),
  string-pulled into straight legs, and a Walker that turns once per leg with a per-trip pitch/slop, hops steps, repaths when
  stuck or off the line. 180-block rough route: 0.01 s.
- **`\mine`** (docs/mining.md "Ported from V5"): Jasper = pink glass (was magenta); Glacite blocks + presets; V5's commission
  table and costs; ping taken out of learned breaks; boost multiplier learned; Cold factor; **tick glide** with confirmation
  (misses slow the estimate, 3 misses turn it off); `block_update` events for instant break detection; ability from the tab
  widget, left click released before the right click; failsafes: player inside you, push with no hit (velocity check), 0,0,0
  teleport, players within 3 blocks warned; chat stops: inventory full / fuel / tool broke / death / Limbo.
- **`\mine comm [hours H]`**: V5's CommissionMacro as a loop: /warpforge when not in the Mines, pick by V5 cost, skip veins
  with a player within 10 blocks, walk there, mine until "Commission Complete" (or the tab says DONE), claim via Royal Pigeon
  or the nearest Emissary (King fallback), dry veins rotate to the back, `/hub` + `/warpforge` when all veins are taken or
  3 walks fail. Slayer commissions are left to you. **`\mine path X Y Z`** walks to a block (to test the walker).
- **`\farm`**: tab Pests widget (count, infested plots) and the scoreboard's current plot; `/tptoplot` to each infested plot
  (30 s each); Silverfish/Bat entities as pests; V5's kill rule (in range: stop, hold right click, turn only at 45+ deg off),
  range per vacuum id; Sprayonator on "Spray: None"; pest junk sold to /trades under 14 free slots.
- **`\visitors`**: V5's blacklist (Vinyl Collector, Gold Forger, Rhys) is refused; "Click to give!" + items carried = accept
  in the same menu (our test lore always has that line, so it also checks the inventory itself).
- Kept ours where better: failsafes stop with the alarm (V5 only alerts); curved, mouse-step-snapped turns; the trader handoff
  instead of V5's "Sell Inventory Now"; our VeinForge-style vein scoring at each spot.
- Not ported: particle-based features (Precision Miner aim, vacuum particle trail: Minescript has no particle events), ESP.
- Bugs caught by the new tests: knockback from a hit re-anchors the drift check (it alarmed once the grace ran out); after a
  pest hunt on another plot the farm alarmed "101 blocks from the farm" before warping back; walking to the next vein tripped
  the "left the mining spot" check.
- Tests: new bazaar/test_pathing.py (12), test_mine +29, test_farm_sim +8, test_visitors +2; all 13 test modules pass.
  Deployed. **Nothing here has run in-game yet** (see open tasks).

## 2026-12-19 (night): inspected a friend's "ChatTriggers" folder (Downloads\ChatTriggers): it's V5, not usable as-is
- It is the public **V5** SkyBlock macro client (GPL-3.0, Zurviq/rdbt/EpsilonPhoenix; github.com/V5-Client/V5), a
  ChatTriggers JS module. The friend's copy is **byte-identical to upstream commit 53f8fbb (2026-09-05)**: only dev files
  are missing. Nothing was added. The bundled Java-WebSocket-1.6.0.jar matches Maven Central (sha1 52d7f6dc...).
- No malware. The notable behaviour (checked by hand, and it agrees with the V5-module-security-audit.md that came in the folder):
  RatProtection posts the MC access token to Mojang only (off by default); a ban auto-uploads the mods-folder listing plus
  V5 config to backend.rdbt.top; MusicOverlay downloads an unverified exe (opt-in); an always-on WebSocket can close the game.
- **It can't run here:** it needs the V5Loader Fabric mod (not in the folder), which supports only MC 26.1.2/26.2/26.3
  (we're on 26.4), plus a Discord login to rdbt's backend. The loader downloads its own V5 JS anyway.
- **Useful as reference code** (Mojang names, same as Minescript on 26.x): MiningBot/CommissionMacro/GemstoneMacro/
  MiningUtils for \mine phases 2-3, the failsafes/impl/* detectors, farming/rewarp/* (Visitor/Pest), and utils/player/RotationGCD.
  Port the logic only: Swift pathfinding (JNI) and the NVG rendering are inside the loader.

## 2026-12-19 (evening, later): first real \mine run works
- `\mine here minutes 2` at 11:08 with the Fractured Mithril Pickaxe: 55 gray mithril in 2 min (27/min), ~1.4 s a
  break plus ~0.6 s turn/react. It learned Mining Speed 450 -> ~514 (actual vs estimated break times within ~0.3 s).
  The learned value flips 471/517 because breaks round to whole ticks (harmless).
- Pickaxe ability: 3 right-clicks, no chat reply, so it switched off as designed. At HOTM 1 there is no ability yet.
- It mined at (44,144,1), which is Cliffside Veins, not the Royal Mines (VeinForge's spot is ~141,152,27), so "Royal
  Mines Mithril" probably didn't move. This is phase 3's job (travel); until then the user walks there.
- ABCurves asked again: still no (see human-like-input.md). \mine turns once per block and the server sees a sample
  per tick.

## 2026-12-19 (evening): \mine never mined: air read as walls (fixed); one \mine at a time
- In-game 11:01-11:03 (Dwarven Mines): `\mine comms` now works (sorted tab: "Royal Mines Mithril: 2%" picked). But every
  `\mine probe` said "74-112 in reach, 0 visible", and `\mine here` only waited for respawns.
- Cause, from Minescript 5.1's bytecode (javap on BlockRegionReader.readBlocks): get_block_region **skips air**
  (BlockState.isAir) and leaves those entries None. Grid read None as "outside the box" = a wall, so every block was
  buried. Fix: inside the box, None = air. The sim's fake region returned "minecraft:air", which is why the tests passed;
  it now returns None like the real one (the old code fails 9 sim tests against it). **Any future get_block_region user:
  None means air.**
- The user started a second `\mine here` while the first was running; both ran. Added mining/mine.lock (pid, like
  bzauto's trader.lock). Tests 31 OK. Deployed.

## 2026-12-19 (evening): mining gear check (profile + items API + live AH)
- The user unlocked the Forge warp; the command is **/warpforge** (use that in phase 3).
- Kiwi owns NO usable mining tool (only the Dungeonbreaker, which works in Dungeons only). Purse 247m. Hard Stone collection 0, so
  Armor of Yog and Flamebreaker (Hard Stone 5) are locked. Goblin armour owned (10 speed / 4 fortune per piece).
- Items API requirements (the wiki's "Pickonimbus at HOTM 0-1" is out of date: it needs HOTM 4 now): at HOTM 1 the best is the
  Fractured Mithril Pickaxe (225 speed, BP 5, no requirement, no fuel). At HOTM 2: Mithril Drill SX-R226 (450, +15
  fortune, needs fuel) and the Mithril equipment set. Lapis Armor (Mining 5) = 20 speed / 10 fortune per piece.
- Recommended now: Fractured Mithril Pickaxe (~220k) + Lapis set (~1.1m). Later: SX-R226 (~10m), Mithril equipment
  (~1.9m). There were no Royal Pigeons on the AH.

## 2026-12-19 (later still): \mine comms fixes from the first in-game try
- 10:26 in the Dwarven Mines: "no Commissions section". The tab list from getListedOnlinePlayers() is UNORDERED; the
  screen sorts it (list order desc, team, profile name case-insensitive). Hypixel lays out its columns through those
  names, so "Commissions:" and "Royal Mines Mithril: 2%" were far apart. Fix: the Pyjinn sends each entry's sort keys and
  Python sorts (sort_tab); find_commissions also falls back to any "Name: N%/DONE" line that names a commission (not the
  "Goblin Raid: 0%" event widget). Method names getTabListOrder / getProfile().name() are unverified on 26.4 (each has
  a fallback); the next \mine comms writes the sorted tab list to mining/mine.log to check.
- 10:38 on the Private Island: an empty Commissions widget made the next heading "Pet:" a commission. Now a line counts
  only with a % or DONE.
- Seen in the dump: Mithril powder 2,903, Gemstone 0, a "Pickaxe Ability:" widget (could replace the chat-driven
  ability state later). Tests 30 OK. Deployed.

## 2026-12-19 (later): \mine phase 1 (block miner) built; curve_turn snaps to mouse counts, can catch mid-turn moves
- **New scripts/mine.py** (docs/mining.md). `\mine here [mithril|titanium|gems|<gem>|<block>] [speed N] [minutes M]`:
  it stands still and mines target blocks in reach. Scan with get_block_region, then a line-of-sight voxel walk to points on
  open faces, then score = value / (break + turn + reaction) and pick the best (sometimes a near-equal second). Then a
  curve_turn flick (pace 0.55-0.85), a crosshair check, hold attack until the block changes, and a log-normal reaction delay.
  The other pieces:
  - Break time follows the wiki formula (round(strength*30/speed), instant under half a tick, else at least 4 ticks).
  - Mining Speed is learned from breaks (median of 15) and saved to mining/mine.json.
  - Mining Speed Boost is driven by its chat lines (off after 3 presses with no answer).
  - A kind that won't break (breaking power) is dropped after 3 timeouts. It never mines the block under your feet.
  - Watchdog as in \farm: pause on your input; alarm on a camera turn, a teleport, more than 5 blocks from the start, a menu,
    a hotbar change, DMs or staff.
  - `\mine comms` parses the tab-list Commissions and picks one the VeinForge way. `\mine probe` reports what it sees.
  - Untested in-game. The user hasn't yet given HOTM level, tool/speed, /warp forge or Royal Pigeon (the code doesn't need them).
- **bzauto.curve_turn**: every frame's offset from the start is snapped to the mouse step 1.2*f^3 (f = sens*0.6+0.2;
  the sensitivity is read once from the game through Pyjinn, and turns aren't snapped if that fails). farm.micro_turn snaps too.
  New `pace=` (quicker turns) and `watch=True`. The sim showed that a camera move landing during a turn was silently
  overwritten, because curve_turn sets an absolute angle every frame. That is exactly what a staff rotation check looks
  like. With watch=True it raises TurnDisturbed; \mine turns that into a pause if the cursor moved (you) or the alarm
  otherwise. **\farm and \bzauto still turn without watch**: worth switching them over once \mine has proved it in-game.
- JellyLabScripts (the user's link): MightyMiner (the original that VeinForge ports; archived Feb 2026, 1.8.9),
  FarmHelper (archived; its README warns that discord.gg/jellylab is a stolen, malicious server). Its ideas: recorded
  human reactions replayed during staff checks (movrec files), a lower-average-BPS failsafe, and "the admin rotated you
  back: DO NOT react". MineTrainer/NeuralTrainer: behavioural cloning from 160x90 screen frames (EfficientNet + keys/
  mouse bins), no dataset or model published. Nothing there beats VeinForge as the reference; no code taken.
- Tests: bazaar/test_mine.py, 27 OK. Every module passes on its own. Running all modules in ONE process gives 11 errors in
  test_bzauto_sim (shared fake minescript); that's already the case without today's changes. Deployed bzauto.py, farm.py,
  mine.py (a running \bzauto keeps its old code until restarted).
- Next: the user tests `\mine comms`, `\mine probe` and `\mine here minutes 2` in the Dwarven Mines (docs/mining.md has
  the steps), then phase 2 (claiming at an Emissary, mining for the picked commission).

## 2026-12-19: research: github.com/topics/skyblock-macro (18 repos). Nothing built yet
- **7 are malware lures. Never open their pages:** venkatrice-tech/oringo-*, abouday8/polar-*, aldior-co/polar-*,
  sachinpatil3803-lgtm/polar-*, adarshmaurya61634-rgb/taunahi-*, Fizza20/taunahi-*, shard62/prism-launcher-*. They share one
  pattern: a "PowerShell Install Button" pointing at a GitHub Pages site whose index.html XOR-decrypts an obfuscated payload,
  a random-named file under .github that an obfuscated workflow touches with fake commits every few hours, crypto
  "buy me a coffee" addresses, and botted stars. The two most-starred repos on the topic are lures.
- **GrishMahat/VeinForge** (LGPL-3, Mojang mappings, 1.21.11, MightyMiner port). The only working feature is the
  **Commission Macro**, and it's what we want for the HOTM grind. How it works:
  - It reads commissions from the tab-list "Commissions" widget and picks one by score: Titanium 5 < Mithril 10 < Mithril Miner 15
    < Glacite 20 < Goblin 30, plus a (1 - progress) x 6 penalty. A chat line "COMMISSION COMPLETE" with no ':' triggers an
    immediate claim.
  - It travels by /warp forge (when the forge is closer to the target than the player is), then walks a recorded
    144-node / 330-edge waypoint graph of the Dwarven Mines (resources/veinforge/Commission Macro.json) with A*.
    On 3 path failures it changes lobby via hub -> forge.
  - It claims at the nearest of 5 Emissaries (coordinates in CommissionUtil) or with a Royal Pigeon.
  - BlockMiner looks at blocks within 4 blocks of reach from each standable spot around the player. It keeps only blocks
    with a visible face and scores each as (strength / speed x k1 + angle change x k2 + dist^2 x k3) / priority.
    It then turns with an eased Bezier curve (300-600 ms), holds attack, and moves on when the block changes, after a
    500 ms look-away timeout, or when mining takes longer than the expected time + 40 ticks.
    Block map: mithril = gray wool / cyan terracotta (500), prismarine (800), light-blue wool (1500); titanium =
    polished diorite (2000); gemstone = stained glass (Ruby 2300, Amber/Sapphire/Jade/Amethyst/Opal 3000, Topaz 3800,
    Jasper 4800, Onyx/Aquamarine/Citrine/Peridot 5200).
  - Its RouteMiner (gem routes with etherwarp between nodes) reuses the same BlockMiner.
- **tiger3123/AutoVoidgloom, AutoRevenant, AutoZealotFarm** (26.2 Fabric). All pushed within minutes on 2026-12-13 with
  keyword-stuffed READMEs; the code looks AI-generated. The source has no network code, but the release JARs are
  unverifiable, so never run them. One idea worth taking: HumanAimEngine snaps each rotation step to the mouse-sensitivity GCD
  (1.2*f^3, f = sens*0.6 + 0.2, as vanilla MouseHandler does). Our curve_turn doesn't do this yet.
- Not useful: KoreForge (a 1.8.9 Forge cheat client with a license server), GardenEase (a lane/S-shape farm macro, which
  \farm already covers), CoinCartel MKB (2020 macro-mod Bazaar scripts that bzauto surpasses), CF-Handler (a restarter
  for a paid AH bot), Polinex/Nebula (closed source; only their .github orgs are public).
- **Recommendation:** build `\mine`, a Minescript version of VeinForge's Commission Macro for the HOTM grind. Make its block
  miner the shared core that gem-route mining reuses later. Add GCD snapping to curve_turn as part of the work.

## 2026-12-18 23:55: day review; the 16:06 stop (server hop after a reboot) fixed
- Run 09:20-16:06 (restarted 11:15, 12:02 and 12:18 to pick up deploys). Bazaar realised 155.5m -> 177.9m (+22.4m,
  ~3.3m/h). AH: 21 sales, +40.7m profit (biggest: Fast Atomsplit Katana +4.15m, Mole Lvl 57 +3.84m, Bal +3.78m). 36 snipes,
  all before 12:01: after the 12:18 restart the slots stayed full, so only super deals qualified and none appeared.
  The only skips were margin gone / price far from expected (Figstone, Enchanted Mycelium x7, Cane Knot, Raw Salmon)
  and one "couldn't open the Bazaar" at 14:04 that it recovered from.
- **Why it stopped at 16:06:** the Hypixel Scheduled Reboot at 16:02 was handled (evacuated to mini111DD, back trading at
  16:03:36). Then at 16:06:20 "Sending to server mini64DW..." moved us again, 4 s after REBOOT_WINDOW (180 s from the
  "Evacuating" line) ran out. A SkyBlock -> SkyBlock hop sends no world event on 26.4, so the watchdog stopped on
  "teleported 23.8 blocks" and the alarm rang. No crash: the job exited with code 0 at 16:07, the game sat idle until the
  user closed it at 23:50, and no orders were claimed or relisted for 7.7 h.
- Fix (scripts/bzauto.py): `_HOP_LINE` matches the system line "Sending to server X..." and sets `_SERVER["hop"]`. Within
  HOP_WINDOW (20 s), a teleport or drift is a server move (ServerMoved -> rejoin_skyblock), not an alarm. A hop does not
  start the 3-minute restart countdown, and rejoin clears it. A player typing the text doesn't count, because their chat
  line starts with their name. 2 tests added; 277 OK. Deployed.

## 2026-12-18 11:55: trader check; AH snipes: super deals only while slots are full; slot swaps
- Check: \bzauto max is running cleanly (cycle 38 of this run, realised 163.1m; +9.4m since 23:00 yesterday,
  ~1m/h this morning). The only failures were skipped orders (margin gone, price far from expected) and one cycle error
  last night that it recovered from. AH: 14/14 slots listed, plus **21 bought items (157.9m) waiting unlisted in the
  inventory**, so 252.7m was tied up. That squeezed the Bazaar: "no room for the refund (5 slots needed, 4 free)", and flips
  were shrunk to fit.
- User: "my inventory is starting to fill up with a lot of AH items". This reverses yesterday's "hoarding snipes is fine".
- Change (scripts/ahflip.py Sniper): `update_pause()` runs after housekeeping and after each snipe batch. Sniping pauses while
  >= SNIPE_MAX_WAITING (3) items have status "bought" (waiting for a slot), or while fewer than SNIPE_MIN_FREE_SLOTS (8)
  inventory slots are free. While paused, budget() returns 0, so the feed queues nothing. A chat line shows on pause and on resume.
  Bazaar->AH crafts were already blocked when the slots were full (listing_room). Tests 263 OK. Deployed, but **the running
  trader has the old code until it's restarted**.
- Then (user: "when slots are full only grab SUPER profitable items with volume that matches the price"): a tiered rule
  replaces the flat pause at 3. **Slots free:** normal snipes. **Slots full** (listed + waiting >= 14): only
  `snipe_super` deals (bz/ahflip.py SNIPE_FULL_*): ROI >= 40%, profit >= 2m, >= 5m profit per day held, and sales a day
  matching the price: under 5m needs 10/day, under 20m needs 5/day, under 50m needs 3/day, and nothing at 50m or more.
  The feed judges with strict=, and snipe_now re-checks deals that were queued before the mode flipped. **Paused
  entirely:** >= 6 bought items waiting (SNIPE_MAX_WAITING 3 -> 6), or < 8 free inventory slots.
  Back-test on the 79 ledger snipes: about 8 would pass while full (Goldor's Boots 5*, Necron's Leggings 2*, Ancient
  Maxor's Boots, Skeleton/Armadillo pets, Seal Ring...). Megalodon, Monkey and the Atomsplit Katana would not. The sales a
  day figure is per key and looks inflated for starred Shadow Assassin pieces (134/day, yet they held for 13 h+).
  Tests 265 OK. Deployed. Needs a \bzauto max restart.
- Then (user: "add your idea too, just take account of fees placed when listing"): **slot swaps.** scripts/ahflip.py
  `swap_plan` / `swap_slow` run in Sniper housekeeping after sell_all (1 per pass). They only act while all 14 slots are
  listed and bought items are waiting. `slot_rate(it)` = (net after that listing's fees and the tax - cost) /
  (expected days to sell + 6 h), where days = 1 / sales a day (3 if unknown), and at least as long again as it has
  already been up. The best waiting item B goes up against each listing A that has been up >= 12 h (SWAP_MIN_LISTED_H)
  and was swapped out fewer than 2 times. gain = B's profit - A's rate x B's slot time - A's **relist listing fee**
  (new `bz/ahflip.py listing_fee`: 1/2/2.5% + duration fee, not refunded on cancel; the fee A already paid is sunk).
  It swaps at gain >= 500k (SWAP_MIN_GAIN): cancel A (back to "bought", target = its listed price, `swapped_out`+1),
  then list B. sell_all now lists the best slot_rate first, not ledger order.
  Dry run on the live ledger: Monkey -> Honored Bone Necklace (+2.29m), Megalodon -> Bal (+2.60m after ~601k fee),
  then no more. Tests 271 OK (3 swap tests). Deployed. Needs a \bzauto max restart.
- Then (user: "the shadow assassin armour sold but it hasn't claimed"): it sold at 12:03:18 ("[Auction] X bought Y for
  N coins CLICK" in chat) and was claimed at 12:08:19, because claim_all waits for the API to drop the auction (about 1 min)
  and then for the next housekeeping (every 2.5-4 min). Fix: bzauto `route_chat` passes "[Auction]" lines to
  `Sniper.on_auction_chat`. SALE_RE takes the item name, normalised with `norm_name` (no stars or icons). `hot()` goes true
  4-12 s later (SALE_CLAIM_DELAY), so bzauto leaves its cycle at the next safe point. snipe_now then runs
  `claim_all(names)` + sell_all first. claim_all(sold_names) also checks listed items with that name even while the API
  still shows them live. The menu decides (`auction_done`), and a forced item that's missing from the menu is not settled.
  Tests 275 OK (4 new). Deployed. Needs a restart.
- The backlog drains only as listings sell or get repriced (6 h stale / 96 h dump). Megalodon (30m) and Monkey (23m)
  are big slow ones. Next idea if the backlog stays: when a waiting item's expected profit/day beats a stale listing's, swap them.

## 2026-12-17 19:45: profit check after `\bzauto max`; AH stale listings repriced; ghost listings fixed
- Profit check: nothing was burned. At 14:52 the purse was 182.8m. Since then the purse went into AH snipes:
  168.6m is now in 17 unsold items, worth about 200m after tax at the cheapest competing BIN (about 18m of that is
  the Atomsplit Katana: 52m in, 73.9m listed, no sales history, so it's uncertain). Sold AH flips: 78.2m -> 112.5m.
  Bazaar realised went from 105.6m to 126.7m (+21.2m) in about 4 h. The real losses are Diver's Shirt (1.31m in,
  sells for 0.65m) and the 5-star Shadow Assassin Boots (2.98m in, about 2.3m).
- Found: (1) stale listings were only reported (`report_stale`) and repriced on expiry after 48 h, so 6 listings sat
  far above the market while holding slots. (2) Two listings the API never matched to us (Ice Knight Minion Skin,
  no item uuid; Ender Artifact Upgrade) had `listed_auction` "" and claim_all skipped them, so they stayed "listed"
  after selling. Manage Auctions showed 12 auctions, but the ledger said 14, so it stopped listing ("all auction slots
  are in use") with 3 snipes waiting in the inventory.
- Changes (scripts/ahflip.py): `reprice_stale` replaces report_stale in Sniper housekeeping (claim -> reprice -> sell).
  A listing up AH_STALE_HOURS (12 -> 6, bz/ahflip.py) with someone else's cheaper one in front is cancelled
  (Manage Auctions -> our auction -> "Cancel Auction", -> Confirm if asked) and relisted just under it. It never goes
  below list_floor, and only when that drops it >= AH_REPRICE_MIN_DROP 2%. At most 2 per pass. It needs a free
  inventory slot, and gives up on an item after 3 failed cancels. The new price becomes `target`, and the old one is
  kept as `first_target`. claim_all now also checks unmatched listings (no listed_auction, listed > 10 min) in
  Manage Auctions, at most every 30 min each.
- Decision (user): keep sniping when the auction slots are full. Hoarding snipes in the inventory is fine.
- The cancel menu names ("Cancel Auction") are from memory, not recorded: watch ahflip.log for "no cancel button"
  dumps on the first run. Tests: 6 new (FakeAH has own-auction view + cancel). All 259 OK. Deployed.
- Then (user: "yeah fix"): a stale listing held >= AH_DUMP_HOURS (96 h, = AH_CUT_HOURS) has no cost floor. It goes
  just under the cheapest competitor, but never under 90% of the key's sales p25 (AH_DUMP_SALE_GUARD; a guard
  against a mislisted one-off). Both target_for and stale_price use `Flipper.floor_for`. The Diver's Shirt
  (bought 2026-12-16 09:56) reaches 96 h on 2026-12-20. Tests 261 OK. Deployed.

## 2026-12-17 19:00: research: which money method to automate next (no code changed)
- Baseline: trader ~4m/h (runs alongside anything), AH ~0.7m/h, farming at Farming 18 ~1m/h (estimate only).
- Kiwi (Elite API): Combat 36, Cata 33, Zombie/Eman/Wolf slayer 7, Spider 6; Rev T5 unlocked (0 T5 kills yet);
  HOTM 1, 0 gemstone powder; Fishing 10; Necron-type armour, Giant's Sword, Flower of Truth, Ragnarock.
- Patch notes Nov 24-Dec 15: no farming change found (Oct-Nov 18 not checked). 0.28 (Dec 8): pure vanilla ore 5->4,
  sponge nerf (NPC 50->20, 160x recipes), big fishing revamp; Hypixel wants players on gemstones/dwarven metals.
- Drop tables (hypixelskyblock.minecraft.wiki, the community wiki since the official one closed in July 2026):
  Rev T5 100k, 10M HP: Flesh 32-64, Viscera 10%, Foul Flesh 3 @10%, Scythe Blade 0.2%, Shredded Sinew 0.1%,
  Severed Hand 0.075%, Warden Heart 0.02%. Voidgloom T4 50k, 210M HP: Null Sphere 32-64, Null Atom 5%,
  Twilight Arrow Poison 64 @5%, Transmission Tuner 2.5%, Summoning Eye 1%, Etherwarp Merger 0.5%, Pocket Espresso 0.5%,
  Judgement Core 0.075%, Ender Artifact Upgrade 0.05%.
- Next: price those at live Bazaar/AH -> EV per boss x user's kill time -> coins/h; compare with an HOTM grind into
  gemstone mining (the user is happy to do HOTM). Pick one and script it.

## 2026-12-17 18:00: `\bzauto max` (one command) + Bazaar -> AH crafts automated
- The user wanted one simple command for the most profit from a 180m purse. `\bzauto max [afk]` reads purse + the
  trader's Bazaar stock + AH items. The Bazaar gets min(MAX_BAZAAR_CAP 45m, 40% of total), "fixed" (it saturates
  past that). The AH (snipes + crafts) gets the rest less 5% kept back. 180m -> `run 45m fixed ah 126m`.
  Re-run `max` now and then to re-split the profit.
- Bazaar -> AH crafts run inside bzauto when AH trading is on (t.ah = the Sniper). start_ah_crafts (cycle step 4,
  before flips) takes rows from bz.ahcraft.scan (every 5 min, using the snipe watcher's market and history) when they
  have no flags, ROI >= 25%, profit >= 150k and >= 4 AH sales/day. It starts a ONE-unit craft group (ItemState.
  craft_ah = planned proceeds) with ingredient buy orders, limited to AHCRAFT_ORDER_SLOTS 5 Bazaar slots, 3 of the
  14 auction slots kept for snipes, and at most 2 of an item on the AH or being crafted. It's paid from the AH cap:
  committed() leaves those ingredients out and Sniper.reserved holds them. Quick Craft as usual, then ah_handoff
  moves the item (by its new uuid) into ah_flips.json as status "bought", src "craft", with the scan's target. The
  sniper's housekeeping lists, reprices, claims and books it. One unit per group because an inventory click moves a
  whole stack into the auction. margin_for and craft_pays use AH proceeds for these groups. A failed craft blocks
  the item for 24 h. Without `ah` the ingredients are held, not crafted. Non-Bazaar stock is never offered.
- Instant buy (visitors.bazaar_buy) was NOT used: it never succeeded in game (visitors.log "got 0"), so the
  proven buy-order path is used instead.
- `python -m bz.ahcraft --results` = how the crafts really sold. Tests: AhCraftSimTest (3), MaxCommandTest,
  test_ahcraft results. All 251 OK. Deployed. Not yet run in game: the first live AH-craft listing goes through
  ahflip.list_item, which is proven on snipes.

## 2026-12-17 17:00: Bazaar -> AH craft prototype (read-only scan); "are we maxed?" review
- Compared against Coflnet's flipping guides (sky.coflnet.com/guides/best-flipping-strategy and the related ones).
  They claim 5-10%/day at 20m+. The trader makes ~50m/day on 40m in ~12.5 h of running. Planner grid: 40m/14 slots
  54m/day, 100m/14 slots 56m, 100m/21 slots 68m. So Bazaar flipping saturates around 40-50m of capital on 14 slots.
  Levers that are left: hours run, Bazaar Flipper (21 slots), and capital moved to the AH.
- New `bazaar/bz/ahcraft.py` (`python -m bz.ahcraft`) finds recipes whose product sells only on the AH and whose
  ingredients are all on the Bazaar (487). Value = our AH history (or Coflnet) median/p25, capped by the cheapest clean
  BIN, after ahflip.net fees. Cost = buy orders + measured chase, with instant-buy cost too. Speed = sales/day x
  SHARE 25%. Flags: CHECK (>300%: bad recipe data / unsellable), NO-LISTING, UNDERCUT. Locked recipes are listed with
  what they need. ahflip.Cofl got a `limit` argument.
- First scan (17:00): 74 usable. The top ones are slayer-gated gear: Tarantula Helmet/Leggings/Chestplate (Spider
  4-5), Final Destination armour (Enderman 3-4), Sorrow armour, Thunder Leggings, Hotspot Hook, Magma Lord Boots.
  Best 14 (the AH has 14 auction slots, shared with snipes): ~107m/day on ~145m of capital on paper (~90m/day with
  ingredients bought instantly, which uses no Bazaar slots). Unverified: real share/price impact, Quick Craft
  availability, NEU requirement data, crafted plain items vs enchanted ones in the history. Tests: test_ahcraft.py (4).
- Next: if the user wants it, a small live test (a few cheap fast-selling items, instant-buy ingredients, measure
  realised price and time to sell) before automating crafting + listing through scripts/ahflip.py.

## 2026-12-17 16:00: Bazaar spread economics: execution costs, queue-aware relists, adverse-selection keep rule
- The user asked whether Optiver's bid-ask spread explainer was worth adding. Verdict: no, it's a beginner glossary.
  Then: "implement what's best, follow economic principles, adverse selection". Measured first, from trader.log
  (1,054 matched flip fills, 880m coins): quoted margin 11.07%, realised 10.76%, so it kept 97% of the spread. Buy chase
  was +0.28% and sell slip -0.28%. Stock held 8-24 h realised 8.2% against 11.7% quoted. Bids that rested 4 h+ fared
  worse. Adverse selection in completed trades is small, because each cycle re-checks the margin against the live ask.
- New `bazaar/bz/execution.py` parses trader.log into per-item chase, slip and markout. Markout (adverse selection) =
  first list after the fill vs the plan's quoted sell, so PLAN lines now log `q=<quoted sell>`. Each item is shrunk
  toward the all-item average (20m coins of prior weight), only costs are applied, and every adjustment is capped at
  15%. `engine.Settings.execution` = {pid: (buy_adj, sell_adj)} plus "*" for unseen items. Order legs cost
  quote x (1+chase) and offers earn quote x (1+markout+slip). Position.buy_prices / sell_price stay the prices to
  place orders at, and Position.exp_sell is the expected sell price. bzauto uses it in pick_flips (EXECUTION_COSTS,
  re-read every 30 min). The CLI uses it in plan/grow (`--no-execution` turns it off) and has a new `execution`
  report. `\bzauto exec` puts a summary in chat and the full report in trader.log.
- trader.decide_buy: a top bid is cancelled once the trade earns under keep_margin_frac x min_margin (1%), not 0%.
- Queue-aware relists: `trader.queue_minutes` = units priced ahead of ours / the side's flow per minute. When
  outbid/undercut but the queue clears within queue_wait_min (4 min), keep instead of relisting (it was 1,431
  relists + 4,187 "cooling down" keeps in 3 days). bzauto.queue_min skips craft ingredients (a group waits on its
  slowest member) and stops waiting after QUEUE_WAIT_MAX_S (10 min) behind small orders.
- data.ingame_names now holds the shard/essence/book renames (moved out of bzauto.refresh_market) so the CLI maps log
  names the same way.
- Seen in the log, not changed: "Flipped 122 Fine Ruby Gemstone" when Hypixel flipped only 4 (the rest were already
  offered). Hypixel's "-2.4m expected profit" line is its own number; the 4 sold at 25,456 (no loss).
- Docs: docs/bazaar-how-it-works.md "Spread economics", bazaar/README.md. Tests: test_execution.py (15) +
  QueueClockTest (2). All suites 242 OK. Deployed. Not yet run in game.
- Watch in game: "outbid/undercut, but the orders ahead fill in ~N min; waiting" lines, and fewer relists. From now on
  the `execution` report fills in the markout column (needs a few hours of new PLAN q= lines).

## 2026-12-17 14:10: \farm dug holes at column steps: attack only on crops; wade the water if the beams go
- In game (12-16 23:09 and 12-17 13:53): stuck at a column step at **y 67**, 4 blocks under the farmland. The user:
  a beam landing tramples the farmland to dirt, then it "breaks through the dirt". Cause: attack stayed held through
  back_into_lane and the step (re-pressed right after a beam landing), so any non-crop under the crosshair (trampled
  dirt, a crop not regrown yet) was dug while the step stalled and retried.
- Fix: `guard_attack` (DIG_GUARD) holds attack only while `player_get_targeted_block` is a crop; called every loop
  turn while strafing. next_lane / step_once let go of attack (the guard re-presses it). FALL_STOP: feet 0.6+ under
  the farm on a crop column = alarm "fell below the farm" (fill it and till it again).
- The user's idea: take the beams (and posts) out and cross through the water. Supported: `water_gap` sees open water
  with air above between the columns -> `wade_over` walks in (no jump: a jump from the farmland lands hard enough to
  trample), holds jump against the far edge to climb out and lets go as it rises (no slow checks while jump is held,
  or it hops on the farmland). Logged as "into column N through the water". With beams still there it jumps as before.
  Efficiency gain is small (9 crossings a lap); the gain is no trampling and no posts/line-up fuss.
- Sim: CarrotPlotWorld has a crosshair, trampling on hard landings, digging (attack 0.7 s on a non-crop) and an
  open-water variant. New tests: beams lap = trampled but 0 digs; open water = 9+ wades, 0 trampled, 0 digs; a stalled
  step on bare farmland = 0 digs (the old farm.py: 6 digs); guard follows the crosshair; a hole stops it.
  All suites 225 OK. Deployed. Not yet run in game.
- User actions: fill the holes near x -30 / -39, z -143 and till them; optionally break the beams + posts.

## 2026-12-17 03:00: \farm rows: sneak onto the next column (it struggled at lane ends)
- In game (23:04): lanes 1-5 fine (drift 0.02-0.25), the first beam crossed on the first try. Then the one-block
  step after lane 5 took 9+ s: full-speed W plus a 0.15 target plus slow loop moments meant overshoot, then back,
  4 tries of 1 s each.
- step_once: a beam = walk + jump until past it and down (sneaking would stop at the beam's edge); then sneak_onto
  (W/S sneaking, polls only the position, 10 ms) to within COL_STEP_TOL 0.18. walk_along for long moves.
  next_lane refreshes last_pos after the step (the sim caught a false "teleported 8 blocks": the step no longer runs
  the watchdog).
- Sim: random 0.3 s stalls in pump (8 %); a step is timed: one-block median 0.73 s (worst 0.79), beam 0.73 (worst
  1.06); 80 columns in order. Brushing a beam's side while strafing no longer counts as a post hit (only during a
  step). 42 OK (x3). Deployed.
- The user asked about farming the middle columns two at a time. Not possible with one crosshair (one block per
  tick under it; you break one crop per block walked). A camera sway to alternate columns would look robotic.
  The lever is Garden speed (the meta: ~377 speed, near the 20 blocks/s cap).

## 2026-12-17 02:30: \farm rows: no W/S mid-lane, resume in place, own camera moves = pause
- In game (22:59): lane 1 drift 0.01 (the exact yaw works); lane 2 drift 0.95: the W/S re-centring held W through
  one of the loop's slow moments (the inventory check) and pushed it a column over. The user: "the w,s thing breaks
  every 2nd row", "don't tp when [I] interfere", "use my thing with x column, 1 row = 1 x column".
- keep_in_column removed (track_drift only logs). The x is fixed at each lane end (row_step to the next column's x).
- resume_in_place: after a pause or a trade cycle (expect None), if you're on the field (lane span +-1.5, height
  -0.5..+1.3, within 1.2 of a column): turn to the farm angle, line_up onto the nearest column's x, lane i's
  direction = first_dir for even i, and carry on: no /warp garden. Off the field: warp as before. The first segment
  also starts in place.
- verify_rot / check: the camera moving within USER_RECENT (3 s) of your own input raises UserActive (a pause), not
  the "camera moved by someone else" alarm (the 23:00:41 stop).
- Tests: CarrotPlotTest (yaw +0.05) + CarrotResumeTest (nudge 0.4 + turn 35 deg mid-lane: same column, no warp, lap
  order intact; own camera move = pause). 42 OK (x4). Deployed.

## 2026-12-17 02:00: \farm rows: track columns by position; fix the beam jump (it re-farmed the first strip)
- In game (22:53): "struggles to go row by row", "skips rows", "just breaking the same 4xn, not jumping over".
  Causes: (1) it strafed with up to 0.5 deg of random yaw, and carrots don't hold you in a column: 0.8 blocks of
  drift a lane, into the next column; (2) next_row picked the next column from the block under you, so after a
  drift it skipped one; (3) you're 0.6 wide, and back_into_lane allowed +-0.4 off the end row, so your body
  overlapped the next row, where the beam has a post: the jump failed and it carried on in the same strip.
  The sim missed all three (its strafe ignored yaw, and its post check used only your centre).
- Now: plan_field returns `cols` (column coords in walking order) and \farm auto saves them (old farm.json: rerun
  \farm auto). Farmer.col_i counts columns; row_step steps to the next column's centre by position, checks
  floor(pos) == that column, retries (backs into the end row first), and raises an alarm after 3 failed tries.
  Before a beam jump back_into_lane lines up within 0.12 of the end row's centre. keep_in_column taps W/S when
  you're > COL_SLACK (0.12) off the column's centre. In rows mode the yaw is held exactly (no yaw DRIFT).
  AUTO_PITCH 78 -> 81. The lap ends by column index (the END_RADIUS check fired at the start of column 79 of 80).
  LOG_LANES: one farm.log line per lane (column, end position, worst drift) plus each beam crossing.
- Sim: CarrotPlotWorld strafes along the real yaw and checks posts against the whole hitbox; the test runs with
  yaw +0.4 deg. New logic: lap 1 = the 80 columns in order, worst drift < 0.3. Old logic in the same world: wobbled
  -45/-46/-45/-44..., 803 post hits. Suites 40 OK (x4). Deployed.

## 2026-12-17 01:20: \farm movement made human (the user: "the flying thing did not work... too robotic and obvious")
- First in-game run (22:46): `\farm auto carrot solo` from the middle of the plot flew to the south-west corner; the
  user stopped it after 9 s. Cause: aim_step glued the camera to a point 5 blocks above the start (35 % of the
  remaining angle every frame, the pitch diving as it got close), a straight-up climb then a beeline, walk_to's
  fixed 35 deg pitch, and linear micro-slides at half of all lane changes.
- Now (details in docs/human-like-input.md): no flying to the start by default (FLY_TO_START = False). `\farm auto`
  says where the start corner is unless you stand on it; on it, it lines you up (sneaking, WASD: `nudge_keys` /
  `line_up`), turns to the farm angle, runs `/setspawn` (SETSPAWN_CMD, not yet seen in game: check chat) and farms.
  rewarp = `/warp garden`; landing <= 8 blocks off: walk there; further: alarm (or fly if FLY_TO_START).
  Flight (pests / FLY_TO_START): `start_trip` + `move_toward` with per-trip habits and occasional `look` turns
  (curve_turn); aiming only within AIM_NEAR of a pest. `micro_turn` (eased) replaces the linear slide;
  DRIFT_CHANCE 0.15. aim_step and TURN_RATE removed.
- Tests: fake World now moves with all 4 keys (flying too). GoToStartTest: flight = 1-10 separate turns, pitch
  <= cruise + 8 after the first turn; rewarp warps by default; a warp landing 4 blocks off walks and lines up;
  flies back only with FLY_TO_START. 40 OK (x5). One traced flight: 4 turns in 18 s. Deployed.

## 2026-12-17 00:40: \farm fits the Carrot preset (simulated lap)
- The third probe (22:41, crop layer found at y 71) plus the user's screenshots: Carrot preset on Plot 1 = crops
  x -45..44, z -143..-50, farmland at y 70; water at y 70 under a beam at y 71 (top slab / stairs / planks) every 9th
  column (x -41..40), so the strips are 4, 8 x9, 4 wide = 80 columns. Posts (a bottom slab at y 72) on 2 rows in 3,
  never on the end rows. A 2-wide grass path then cobblestone on the east and west; the wall rows z -144 / -49 are
  cobblestone and stairs, with one-block grass gaps (the user: "the wall is indented an extra piece in some rows").
- Every strip is an even width, so each beam is crossed on the wall-end row z -143, where there are no posts.
  Lanes end by the span (the last crop), so the grass gaps don't matter. The beams cover the water, so you can't
  fall in.
- Bug fixed: LOST_MIN was 8 min since the last rewarp, but a lap of a full plot takes ~25 min, so it would rewarp
  "lost" every 8 min and never get past the first third. Now: no lane finished (and no rewarp) for 2 min.
  next_lane resets lost_in_row.
- The farm radius in rows mode now includes the lanes' length (the hypotenuse of the start-end distance and the span).
- New sim: test_farm_sim CarrotPlotTest / CarrotPlotWorld, the real layout (posts block even a jump, a beam needs
  a jump, gap columns let you walk a block further). plan_field gives 80 lanes, start = end row (-44.5/44.5, -142.5);
  40 sim min: all 80 columns, 15 crossings all at z -143, 0 post/beam hits, a lap + rewarp, then the second lap.
  farm 31 + rows 6 + visitors OK. Deployed. Not yet run in game.
- Next: the user runs `\farm auto carrot solo` on the plot. Watch the first beam crossing and the fly back after
  the lap; then `\farm auto carrot run 40m` (with bzauto).

## 2026-12-17 00:10: \farm probe map finds the crop layer itself
- Two probes of the Carrot preset came out 1-2 blocks too high: the map assumed your feet were on the farmland, but
  you were standing on a beam or slab. They still showed the same divider columns as the Potato preset (x -41, -32 ...
  40, every 9th) plus posts one block above them on alternating rows. So the Carrot preset looks like the Potato
  preset's 8-column strips, with posts that make jumping the beams harder.
- `cmd_probe_map` now scans y-5..y+3 (a 3-block grid) for the layer with the most crops and maps that, wherever you stand
  (if it finds no crops it falls back to your feet and says so). It also writes two side views through where you stand
  (along x and along z, 3 below to 4 above the crops). Tested offline with a fake beamed farm; farm suites OK (30). Deployed.
- Next: the user reruns `\farm probe map`; then make `\farm auto` fit the Carrot preset (a 1-plot loop or 3 plots in a row).

## 2026-12-16 23:50: farming revisited: what the farm setup needs (research, no code changes)
- Why the 15 Dec runs failed (farming/farm.log): no Agronomy Sack (the inventory filled in 15 s), and the Garden spawn
  wasn't on the farm (/warp garden landed 165 blocks away). The /desk Potato preset also needs 80 short lanes with a
  beam to jump every 9 columns (rows mode), which is fragile.
- Sources: the Hypixel wiki has been shut since July 2026. FarmHelper was archived on 2026-02-25; its S-shape crop macro
  strafes A/D with attack held and walks forward (or back) into the next lane at a wall, or drops down a level and
  turns 180 degrees. Elite guide "A Beginner's Guide to Pest Farming" (eliteskyblock.com/guides/eAb9M5): before
  Farming 20, build "a 3 plot wheat farm by combining 3 default carrot farm plots", with 3 plots in a row, best along
  the bottom edge of /desk. Carrot meta farm: 5 plots, 1 layer, loops (no rewarp), yaw -135, pitch 1, speed 377 with
  Depth Strider 3, keys A/W plus S/D on the cross lane. The guide has litematics of a 5-plot and a 1-plot loop
  (/tptoplot), and you can see it with /visit AllDayErDay. A Sundial sets your Garden speed without Rancher's Boots.
- Proposed to the user: a sack + compactor first; 3 plots in a row with the default Carrot preset, joined into long
  lanes; \farm step mode; /setspawn at the start.
- Profile check (the Hypixel dev key in hypixel_key.txt has expired: 403 "Invalid API key"; the Elite API works with
  no key: api.eliteskyblock.com/account/<name>, /profile/<uuid>/<profileId>, .../inventories/<inventory id>,
  /garden/<profileId>). Kiwi: Garden 4 (510 XP, 96% to 5), plots beginner_1-4 only (the cross round the barn, so no
  3 in a row yet), Farming XP 182k. The Small Agronomy Sack is in the inventory but FULL (POTATO_ITEM 2,239 of
  2,240), so the potatoes went to the inventory. The Personal Farming Compactor 4000 is in the ENDER CHEST, so nothing
  was compacted. Tool: a Diamond Hoe (Harvesting V, Replenish I, Turbo-Potato I) in inventory slot 25, not the
  hotbar. SkyMart Vacuum in slot 26. Mooshroom Cow L81 + Green Bandana; Sprout boots + chest; Peony necklace/belt/bracelet
  worn; Peony Cloak in the inventory, not worn. Depth Strider III on the SA / Maxor's / Necron's boots.

## 2026-12-16 23:30: capital back to work: Bazaar loss-cutting floor, inventory-sized flips, AH relist rules

Research (SkyTools, Fyba; web search was down): Fyba's flip coins/hour assume 100% of a market's instant trades
(our planner assumes 5%). SkyTools rates are gross, and Topaz/Mineshafts include Mining Fiesta Glossy Gemstones (Cole, ~4.5 days
left). Our measured rates: Bazaar ~3-5m/h at a 40m cap, AH ~0.7m/h. The problems found: the trader used 11.5m of its 41m
cap, and **38m of the 40m AH cap was tied up in 13 listings**, so the sniper's budget (cap - tied up) was ~2m.

**Bazaar (bz/trader.py, bzauto):**
- `sell_floor` steps: cost + 1% → break-even at `stop_loss_hours` **6** (was 24) → a loss ramping to `max_cut_loss`
  **20%** under break-even over `cut_loss_hours` 24. Past 20% it holds and says once ("Cancel it by hand to take
  the loss"). A **dip** (live best offer > `DIP_Z` 2 sd under its 7-day mean, when the planner has the trend) holds at
  break-even. Enchanted Glass (cost 366.8k, market 324k, 25.5 h) would now relist at the market. Copper Block
  (market above break-even) sells after 6 h.
- New flips are sized to fit the inventory minus `FLIP_SPARE_SLOTS` (1), so cancelling one to relist always has room
  for the refund (1,400 Copper Ingot needed 23 slots with 15 free).
- `report_inventory`: when the inventory blocks a relist or a new flip, it names your items using the most slots (at
  most once an hour).

**AH (bz/ahflip.py, scripts/ahflip.py):**
- `pick_duration`: the shortest of 12/24/48 h that is >= 2x the expected time to sell (24 / sales a day), so an item
  that doesn't sell comes back for repricing sooner. Unknown rate: 48 h. Duration fee 100 (12 h) vs 1,200 (48 h).
  The listing fee is paid again per relist; earlier fees are sunk, so each relist is judged on its own fees.
- `list_floor` by hours held: cost + 2% net → break-even net at 48 h → 10% under cost net at 96 h
  (`price_for_net` finds the lowest list price for a net goal after that listing's fees and the 1% collection tax).
- After an expiry the price is also capped at what it resells for now (`resale`), not only target x 0.97^n.
- `report_stale`: a listing 12 h+ old with a cheaper one in front is reported once, with when it comes back.
- **Not built: cancelling a live listing early.** There's no recording of our own auction's view or its cancel button.
  The 13 current 48 h listings get repriced as they expire.

Tests: +2 trader (floor steps, Glass case), +4 AH (duration, aging floor, fresh relist price, stale report).
216/216 pass. Untested in-game.

**User actions suggested:** look at the Bazaar Flipper upgrade in /cs (+7 slots/level and lower tax in the planner's
model; cost unknown, the wikis are gone). Raise the AH cap (`ah 60m`; ~76m in coins). Clear inventory space.

## 2026-12-16 22:40: re-buys survive an AH snipe (fixes the half-done Rejuvenate V chain)

At 19:47-19:48 the trader cancelled three outbid buys to relist them (Rejuvenate II for the Rejuvenate V anvil chain,
Fuming Potato Book, Umber Key). An AH snipe took over (`SnipeNow` at a safe point) before step 3 re-placed them. The
re-buy list was a local variable in `cycle()`, so it was gone and none were re-placed. For the chain, `buy_started` was
cleared two cycles later. Then the group counted as "done" after 1 of 12 combines, leaving a stray Rejuvenate III and II.
- `ItemState.rebuy` (bz/trader.py, saved in trader_state.json): set when a relist cancels a buy. Step 3 now re-places
  every pending re-buy, from this cycle or an earlier one cut short. It's cleared only after the attempt, so a snipe
  inside `place_buy` keeps it too. It's kept on Hypixel's order cooldown, and skipped if a buy order for the item is
  already open (no doubles). Finish mode clears them.
- A craft group with a pending re-buy no longer ends as "done", and the planner treats the item as busy.
- Test: outbid -> cancelled -> snipe -> next cycle re-places exactly once (mutation-checked). 206/206 pass.
- Restart `\bzauto` to load it.

## 2026-12-16 22:10: log check: "random quits" were Hypixel reboots; Bazaar no longer left open between cycles

User: "stuck on the mining page for a while, sometimes randomly quits."

**Quits (21:02 and 21:33): Hypixel scheduled reboots.** The chat shows "[Important] This server will restart soon:
Scheduled Reboot", then 60 s of "You can't use this when the server is about to restart!" (so /bz failed:
"couldn't open the Bazaar"), then "Evacuating to Hub..." / "Evacuating to Your Island...". The evacuation **teleport**
arrives before the world event, so the watchdog raised "teleported 25.4 blocks" and stopped. At 21:02, in afk mode, it
also disconnected. The disconnect call blocked until a world loaded again (the user reconnected at 21:11), so it logged
"could NOT leave" and the alarm came 9 min late, but it had in fact left.
- `bzauto`: `note_server_chat` (called from `route_chat` and from ahshop's pump) remembers the restart warning. It
  matches system lines only, so a player typing the text doesn't count. For `REBOOT_WINDOW` (180 s) after it, a teleport or drift
  is treated as `ServerMoved` → `rejoin_skyblock` (which waits 8-14 s first and clears the flag), not an alarm.
- During the countdown `_trade_step` closes the menu and idles until moved, instead of failing to open /bz.

**"Stuck on Mining":** it wasn't hung. Each cycle ended on the Bazaar's front page (Bazaar ➜ Mining) and left it open
through the ~90 s wait. Anti-AFK fidgets also don't run while a menu is open. Also, since ~21:50 `PLAN` has been empty: nothing
passes the trader's filters (8 free order slots, 15 free inventory slots, `PLAN_MAX_SELL_HOURS` 1.5). The CLI's top
picks are a 9-ingredient Water Orb (needs 10 slots) and Revenant Viscera (36k flesh, doesn't fit).
Stale sells holding slots: Enchanted Glass @ 400k since 2026-12-15 23:12 (market 324k) and Copper Block @ 242k
(market 234k), both "below our floor; waiting". Copper Ingot sell can't be relisted (refund needs 23 slots, 15 free).
- `bzauto`: with /bz (cookie) it now closes the menu after each cycle, so idle anti-AFK runs and the screen isn't parked
  on Mining.

**Tests:** 13 sim tests failed when the whole suite ran together. They had been failing before this change and pass
alone: `test_farm_sim` installs its fake `minescript` first, and `test_bzauto_sim`'s `setdefault` kept that one (no purse
sidebar, no `EventType.WORLD`). The sim now fills in the missing attributes. 3 new reboot tests. **205/205 pass.**

**Next:** restart `\bzauto` to load this. Decide what to do with long-stale sells below cost (Glass), e.g. a max age
after which it sells at market or reports them.

## 2026-12-16 19:45: first in-game anvil test, and faster book placement

`\bzauto combine` worked first time:
- it read all three books correctly (Champion I, Rejuvenate II, 2x Rejuvenate I), so the Pyjinn book-id code works;
- it combined the pair, and Rejuvenate II was verified.

It was slow, though: in /av a click on an inventory book **picks it up onto the cursor**. The code waited 2.5 s for a
direct move before falling back to dropping the book in the slot, so each book took ~4 s. `anvil_put` now picks the book
up, waits for the pickup (up to 1.5 s, usually a tick), and drops it in the free slot after ANVIL_DROP_DELAY (0.12-0.3 s).
That is about 0.7 s a book. The fake /av now models the cursor, stable inventory slots, and claimed books one per slot.

## 2026-12-16 20:00: anvil book combines in bzauto (planned like crafts, multi-level chains)

User's goal (restated 2026-12-16): one `\bzauto` that does Bazaar flips, crafts, and **multi-level anvil recipes**,
plus AH snipes for really good deals. They said "take your time, make it super optimal".

**Recording findings** (`gui_record.txt` 19:15, Rejuvenate I + I by hand):
- `/av` menu: left book in slot 29, right in 33, result preview in 13, Combine Items in 22.
  After Combine, slot 22 becomes 'Anvil' / 'Claim the result item above!', and clicking 13 takes the book.
- **Combining books costs 0 Exp Levels.** "Apply Cost" is only for putting a book on gear, so XP is not a factor.
- "Combinable in Anvil" in lore only means "goes in an anvil" (Power scrolls and Thunder bottles have it too).
- No source lists anvil max levels: wiki.hypixel.net closed in July 2026, fandom returns 402, and the AH has no books.

**What was built:**
- `bazaar/bz/anvil.py`: combines as recipes (`2x ENCHANTMENT_X_N -> X_N+1`, `via: anvil`). A pair is trusted when:
  - it's at or below NEU's enchanting-table max (`constants/enchants.json`);
  - ultimates go up to V;
  - the output isn't more than 6x two inputs (drop-only levels trade at 10-1000x);
  - an unverified pair's inputs cost 5m or less (PROBE_MAX).
  The anvil's result overrides all of that: `anvil_learned.json` keeps ok / suspect / blocked. A missing preview is
  "suspect" (it could be lag) and a second miss blocks the pair. Slot-13 text such as "cannot" blocks at once.
  Rejuvenate II is seeded as ok (the user's hand test).
- `bzgui`: a one-enchant book's sb_id is now its Bazaar product (`ENCHANTMENT_REJUVENATE_2`, from the `enchantments`
  item data). Before this, held books were plain `ENCHANTED_BOOK`, which the trader couldn't match to its ledger.
  NEU's name aliases are mapped (dragon_tracer -> AIMING, turbo_cocoa -> TURBO_COCO, turbo_cacti -> TURBO_CACTUS).
- `bzauto`:
  - anvil recipes join the planner each cycle (`ANVIL = True`; needs the cookie).
  - `quick_craft` sends book outputs to `anvil_combine`. Chains work through the existing chain code.
  - `stack()` = 1 for books, and `chain_fit` uses the product's real stack size.
  - A blocked pair drops the craft group, so its books are sold.
  - New command `\bzauto combine [book]` combines one pair from the inventory as a live test, with no ledger changes.
- `engine`: `max_anvil_roi` = 5.0 (normal crafts are capped at 100%, which would have hidden real combines such as
  Rejuvenate III->IV at ~170%). Books count 1/64 of an inventory load, and `secs_per_anvil` is 3 s.
- `cli`: plan/grow/crafts include combines (`--no-anvil` leaves them out). Books are shown as "Rejuvenate III".
  `bazaar/anvil_scan.py` was removed; use `crafts --search enchantment`.
- Live plan at 62m with `--chains` picked **72x Rejuvenate II -> 36 III -> 18 IV -> 9 V** (~100% ROI, ~6.35m/day) as #3.
- Tests: 9 new (AnvilRulesTest, AnvilTest with a fake /av matching the recording), 64 in the sim; all suites pass.
  A mutation check confirmed the anvil tests catch a broken preview wait.
- Fixed in passing: ahshop's world-event check broke 5 AH tests (their fake EventType has no WORLD).

**Untested in-game (first run):**
1. Whether the Pyjinn book-id code works: `\bzauto combine` lists the books it sees.
2. Whether a plain click on an inventory book moves it into the anvil. There is a fallback for a cursor pickup, then shift-click.
3. What slot 13 shows for a refused pair.

## 2026-12-16 19:30: skyblock.bz research + first anvil-flip scan (no trading code yet)

**skyblock.bz ("Bazaar Meta", run by Coflnet):** a free site with tables for Flips, Crafts, NPC Flips, Reverse NPC,
Manipulation and Crash. The tables are rendered by JavaScript, so the formulas below were fitted from the home page cards:
- hourly volume = 7-day volume / 168
- flip coins/h = margin x min(instabuys/h, instasells/h), with no capital cap
- craft coins/h = (sell offer x (1 - tax) - craft cost) x min(instabuys/h, max production/h)
- NPC flips use a ~500M/day NPC-sell limit
- tax is 2.25%, which is Aura's rate. The mayor is currently **Cole**, and our claims show exactly 1.25% (6,608,514 / 6,692,166),
  so our tax is right.

Our planner already does more than the free site: it ranks by turnover under the capital cap, handles crafts, uses the NPC
floor and detects manipulation. **Possibly worth adding later:**
- Reverse NPC: buy from an NPC shop, sell on the Bazaar. This needs walking to NPCs.
- NPC-sell exits that respect the daily limit.
- Handling Aura's tax if Aura is ever elected (data.mayor_from_election only knows Derpy).

**Anvil flips (user wants these next, via `/av` with the Booster Cookie):** `bazaar/anvil_scan.py` lists 2x level N -> N+1 book
combines from live prices. 250 show a "profit", but the top ones are combines the anvil can't make (Sharpness/Looting/Power
6->7, Life Steal 4->5 and so on, at ROI of 1,000% or more). Those prices only exist because those levels come from drops.
Plausible combines have an ROI of about 10-400%: Ultimate Reiterate 4->5, Rejuvenate 2->3 (~17/h), Ultimate Wisdom 2->3,
Mana Vampire 5->6, Strong Mana 3->4, Ultimate Chimera 1->2.
**Still needed:**
1. Record the /av menu: slot layout, combine button and XP cost lore. The user does one combine by hand during `\bzauto record`.
2. The max combinable level for each enchant. Learn it from the anvil preview (no result = blacklist), plus an ROI sanity cap.
3. An XP model: read the player's level through the bzgui Pyjinn helper (`player.experienceLevel`), and price levels via
   Bazaar Experience Bottles (Grand/Titanic), which can be bought and thrown.
4. Multi-step chains (4x N -> N+2) using the craft-chain machinery.

## 2026-12-16 19:10: bzauto survives server moves (rejoins SkyBlock)

**Why it went AFK (17:24):** Hypixel sent the player from SkyBlock to the main lobby mid-claim (`Client disconnected with
reason: Transferred to another server`, with no warning in chat). Minescript kills any job without a "world" listener on a
world change, so bzauto (and its bzgui Pyjinn helper, job 2) died at once. AFK mode never ran, and the player stood
in the lobby until about 18:59 (Hypixel showed "You are AFK" at 17:29).

**Fix (user picked "rejoin and keep trading"):**
- `bzauto._trade` registers a world listener; the bzgui Pyjinn helper registers one too (inside a try), plus `Gui.revive()`.
- A world event sets `_SERVER["moved"]`; the next `pump()` (Trader or ahshop.Shop, since the queue is shared) raises
  `ServerMoved` (a BaseException, so `except Exception` in a cycle can't swallow it). It is checked before `watch()`, so the
  move isn't a "teleport" alarm. A cycle error caused by the move is turned into ServerMoved quietly.
- `rejoin_skyblock()`: waits for the new world. If the sidebar isn't SKYBLOCK or has no Purse line, it runs `/skyblock`
  (up to REJOIN_TRIES=4 attempts, REJOIN_WAIT=30 s each, with backoff). After that the watchdog starts fresh (forget_place,
  home_look), and the game log resumes in backlog mode, so fills from the gap count and lobby chat is ignored.
  If every attempt fails it raises Interrupt (alarm, and leaves the server in afk mode). Set `REJOIN = False` to alarm instead.
- Tests: 3 new RejoinTest cases in `bazaar/test_bzauto_sim.py`; all 54 pass.
- **Untested in-game:** that `add_event_listener` works inside `eval_pyjinn_script`, and that `/skyblock` from the main lobby
  lands somewhere `/bz` works (it needs the Booster Cookie, which this account has).

**Next (user request):** research https://www.skyblock.bz/ for profit ideas, then anvil flips via `/av` (enchant combining, XP cost).

## 2026-12-16 13:20: log review + profit dashboard
- 11:33-13:18 run (`run 40m ah 40m afk`): no alerts, no errors. Bazaar realised 49.73m (09:42) -> 62.94m (13:18) =
  +13.21m today. AH: 9 sales today, +8.30m realised; 6 listed (37.86m tied up, +17.25m expected at list prices).
  Snipes 11:26-13:14: Skeleton, Fish Affinity, T-Rex 19m -> 26m, Sheep, Grappleshot, Goldor's Boots, Gold Claws,
  Cropie Boots; 4 missed (already sold).
- New fixes seen working: Flip Order retry (Enchanted Copper Block, Golden Tooth flipped 1 s after the 2nd click),
  WRITE-OFF of Whale Bait / Power Dragon Shard / Moondew at 12:19, White Gifts back from the stash.
- Tweaks: Flip Order retry after 3.5 s (not 8: the first click is just ignored); the missing "Claim Your Listings
  Only" button (shown only sometimes) is now a log line, the per-auction collect fallback works.
- Profit dashboard (claude.ai artifact "Flipping profit, 16 Dec"): data from trader.log + ah_flips.json made by a
  script kept with the data files (profit_data.py in meta).

## 2026-12-16 11:25: Flip Order retry fix
- "Couldn't parse that price": the Plasma flip's first click waited SCREEN_TIMEOUT (6 s, click's nav wait) + 4 s,
  then the retry click went in as the slow sign arrived; the trader paused (a key press) and leave() closed the
  stray sign blank. Now Flip Order is clicked with wait=False, the sign gets 8 s, and the retry only clicks if the
  "Order options" menu is still showing. No harm was done: no order was made, Plasma flipped on the next cycle.
- Undead Essence itself flipped at once (6,187 at 11:18:06). Hypixel's "Order Flipped! ... -42,288 expected profit"
  on Enchanted Copper Ingot counts the whole order's cost against only the 1,161 not yet claimed: not a loss.

## 2026-12-16 11:40: full log review
- Ghost ledger stock (~4.5m of the cap blocked: White Gift 685, Whale Bait 240, Moondew 1, Power Dragon Shard 1, ...):
  - Cancelling a 1,389 White Gift sell offer refunded more than the inventory could hold: 685 went to the stash
    ("You have 744 materials stashed away"). Now a SELL cancel/relist is kept unless the inventory has room for
    the refund, and when ledger stock is missing and Hypixel has said items are stashed, the trader runs
    /pickupstash (>= 6 free slots, at most every 5 min).
  - "There was an error cancelling your order! Please try again later!" (22:42 and 22:47 on 12-15) was booked as
    cancelled (Whale Bait). cancel() now waits for "Cancelled! Refunded" or the error in chat; on the error the order
    stays. Sim test.
  - Moondew: the player instasold it ("Sold 1x Moondew", 21:46 12-15). Stock missing for 45 min (after a stash
    pickup, or with no stash notice) is written off the ledger (WRITE-OFF in trader.log).
- Flip Order: 5 of 30 got no price sign (fallback claimed + listed normally). Now clicks Flip Order once more.
- leave() waited 3 s on "no screen" 168 times (~8 min today): returns at once when no menu is open.
- ahshop.collect waits while the auction view's button says "Loading..." (the 'no Collect button' cases).
- Holding under the floor (fine, by design): Enchanted Glass 6 @ 366.8k (market 356k, 14 h), Enchanted Sponge 127.

## 2026-12-16 11:15: AFK-mode crash, camera false alarms, AH claiming
- Both AFK-mode stops (10:36, 11:04) were false alarms AND crashed the game (crash-reports 10.36.46 / 11.04.55: NPE
  GameRenderer.renderItemInHand, gameMode null). Pyjinn calls from Python run on the render thread mid-frame, so
  disconnectFromWorld ran inside a frame (execute() runs at once on the same thread). Now
  mc.schedule(Runnable(...)) queues it for the next tick; no direct fallback.
- "camera moved 22/50 degrees by someone else": curve_turn's overshoot pause calls Trader.sleep -> pump -> watch
  while expect_rot is still the pre-turn rotation. Never hit before because anti-AFK turns were < 20 deg (the
  overshoot only happens over 20). Now turn_to sets self.turning and watch skips the camera check meanwhile; a camera
  change while the mouse is moving counts as you (pause), not an alarm.
- AH collecting: per-auction /viewauction failed with "This auction wasn't found!" (Heroic Piglin Sword: not live,
  never in auctions_ended while we polled) and retried forever, holding the ledger slot. claim_all now opens
  /ah -> Manage Auctions, matches each ledger listing by uuid (else id + name), clicks "Claim Your Listings Only"
  (slot 20; not "Claim All", which takes co-op partners' too) when any is Sold/Expired, then: back in the inventory =
  expired (relist), else sold. A listing missing from the menu was claimed elsewhere = sold. Still-running ones wait.
- Essence: the user thought it can't be flipped; it can (Undead Essence sold 3,907 for 1.76m, claimed to storage).
- Test isolation (old): test_ahflip/test_ahshop before test_bzauto_sim in one run gives 9 errors; each suite alone
  passes. Run suites one at a time.

## 2026-12-16 11:00: never sell the user's own items
- Checked: ahflip only lists ledger items (ones it bought), matched by the item's uuid; bzauto only sells ledger
  lots and SELL_ONLY_TRACKED skips an item when the inventory holds more of it than the trader bought.
- Closed a gap: find_held's no-uuid fallback (match by SkyBlock id) now skips any inventory item that has its own
  uuid, so a uuid-less ledger entry can never pick up e.g. the user's Terminator. Test added.

## 2026-12-16 10:55: random anti-AFK, AFK mode leaves the server
- Logs after the pricing restart: Piglin Sword collected (the missed-collect fix) and listed at 6.90m; new snipes
  Necromancer Lord Chestplate 8.0m -> listed 9.80m and an Armadillo pet -> 3.50m. Bazaar realised 52.89m.
- Anti-AFK (Trader.fidget): was always "glance 4-14 deg left/right, then back". Now every 6-40 s one random move:
  look somewhere new (random walk, kept within 55 deg of where it first faced, pitch -35..50), a glance away and
  elsewhere, look at a nearby player's head, 2-4 small fidgets, 1-3 sneak taps, a jump, or a tiny step and back;
  sometimes nothing. test_fidget.py checks it stays near home, varies, and releases every key.
- `\bzauto run <cap> ... afk`: when the watchdog raises Interrupt (DM, staff tag, alert words, teleport, drift,
  camera/hotbar changed, a menu it didn't open) it calls gui.disconnect() before the alarm: bzgui's Pyjinn runs
  Minecraft.disconnectFromWorld(ClientLevel.DEFAULT_QUIT_MESSAGE) on the game thread (what PauseScreen's
  Disconnect does in the 26.4 jar, checked with javap), then directly if that didn't work. Not tested in game.

## 2026-12-16 10:40: AH pricing review
- Listing price = the target judged at buy time (cost + flip profit + fees), not a fresh re-price. A competitor up to
  FOLLOW_GAP (10%) under it is undercut; a cheaper one-off is ignored (it sells first). Expiry: x0.97 each, >= floor.
- Valuation (resale, judge, snipes): History.stats takes prices from the last 24 h when it has MIN_SALES of them;
  value = min(median, 1.35 x p25) so a key that sells at very different prices (Adaptive Belt*5: 1.5m and 4m)
  is valued at the low end (2.03m: the 2.0m belt buy would now be refused, it sold for +48k); snipes on plain keys
  (no stars/recomb) are also capped at Coflnet's median when Coflnet has >= 0.3 sales a day.
- Upgrades (user asked: add a cheap enchant/upgrade before reselling?): checked recombs on the 4 keys with sales both
  ways: all lose 2.9-9m (recomb 11.9m). Hot potato books and enchants aren't in the keys (BORING), so the data
  can't price them yet; applying them would also need anvil automation. Not built.

## 2026-12-16 10:15: first real snipes
- 09:39-10:10 with `ah 15m`: 5 snipes bought (Heroic Piglin Sword 5.98m, Adaptive Belt 2.0m, Diver's Shirt 1.31m,
  Shadow Assassin Helmet 2.45m; 1 missed: "already sold to someone else"), all listed by the bot. Bazaar side: +2.18m.
- Bug: target_for priced against the listing it had just bought (still in the market until the next API update),
  so everything was listed at the floor (cost + 2%): the Belt (target 2.89m) sold at 2.09m for +48k; the Diver's Shirt
  is at 1.37m (target 2.28m) and the SA Helmet at 2.56m (target 3.79m). Fixed: exclude it["bought_auction"]. Test.
- Bug: the Piglin Sword's collect ran 1 s after buying, with no Collect button yet; never retried. Now collect()
  looks up to 3 times, and sell_all first collects "bought" items that never reached the inventory (collect_missing).

## 2026-12-16 09:40: AH listing menus recorded
- The user recorded a full listing (gui_record.txt 09:33-09:35): "Co-op Auction House" -> slot 15 "Manage Auctions"
  ("Auctions Management" + "Loading..." while it loads; "Create Auction" when nothing is listed) -> "Manage Auctions"
  (co-op partners' auctions too; Claim All 21, Create Auction 24) -> "Create BIN Auction" (BIN is the default;
  item slot 13 "AUCTION FOR ITEM:"; 29 "Create BIN Auction"; 31 "Item price: 1,500,000 coins"; 33 "Duration: 2 Days";
  48 "Switch to Auction") -> price sign ("Couldn't read this number!" on a bad entry) -> "Auction Duration"
  (10-14: 1 Hour ... 2 Days, 16 Custom Duration) -> "Confirm BIN Auction" (11 "Confirm BIN Auction", 15 Cancel)
  -> chat "BIN Auction started for <item>!" and the screen becomes the new auction's "BIN Auction View".
  Fees seen: 1% + 1,200 for 2 days. ahflip's flow matches; the test fake AH now uses these exact menus.
- The Tater Helmet (sniped 779k) was listed by hand at 1.5m; marked listed in the ledger.

## 2026-12-16 00:00: \farm rows mode for /desk presets; visitors instant-buy fix
- Visitors: the Bazaar instant buy stalled after "Custom Amount" (clicked without waiting for the menu to switch to the
  sign). Now waits like bzauto's buy orders, logs each screen to farming/visitors.log, one /gfs try. Untested in game.
- Garden: the user pasted the Potato preset on plots (Desk pastes bought via Bazaar print no "Started pasting" line;
  pasting Super Flat over them wiped several, ~365k of potatoes). No Agronomy Sack yet.
- `\farm probe` (lines through you) and `\farm probe map` (193x193 top-down map at crop height ->
  farming/probe_map.txt, git-ignored). The Potato preset on Plot 1: crop columns x -45..44, rows run north-south
  z -143..-50, a divider every 9th column (x -41, -32, ... 40: water at farmland level, top slab / planks / stairs on
  top), plot borders at z -144 / -49 with gaps.
- `\farm setup potato right rows`: rows mode. Lane end = no crop 0.8 and 1.8 blocks ahead (one gap is fine) or stuck;
  step = walk to the next crop column (`next_row`), jumping (attack released) if a solid block is in between, then
  correct an overshoot backwards. Pure helpers tested in bazaar/test_farm_rows.py (6). Untested in game.
- `\farm auto [crop] [solo|run <cap>]`: scans the plot you're on (getblocklist, 9 heights); `plan_field` finds the
  rows; start = the corner nearest you, end after N lanes, yaw across the rows, pitch 70, hoe slot from the hotbar,
  step rows. Saves farm.json and starts. `go_to_start` flies over (watchdog in hunting mode), lands and sneaks onto the
  column centre. It runs at the start of a run, and when /warp garden lands within 2 plots of the start (so no
  /setspawn is needed). Tests: test_farm_rows (11).
- Flight: fly() tapped jump through self.sleep (pump + watchdog, slow), so the double tap missed the 7-tick window
  ("can't fly to the farm start"). Now plain time.sleep, 60-90 ms per press/release.
- The watchdog's "N blocks from the farm" fired while taking off after /warp garden landed at the barn (hunting mode was
  set only after fly()). Fixed. In rows mode a rewarp within 2 plots of the start now flies back instead of warping.
- The user judged farming less profitable than Bazaar/AH flipping. Added AH snipes to bzauto:
  `\bzauto run 40m ah 15m`. `ahflip.Sniper` runs between cycles every 150-240 s: refresh, claim, sell, then buy at most
  1 flip with ROI >= 15%, profit >= 500k, >= 2 sales/day, within the AH cap. Any error turns snipes off for the run
  (trading carries on); END raises bzauto.Stop. Tests: 3 in test_ahflip. The AH listing menus are still untested in game.
- Crash: go_to_start -> fly_to_point -> aim_step used self.turn_rate, which only hunt() set (AttributeError on every
  fly back). It's now set in __init__. New sims in test_farm_sim: GoToStartTest (fly over, land, walk onto the start;
  rewarp without a warp) and RowsSimTest (a preset with a beam: every column farmed, no beam bumps, each lane ends on
  its last crop, laps). Lanes stopped ~1.5 blocks short in the sim, so back_into_lane now sneaks on to the last crop (or
  back if it slid past). AUTO_PITCH is 78 (at 70 the crosshair could reach the next column).
- User: leave farming for now; snipe hard on really good AH deals, interrupting the Bazaar trader.
  - bz/ahflip.py `judge_snipe`: backed valuation (history >= MIN_SALES or Coflnet >= 0.3/day); min sales/day by
    price (<5m: 2, <50m: 1, else 0.3); ROI >= min(25%, 8% + 15%/sqrt(sales/day)), cut by a quarter (floor 10%) from
    5m profit; profit >= 750k; profit per day held (1/sales a day + 6 h) >= 1m. Ranked by profit per day held.
  - `SnipeFeed` thread: waits for each AH update (polls page 0 from 55 s after the last), fetches all pages with
    8 threads, judges each NEW listing as its page arrives, queues deals, then swaps in the rebuilt market (Market
    now builds new dicts and swaps them, so threads never see it half built). The first read only learns the market.
    hist.update every 2 min. CLI: `python -m bz.ahflip snipes [--budget]` prints deals live (first live run: Plasma
    Nucleus 30m -> 37m, 133/day, within 5 min).
  - scripts/ahflip.py `Sniper`: owns the feed; `hot()` -> bzauto `Trader.safe_point()` (start of open_manage /
    open_product and every idle tick; never mid-order, never while you're using the game) raises SnipeNow; `_trade`
    closes the menu and calls `snipe_now()`: up to 2 deals, best first, skip if found > 90 s ago or over budget,
    faster clicks (0.12-0.28 s), then lists them. `step()` every 150-240 s: sync, claim, sell. Errors turn sniping off
    for the run. bzauto `_trade` loop split into `_trade_step`.
  - Tests: test_ahflip 23 (judging, feed with a fake API, sniper, safe point).
- First live snipes (23:00-23:02) found 4 deals within ~3 s of the API (Molten Necklace, Final Destination Leggings,
  InfiniPot, ...) but bought none. Bugs fixed:
  - A sold auction's view shows a Collect button; Shop.buy took that as "already yours", and the snipe was booked
    (phantom Molten Necklace and InfiniPot in the ledger: removed by hand). Snipes now pass
    ours_if_collectable=False, which raises "already sold to someone else".
  - open_view accepted the previous auction's still-open view (the FD Leggings check read the Molten Necklace view).
    It now closes the open screen first.
  - list_item: every container index was already in `before` (empty slots are listed too), so "item placed" never
    matched; and an interrupted listing leaves the item in the Create Auction slot ("You already have an item in
    the auction slot!"). Now it checks for the item in the menu, and lists from the slot if it's already there.
  - The co-op AH menu: "Co-op Auction House" with an "Auctions Management" button (lore "Loading..." at first).

## 2026-12-15 23:00: AH flipping (first version): bz/ahflip.py + \ahflip
- **Data:** auctions_ended has ~150 sales/min (nearly all BIN) with price and item_bytes, about 200k a day.
  Moulberry's feeds (lowestbin, auction_averages) are down (HTTP 525). Coflnet `/api/item/price/{TAG}?Rarity=&PetLevel=`
  returns median/volume per day and works without a key: used as a second opinion. Decoding all ~42k BIN listings
  takes ~2 s and the full page fetch ~15 s.
- **bazaar/bz/ahflip.py:** `item_key` (id + stars + recomb; pets type;tier;level band[;held][;candy]; books single
  enchant). "Dirty" = any ExtraAttribute outside BORING (gems, runes, attributes, skins, dyes, scrolls...), stacks >1,
  ultimate enchants on gear; ~79% of BINs are clean. Fees: 1/2/2.5% list (10m/100m), duration 20/45/100/350/1200 for
  1/6/12/24/48 h (from memory), 1% tax over 1m (capped to keep 1m). `History` = .cache/ah_sales.jsonl (3 days, clean
  BIN sales by key; also our own sales by item uuid). `Market` = clean BINs by key. `resale` = next listing -0.2%,
  capped at our median (>= 6 sales) else at Coflnet's median (volume >= 1/day), else "thin" (hidden by default;
  `--thin`). `find_flips` ranks by ROI per hour held (24/sales per day). Ledger in bazaar/ah_flips.json (git-ignored).
  CLI: collect / scan / item / status.
- **scripts/ahflip.py:** scan/buy/sell/claim/status/run. Buy = ahshop.Shop.buy (item id + price checked). Sell =
  /ah → Create Auction (or Manage Auctions → Create Auction) → Switch to BIN if needed → click the item in the
  inventory (bzgui Screen.size + inv_slot) → Item Price sign → read the price back → Duration "2 Days" → Create BIN
  Auction → Confirm → "BIN Auction started" → check the item left the inventory. Our live auctions are matched by
  auctioneer = our uuid and item uuid. Claim = /viewauction → Collect Auction; if the item comes back it expired and is
  relisted at 97% per expiry (never under cost +2% net). Run loop: refresh, claim, sell, buy up to 2 "ok" flips with
  ROI >= 10%, profit >= 200k, >= 3 sales/day, within cap - tied up and purse, 14 auction slots.
- **bzgui:** Screen.size (container slots before the inventory) + Screen.inv_slot(i); Slot.uuid (custom_data uuid).
  Backwards compatible.
- **First live scan (history ~10 min):** Mercenary Helmet 100k→300k, Starred Adaptive Boots 300k→898k, Starlight
  Leggings 100k→300k, Megalodon L64 Epic 1.35m→1.8m (all backed by Coflnet volume 5-8/day).
- **Untested in game:** every create-auction menu name, the duration names, "BIN Auction started", whether Collect
  Auction appears for the seller. The collector was started in the background this session. It must keep running for
  our own history: `python -m bz.ahflip collect`.
- Tests: bazaar/test_ahflip.py (9: keys, fees, backed flip capped at median, thin hidden, median guard, own listings
  ignored, ledger, listing through a fake Create BIN Auction menu, floor, claim sold/expired). All suites OK.
- Next: verify menus in game; AH flipping inside \farm's handoff (like bzauto); a faster snipe mode (poll page 0's
  lastUpdated and fetch only on change); smarter keys (enchants, gem slots) to cover more items.

## 2026-12-15 22:10: \visitors (Garden visitors) + \farm calls it
- **scripts/visitors.py** (new). It finds visitors as an NPC body (minecraft:player) under a "CLICK" armour stand, with
  the name from the tag next to it. It walks there (curve_turn, forward held, hops when stuck), aims and checks
  player_get_targeted_entity, then right clicks. `parse_offer` reads the Accept Offer lore ("Items Required:" lines
  "Name xN"; "Rewards:" lines "+N Garden Experience / Farming XP / Brass|Copper / Bits", anything else = rare drop).
  Rule: accept if cost (qty x Bazaar ask) <= MAX_COST 500k and cost - value <= MAX_LOSS 150k, with value = Garden XP x 1,500
  (below Garden 15) + Brass x 2,000. Then /gfs (id, then name) and, for any shortfall, a Bazaar instant buy through
  bzauto's open_product → Buy Instantly → Custom Amount sign (price guard 1.15x the ask). Then it reopens and accepts.
  REFUSE_BAD False leaves bad offers waiting. The tab list (Pyjinn: getListedOnlinePlayers display names,
  "Visitors: (N)") says whether anyone is waiting. `\visitors [nobuy|look]` standalone (takes the bzauto lock).
- **farm.py**: VISITORS / VISIT_EVERY_MIN (20,35) / VISIT_FIRST_MIN (3,8). After a segment, `visit()` skips if the
  tab list says 0, else it serves and then `rewarp("visitors")` (expect cleared first so verify_rot doesn't trip). Errors
  turn visitors off for the run, like pest hunting.
- Research (wiki Garden_Visitors, 2026-12-08): 5 max queue (Max Occupancy upgrades to 10), 15 min base interval; visitors
  stay until handled; Garden XP base by Garden level 2,3,3,4,5,6,8,10,12,15 x rarity 1/2/5; no menu text on the wiki.
- **Untested in game:** `/tptoplot barn`, the Accept Offer / Refuse Offer names and lore format, the tab line, the Bazaar
  instant-buy custom amount flow (after the sign there may be a confirm screen: it clicks a slot naming the amount
  with "click to buy"). Try `\visitors look` first.
- Tests: bazaar/test_visitors.py (6: offer/tab parsing, a serve from sacks on a fake barn, too expensive → left,
  short without buying → nothing clicked). test_farm_sim sets farm.VISITORS = False. The camera test is now seeded:
  ~1 in 20 runs failed because the fake camera turn landed mid-warp, where it's ignored on purpose.
  Note: running bzauto_sim in the same process as farm_sim gives 9 errors, also before this change (separate runs are OK).

## 2026-12-15 21:30: \ahshop (Auction House gear buyer) + bz/ah.py
- **bazaar/bz/ah.py** (new, read-only): fetches every active auction (public API, 8 threads, cached 60 s in
  .cache/auctions.json) and decodes each item's NBT (`decode_item`: id, modifier, rarity_upgrades, enchantments,
  petInfo). `Model.ff()` = base FF (Hypixel items API, gaps filled from NEU lore: the API lacks FF on Tater armour and
  InfiniVacuum) + reforge FF at the listing's rarity (NEU reforgestones/reforges) + Pesterminator 2/level on armour +
  Farming level on Farmer/Rancher's Boots + pet FF interpolated over levels 1-100 (+ Elephant Trunk Efficiency,
  + Green Bandana 4/Garden level). Also prices a "buy clean + apply a reforge stone yourself" variant (Bazaar ask +
  blacksmith cost). `shop()` gives the top N per slot; `plan(picks, budget)` is greedy by extra FF per extra coin, one
  item per slot (skips the bandana slot when the pet already holds one). CLI: `python -m bz.ah [--plan 10m] [--all]`.
  This fetch/decode half is generic: it's the start for **AH flipping** (user's idea, later).
- **scripts/ahshop.py** (new): `\ahshop` list / all / plan <budget> / buy <n...>|plan / claim. The buyer opens
  `/viewauction <uuid>` and checks that the item's custom_data id matches and that the button price (and the Confirm
  Purchase price) is at most the ranked price x `max`. Then it clicks Buy Item Right Now → Confirm, waits for "You purchased",
  reopens the auction and clicks Collect Auction. It shares bzauto's lock, END stops it, and it uses log-normal click waits.
  It logs to bazaar/ahshop.log (screen dumps when a step doesn't match).
- **Untested in game:** the menu/button names (BIN Auction View, Buy Item Right Now, Confirm Purchase, Confirm, Collect
  Auction) come from memory and the wiki mock-up; whether a bought item needs collecting; the purchase chat text.
  Try `\ahshop buy N` on something cheap first (a Green Bandana).
- Live result at Farming 17 / Garden 4 (10m budget): Mooshroom L81 + bandana 7.7m, Sprout Chestplate 0.6m, Squeaky
  Peony Belt 0.4m, Squeaky Peony Bracelet 0.3m = +134 FF for 9m (~24 h payback). docs/farming.md and README updated.
- Tests: bazaar/test_ahshop.py (9: NBT decode, FF model, DIY reforge, planner, buy flow against a fake AH: buys and
  collects, price went up, wrong item, can't afford). All suites OK (farm 16, bzauto 50, trader 13, analyser 38, ahshop 9).

## 2026-12-15 20:40: \farm pest hunting + exact shopping list
- Pests (NEU mobs/pest_*.json) are invisible ArmorStands wearing a `<NAME>_CREATURE` head. Vacuums: hold right
  click, 100-400 dmg/s to "nearby" pests (range not stated; VACUUM_RANGE = 5 is a guess). Plots are 96 wide, centred
  on multiples of 96.
- farm.py: an embedded Pyjinn `Probe` (flight/mayfly/onGround; armour stands with head custom_data id, head name,
  custom name). `is_pest()`: head id ends with _CREATURE = body; pest symbol or pest name in the name = tag (merged with
  a body within 2.5 blocks). At PEST_KILL_AT=3 scoreboard pests, if a *VACUUM* is in the hotbar, the segment ends
  ("pests") and hunt() runs: select the vacuum, fly (double-tap jump, checked via the probe), climb 4 above the farm
  start, chase the nearest pest (aim_step follows it at 140-260 deg/s, flies with forward/jump/sneak, holds use within
  range, climbs 3 if no progress in 2.5 s; 25 s per pest, 150 s per hunt, looks again from above the plot middle),
  then select the hoe, rewarp, and land() (fly off, wait for ground). The watchdog stays on while hunting (teleport
  limit x2, radius 3 plots). Hunt errors turn hunting off for the run instead of stopping the farm.
  `\farm pests` = diagnostic (scoreboard count, flight state, every armour stand nearby to farming/farm.log).
- Tests: test_farm_sim now 16 (the fake world has flight by double-tap, killable pests and a scoreboard pest count):
  full hunt of 3 pests then farming on; no vacuum = no hunt; can't fly = back off 30 min; pest recognition.
  All 117 tests pass.
- docs/farming.md section 3 is now an exact shopping list. Found: the Personal Farming Compactor 4000 is crafted
  from 6 Enchanted Carrot (Carrot IV); the Agronomy Sack chain is Beginner (8 Wheat + Leather, Wheat II) -> Small
  (8 Ench Wheat, V) -> Medium (256, VIII) -> Large (512, X); the Large Enchanted sack needs Wheat XI. Decision: Rabbit
  pet until Farming 30 (levels are the bottleneck), Mooshroom at 30; Turbo/FFD/Harvesting VI go on the Gauss, not
  the starter hoe.

## 2026-12-15 20:05: \farm built (Garden macro + bzauto handoff), gear plan
- `scripts/farm.py` (the old row walker is in archive/farm_old.py). `\farm setup <crop> [left|right] [step N|drop]` at
  the first lane start, `\farm end` at the last lane end, `\farm solo` (farm only), `\farm run <cap> [slots N] [fixed]
  [hours H]` (farm + trade). It holds left click and strafes. At a lane end (no movement for 0.35 s) it turns round,
  either after walking N blocks forward or after dropping into the next lane. Near the saved end it runs
  `/warp garden` (Garden spawn must be on the start). It's "lost" after 8 min with no lap, and stops after 3 of those.
  Every 4-8 min, or after 2.5 min if an order filled, it runs one Trader.cycle() with the shared EventQueue and a fresh
  watchdog anchor. Breaks every 50-100 farming min for 3-10 min (the trader idles and keeps trading).
- Watchdog -> bzauto.alarm: camera turned by someone else (also checked before each of its own turns), XZ jump > 3
  blocks, too far from the farm, held slot changed, a menu opened, no "Garden"/"Plot" on the scoreboard for 10 s, DMs
  or staff in chat. Your keys, mouse, chat or Esc pause it and it restarts from the farm start. It warns at 4+ pests.
- Selling: before each cycle `/gfs <id> <n>` (falls back to the display name) pulls the crop's enchanted forms from
  the sacks. Capped at 16 stacks, 5m and 1 h of the item's insta-buy flow. Booked with ledger.bought at the instant-sell
  price, so trader "realised" counts only the offer's extra. Skipped while the ledger holds or lists that item
  (one offer at a time; the sack is the buffer).
- bzauto: `curve_turn()` is now module level (Trader.turn_to wraps it); `Trader.no_trade` (the farm adds every
  crop id: never flipped or crafted); `committed()` leaves no_trade stock out of the cap. **COMPACTOR = ()**: the NEU
  repo says the Personal Compactor 4000 is legacy and "no longer compacts materials" (/reclaim -> 6 skill compactors;
  the new ones only compact items in sacks). If raw Ender Pearls really still compact in your inventory, put
  ENCHANTED_ENDER_PEARL back.
- Tests: bazaar/test_farm_sim.py (12). A fake player walks drop/step farms on a fake clock: laps + rewarps,
  watchdog cases, END, user pause, pull_stock limits and booking, cap exclusion. All 113 pass.
- Facts gathered (docs/farming.md): Garden 4 (360 XP) -> carrot/potato unlocked; crop unlocks by Garden level; the
  currency is now "Brass"; the Advanced Gardening Hoe (25 Brass) has Replenish; specialised tools are 250 Brass,
  Mk II at tool lvl 15, Mk III at 30; armour gates Tater 20 / Cropie 30 / Squash 35 / Fermento 40 / Helianthus 50;
  Agronomy Sack 2,240/6,720/20,160 per item; pests from Garden 5 (FF penalty from 4 pests). AH 19:50: Mooshroom L100
  Leg ~10m, Elephant L100 Leg 18m / Mythic 50m, Farmer Boots 0.54m, Rancher's 2.05m, Sprout ~0.6m a piece, Cropie
  3.5-5.8m a piece, Farming Compactor 4000 0.1m.
- NOT tested in-game yet. First run: `\farm solo` for one lap, check the /gfs chat lines in farming/farm.log.
  The deployed bzauto (COMPACTOR, no_trade) takes effect when the running trader restarts.

## 2026-12-15 19:45: money-method analysis (no code changes)
- Profile Kiwi (API, 19:40): Combat 36, Mining 35, Enchanting 36, Taming 34, Farming 17, Fishing 10, Foraging 14,
  Cata ~7.6m XP. Slayers Z7/S6/W7/E7. Gear: Necron's armor, Reaper Scythe, Wand of Atonement, Mythic Enderman pet.
  HOTM never started (0 XP, 2.9k mithril powder, Gemstone collection 0). Garden untouched (360 XP, 1 plot, wheat only).
  cookie_buff is now true, so `/bz` works anywhere (bzauto already uses it when the flag is set).
- Crop prices are pinned at the NPC floor (Ench Carrot 234 on the Bazaar vs 240 NPC; Ench Potato/Wart/Sugar the same):
  stable, and demand is unlimited. Value per broken block at x1 fortune: carrot/potato ~4.5, wheat+seeds ~4,
  wart ~3.75, mushroom ~3.5, cane/pumpkin/cactus/cocoa ~3, melon ~2.5. At ~60k blocks/h (20 bps less turns), crops
  alone: ~1.1m/h at 300 fortune, ~2.2m/h at 700, ~3.5m/h at 1200, ~4.9m/h at 1700. Pests, rare crop drops and Jacob
  tickets come on top (estimated, not measured).
- Verdict: a Garden crop macro (carrot/potato/wart/wheat share one S-lane layout) that hands over to bzauto for a
  Bazaar cycle every few minutes via `/bz`, so the two incomes add up. Gem mining ruled out for now (HOTM 0 = weeks
  of powder, plus ~100m+ gear, plus the hardest movement code). Voidgloom is second choice (gear fits, but beacons,
  hits phase and skulls make it the most fragile bot). Fishing at level 10 earns little.

## 2026-12-15 19:27: ghost stock cleared
- Trader stopped (pid gone, stale trader.lock is handled by take_lock's pid check). Cleared the ghost stock at cost:
  11 Voracious Spider / 1 Zombie Soldier / 1 Fly / 1 Tank Zombie shards, 1 Extremely Real Shuriken, 6 Rusty Coin,
  128 Cobblestone. Ledger.sold() takes tax off, so realised was put back to 29,748,234 (up from 24.82m at 18:30).
  Backup: scratchpad/trader_state.backup2.json. Restart: `\bzauto run 40m`.

## 2026-12-15 19:25: craft ingredients jump penny wars; order-slot override
- The Box of Whale Bait craft sat ~30 min: the Glistening Scale buy (23 rival orders at the top) was outbid by 0.1 six
  times in an hour, hit the 6 relists/hour limit, and a 905k Hydra Heart plus an Enchanted Raw Cod waited idle. An outbid
  craft INGREDIENT now relists with the crowded-book jump (10% of spread, capped at 0.75% of price; kept only if the
  ingredient still clears min margin), not +0.1. Flips keep +0.1 on relists. Test added (101 pass).
- User says they have more order slots now. The Hypixel profile API shows no Bazaar Flipper upgrade yet (only
  coins_allowance, island_size, minion_slots; nothing upgrading), so unlocks.json stays at 0. New arg:
  `\bzauto run 40m slots 21`. If Hypixel answers "too many orders" with >= 14 open, slots_max drops to that count.
- `\bzauto inv` at 18:59 showed nothing truly stuck: the 10 sand stacks were mid-relist (back on offer at 19:00).
  Ghost ledger stock not in the inventory: 4 shard types, 6 Rusty Coin, 1 Shuriken, 128 Cobblestone (~410k at cost).
  Clear at the next stop.

## 2026-12-15 19:00: quicker menus, inventory diagnosis
- Pacing: every menu wait is now a random (log-normal) amount in a named range, scaled by `MENU_SPEED` (1.0).
  CLICK_DELAY 0.35-0.8 -> 0.2-0.5; HESITATE 3% 1.2-4 s -> 2% 0.8-2.5 s. These fixed waits became ranges:
  AFTER_CONFIRM 0.45-0.9 (was 1.0), AFTER_CANCEL 0.4-0.8 (0.8), AFTER_CLOSE 0.15-0.35 (0.3), AFTER_CLAIM 0.3-0.6
  (0.6-0.9), REREAD 0.5-0.9 (1.0), CRAFT_CLICK 0.2-0.45 (0.35-0.7). Planner secs_per_click 1.1 -> 0.75.
  Most of an order's ~20 s is server round trips and the NPC reopen after each confirm (no Booster Cookie), not these waits.
- "Hydra Heart in my hand for 10+ min": by design. It's an ingredient of a Box of Whale Bait craft (Ench Raw Cod +
  Hydra Heart held, the Glistening Scale buy is outbid and waiting for the relist cooldown).
- Stuck stock: the ledger holds leftovers that the listing step skipped SILENTLY (128 Cobblestone, 6 Rusty Coin, 1 Extremely
  Real Shuriken, 1 Fly Shard, 1 Tank Zombie Shard, 11 Voracious Spider Shard, ...). Now it logs "not listing X: <why>"
  once per reason. New `\bzauto inv` writes how every inventory slot maps (id, product, ledger) plus ledger stock it can't
  find, to trader.log. Waiting on the user to run it.

## 2026-12-15 18:30: ledger cleanup
- The user sold the 320 Enchanted Ender Pearls and the Flawless Ruby Gemstone by hand. With the trader stopped, the pearls
  were booked as sold at cost (realised unchanged at 24.82m). The ruby had no ledger stock. Backup of the state file
  is in the session scratchpad. Restart: `\bzauto run 40m`.

## 2026-12-15 18:25: live check of the 18:22 run (latest code) + gem name fix
- 18:22 run (cap 40m, compounding) is on the compactor build: 3 clean cycles, no errors, no skipped items planned.
- BUG: the 16:16 buy order "1x Flawless Ruby Gemstone @ 2,200,000.7" shows in the order list as "î€? Flawless Ruby
  Gemstone" (an icon whose last UTF-8 byte has no cp1252 character arrives as a literal "?"). The name maps to no product,
  so it was never managed (no relist or cancel, and not counted in the cap), and the ledger reset its buy_started after 2
  cycles. Fix: bzgui `_BROKEN_ICON` strips it; test CleanNameTest. 100 tests pass. Needs a restart. The ruby order also
  needs re-adopting (FLAWLESS_RUBY_GEM.buy_started set, trader stopped) or cancelling by hand.

## 2026-12-15 night: Personal Compactor support
- The user has a Personal Compactor in the accessory bag. Hypixel API (profile Kiwi, decoded NBT): Personal Compactor
  4000, slot `personal_compact_0` = ENCHANTED_ENDER_PEARL. The API listed it in the personal vault; the user says it's in the
  bag (the API lags). Every 20 raw Ender Pearls that reach the inventory become 1 Enchanted Ender Pearl at once.
- bzauto `COMPACTOR = ("ENCHANTED_ENDER_PEARL",)`. The raw input is found from the recipes (`self.compact`).
  - `compactor_clash()`: never flip or one-step-craft a compactor input (it would vanish into its compacted form before
    being listed or used). In a chain it may only feed the compactor's own step.
  - `sync_compactor()`: in a chain, the compacted items that appeared beyond the ledger (no more than the trader's raw
    items that left the inventory) are booked as made from those raw items. That step is never Quick Crafted.
  - Planner `Settings.auto_crafted`: no click time for those steps.
- Tests: ChainTest.test_compactor_does_the_raw_step and test_compactor_inputs_are_not_flipped_or_crafted (the fake
  Bazaar has a compactor). 99 tests pass.
- Same snapshot, trader pick_flips with and without the compactor: 43.1 vs 42.9m/day (14 slots), 56.5 vs 56.5 (21),
  70.0 vs 69.3 (28). With the compactor, the Absolute Ender Pearl chain (buy raw pearls) makes the plan at 14 and 28 slots.
  A small gain.
- Ledger oddity: it still holds 320 Enchanted Ender Pearl @ 232.4 (74k, left from the 14:40-14:50 Absolute crafts)
  that the trader never lists (they're not in the inventory). Being "held", Ench Ender Pearl counts as busy, which
  blocks both the Absolute craft and the chain. Asked the user where they are (sacks?) before clearing the entry.
- Idea, not built: `\bazaar import` could read the compactor slots from the accessory bag NBT automatically
  (decoder in the session scratchpad; the API lags behind moves, so the constant stays the source of truth for now).

## 2026-12-15 night: chain crafter built (planner + trader), comparisons
- User is buying Bazaar Flipper (5 days). Asked for the chain crafter built properly, then comparisons.
- Built: see docs/crafting-plan.md Step 2 for the full design. In short:
  - engine: steps carry units per craft and `final`; chain_footprint (raw items compressed on arrival); Quick Craft
    click time in hours for every craft (secs_per_click 1.1); max_chain_roi 500%.
  - bzauto: craft_chain step-by-step with ledger intermediates (craft_mid), chain_plan/chain_sets/chain_progress/
    chain_cost/chain_fit, MAX_CLICKS_PER_PASS 150, one chain at a time, write-off of unsellable leftovers, plan with vs
    without chains (keeps the better), PLAN log shows "CHAIN".
  - Ledger: new ItemState fields `craft_steps`, `craft_mid` (default empty, so old state files load).
    NOTE: an OLD bzauto/trader.py would fail to load a state file with these keys, so restart with the new code.
- Tests: 5 sim ChainTests + engine footprint test. 97 tests pass (sim + trader + analyser).
- Comparison (38m, trader settings, ~18:30): flips+crafts 41.5 / 54.8 / 64.4m/day at 14 / 21 / 28 slots. Chains add
  nothing today once click time counts. The best chains are Ench Eye of Ender ~4.2m/day and Absolute Ender Pearl
  ~3.0m/day, below the weakest chosen flip. Bazaar Flipper ~ +13m/day (21 slots) / +23m/day (28).
- Next: when a chain gets picked live, watch for Quick Craft offering vanilla steps (Blaze Powder, Block of Coal).
  Once Flipper lands, set `account.bazaar_flipper` in unlocks.json (the trader reads slots and tax from it).

## 2026-12-15 evening: skip list + multi-step chains in the planner (trader execution deliberately not built)
- `NO_TRADE_PREFIXES` in bzauto now skips ENCHANTMENT_SMARTY_PANTS* and PLANTBOY_ADVANCE (search never opens their
  page) and BOX_OF_FISHING_BAIT_MYTHIC (Quick Craft never offers it). This applies to flips, craft products and
  ingredients. Takes effect on the next `\bzauto` start.
- Step 1 (multi-ingredient crafts) is confirmed working live: 17:02 plan, 17:05 "Crafted 6 Tarantula Silk from
  192 Enchanted Flint + 768 Tarantula Web".
- Recipes: no catalog needed. The planner already pulls every crafting-table recipe from the NEU repo
  (`data.load_recipes`, cached 7 days, filtered by unlocks.json). The Hypixel API has no recipes.
- Step 2 planner: `engine.enumerate_chains()` (recursive cheapest source: buy order vs craft, memoised, 3 levels) plus
  `plan --chains`. Tests: ChainTest (5). 37 analyser + 54 sim/trader tests pass.
- Result: with the trader's settings at 38m, none of the 38 chains is chosen, and the plan is identical with and without
  them. Deep 160:1 chains need hundreds of stacks per unit. Chains with multi-ingredient intermediates need 5-17 order
  slots. See docs/crafting-plan.md Step 2 for the numbers. So the trader's chain execution wasn't built.
- CORRECTION to the 17:47 review: order SLOTS are the binding limit, not "no flips with depth". The planner fills
  13/14 slots using only 15.5m of 38m, and live usage averaged 12 with peaks at 14. Each position needs 2 slots (buy, then
  sell). More slots (the Bazaar Flipper account upgrade: bzauto assumes +7 per level, read from unlocks.json
  `account.bazaar_flipper`) would let the idle capital work. Extra capital alone won't.

## 2026-12-15 17:47: returns review (analysis only, no code changes)
- Realised 21.50m since the first live run (2026-12-14 23:04), over ~8.0 active hours (~2.7m/h). Held 7.84m at cost,
  worth 8.65m at best offers after tax (+0.80m); dumping it all instantly gets ~7.83m, so the downside is about break-even.
- 189m of sell claims (after tax) at an ~11.4% net margin. About 2.4m paid in tax. 33 flips, 463 relists.
- Profit per hour stayed flat (~2.6-3.9m/h) while the cap rose from 22m to 38m. Per coin in use it fell from ~20%/h
  (12-13h, ~16m in use) to ~10-12%/h (16-17h, 24-28m in use). Only 24-28m of the 38m cap is in use. More cap = idle
  coins (the limit is order slots: see the correction in the evening entry).
- Top earners: fishing (Ench Pufferfish, Cooked Pufferfish, Whale Bait, Clownfish) 5.45m, copper ingot+block 2.57m,
  Wither Blood 1.71m, Singed Powder 1.48m. The top 10 items made 59%. Crafts so far are small (Tarantula Silk 0.20m,
  Absolute Ender Pearl 0.13m). No item is net negative.
- Hypixel's "Order Flipped! 2x Power Dragon Shard for -502,605.7 expected profit" (17:37) is Hypixel counting the
  cost of all 3 bought against 2 sold (1 was claimed earlier and listed separately). The ledger is right (3 @ 639,888).
- Repeated failures: product search for "Enchantment Smarty Pants" (11x), PlantBoy Advance (3x), and Quick Craft not
  offering Box of Mythic Bait (6x).

## 2026-12-15 afternoon: crafting Step 1, multi-ingredient crafts (built + deployed, NOT yet tested in-game)
- Planner slot cost was already right: engine.size charges ceil(n*q/71,680) per ingredient + the output offer, so a
  k-ingredient craft = k+1 slots. Locked in by CraftSlotTest (3 ingredients = 4 slots; not chosen with 3 free slots).
- bzauto now trades crafts whose ingredients ALL come from the Bazaar (the len==1 filter is gone). A craft plan is a
  GROUP: every ingredient's ItemState has the same craft_to, plus craft_q, craft_count, craft_n (crafts still to make)
  and craft_stop (group given up). New ledger fields default, so old trader_state.json loads.
  - margin_for prices the WHOLE recipe: per ingredient, held part at cost + part still to buy at bid+0.1 (or the
    price being tested), against the product's ask-0.1 after tax. decide_buy/place_buy use it for every ingredient.
  - One unit: if any ingredient's buy is cancelled (whole-recipe margin gone at the new top, unfilled 12h, spread
    closed, a re-place fails, a placement fails, finish mode), the group is dropped. Its other buys are cancelled in
    the same cycle. Complete sets still get crafted if a crafted set is worth more than its ingredients at ask. When no
    group order is open, the group ends and leftovers are listed as normal stock. Outbid but still worth it = chase it
    (relist) while holding the other ingredients unsold.
  - Crafting: each cycle, craft k = min over ingredients of min(ledger, inventory) // q complete sets (Quick Craft by
    sb_id, as before). Every ingredient's used count is checked, and the product's cost = the sum of the ingredient
    costs. Two crafts in a row that make nothing = drop the group.
  - Sizing: multi-ingredient batches must fit in the inventory AT ONCE (every ingredient + the product, 64/stack,
    CRAFT_SPARE_SLOTS=2 spare), so a half-claimed set can't block the rest. One-ingredient crafts keep
    CRAFT_MAX_LOADS=3. The planner knows this too (new engine.Settings.multi_craft_units), otherwise it ranked
    e.g. 33 Tarantula Silk (83 stacks) that the trader would cut to 10.
  - A craft needs k+1 free order slots before it starts. \bzauto status shows craft groups.
- Tests: CraftGroupTest in test_bzauto_sim.py (FakeBazaar now holds several products + a /craft Quick Craft menu):
  2-ingredient end to end (iron fills alone -> held, not sold; coal fills -> 50 crafted at 500.3 -> listed -> profit),
  coal outbid a little (chased, iron held), coal outbid far (both buys cancelled, iron sold back), finish, inventory
  fit. 70 tests pass. The sim now writes its log to a temp dir: earlier test runs had put stray
  "user input (mouse moved): pausing" lines into the live trader.log (14:05-14:10 today; not real pauses).
- Planner at 22m (trader settings, 14 slots, 30 free inventory slots, ~14:20):
  flips only = 7 flips, 20.2m used, 34.6m/day. New trader = 37.5m/day on 15.9m, 13 slots: Enchanted Copper Block flip
  12.8m, **Tarantula Silk craft** (32 Ench Flint + 128 Tarantula Web, n=10, 2.0m, 9.7%, 0.4h) 8.7m, **Box of Whale
  Bait craft** (Ench Raw Cod + Glistening Scale + Hydra Heart, n=2, 2.6m, 27%, 4 slots) 7.6m, Rusty Coin 4.5m,
  Ench Pufferfish 4.1m. Also viable: Molten Powder 5.6m, Fuel Gabagool. The one-ingredient crafts are still poor
  (<= 0.8m/day). Planner numbers are optimistic (they assume re-running up to 48x/day).
- Assumptions to watch live: every ingredient stacks to 64 (no stack sizes in the API); Quick Craft offers the recipe
  once a full set is in the inventory.
- 14:15-14:16 LIVE (old code): "Quick Craft doesn't offer Absolute Ender Pearl" twice, but the dump showed the suggestion
  (slot 16, Craftable: 4x). Race: "Craft Item" opens with its title first and fills the slots a moment later (the
  second dump was still empty; the menu is 54 slots, not 45). Because nothing was crafted, the inventory stayed full and the
  2,560 Ench Ender Pearl order couldn't be claimed. Fix: craft() waits for the contents (our suggestion or a
  "Quick Crafting" slot), then 1.5 s more for a late suggestion; on failure it just closes (Go Back there leads to
  the SkyBlock Menu). Sim test: test_craft_menu_that_loads_late (fails on the old code). 71 tests pass.
- 14:19 dry pass OK (no errors; 5 outbid relists walked to confirm and backed out; it would craft 4 Absolute Ender
  Pearl). Profit check 14:20: realised 11.79m since the first live run (2026-12-14 23:04); 8.06m held at cost, worth
  ~9.10m at best offers after tax (+1.04m unrealised).
- BUG found: the trader bought 8,248 Undead Essence (13:41, 3.45m) and never listed it. Claimed essence goes to the
  essence storage, not the inventory, so the listing step (needs it in the inventory) skips it silently. That ties up
  3.45m of the cap. Fix: NO_TRADE_PREFIXES=("ESSENCE_",) keeps essence out of the plan. The held essence is still
  in the ledger. (Superseded at 14:30: essence can be sold, see below.)
- 14:30 recording (user): essence CAN be sold. Create Sell Offer on an essence opens "How many are you selling?"
  (Sell 50! / Sell half / Sell all your Essence! / Custom Amount -> sign), then the usual price screen and
  "Confirm Sell Offer" (lore "Selling: Nx <name>"). The user had already listed the 8,248 Undead Essence by hand at 14:28
  (455.3 each, 3.71m after tax, ~+259k vs cost 3.45m). Their 1x test showed "Too many orders!" on the confirm screen
  (14/14 slots used). So: essence is tradeable again (NO_TRADE_PREFIXES empty). STORAGE_PREFIXES=("ESSENCE_",): claims
  don't need inventory room, a SELL offer can be relisted with a full inventory, the listing step uses the ledger
  amount, and place_sell types in ONLY the trader's amount (the user keeps their own ~12k essence). Both confirm screens
  now refuse "Too many orders!" cleanly, and a sell confirm showing more than the trader's amount is refused.
  Sim: EssenceTest (inventory full, 3,814 of the player's own essence untouched). 72 tests pass.
- 14:34 LIVE run (cap 25m): the Quick Craft fix works (Crafted 3+3+1 Absolute Ender Pearl, 3 sold for 69,610). It
  picked up the user's essence offer from the log, then relisted it when undercut (455.3 -> 455.0). The relist was
  refused by the new guard: "the confirm screen sells 20,310 Undead Essence, more than the trader's 8,248". A LEFT click
  on Create Sell Offer offers ALL essence; only a RIGHT click ("Right-Click to pick amount!") opens the amount screen.
  Fix: Trader.click(button=) and place_sell right-clicks for STORAGE_PREFIXES. The sim's fake models both clicks.
  The 8,248 essence sat unlisted until the restart with this fix.
- 14:40 inventory jammed with Enchanted Ender Pearls: they stack to 16, not 64. The old one-ingredient sizing
  (3 loads x free x 64 // 80) bought 2,560 = 160 slots, so claims dribble in as crafts free room. (Since the 14:40 restart
  the user's key presses paused every cycle before the craft step, so it looked stuck.) Fix: bzgui sends each slot's
  ItemStack.getMaxStackSize() (Slot.max_stack). The trader learns sizes from the inventory, search results and the
  product page's display item, saves them in bazaar/.cache/stack_sizes.json, and craft_fit uses them. One-ingredient
  crafts also keep CRAFT_SPARE_SLOTS free now. Before sizing a craft with an unknown ingredient it opens that page once.
  Test: test_stack_sizes_are_learned_and_used. 73 tests pass.
  Also seen: a user-input pause right after a relist-cancel loses that cycle's re-place (Whale Bait 14:40:47); the
  order is then forgotten after 2 cycles and may be planned again. Not fixed.
- 14:43-14:51 run: ender pearls worked through (all 2,560 claimed; 16 more Absolute Ender Pearls crafted), essence
  relisted twice via right-click with exactly 8,248 (454.9, 454.7), 256 Ench Pufferfish listed. Realised 12.10m.
  One "couldn't open Manage Orders" (cycle 5), recovered next cycle. Problem: every cycle's crafted output got its own
  sell offer (3 Absolute Ender Pearl offers), which filled all 14 slots and left 16 pearls unlisted. Fix: one sell
  offer per item; extra stock waits for the next undercut relist, which lists everything as one offer.
  Test: test_one_sell_offer_per_item. 74 tests pass.
- Absolute Ender Pearl offers didn't sell (14:37-14:52): mostly the inventory jam (an undercut offer can't be
  relisted with a full inventory), plus a crowded penny war (~5k units from 6 sellers within 1 coin of the best). Not a
  spike: the ask was 8% over its 7d median but z=0.7. The user asked for "don't get manipulated easily", so the live
  decisions now have guards. Before this, only the planner had them:
  - bait-free tops: real_top() skips book levels until BAIT_COINS=50k coins AND BAIT_FRAC=10% of our amount are
    reached (book.true_top). Used for chasing (decide_buy top=, decide_sell best=), buy prices (buy_price) and the
    listing HOLD check. A 1-item order a tick past ours no longer makes it cancel and chase.
  - confirm screens: 'Top Order +0.1' / 'Best Offer -0.1' may beat the bait-free price by at most BAIT_SLIP=0.5%
    (the old check allowed 3% either way), else "a small order on top?; waiting".
  - spike-proof value: sell_value() caps the product's value at its 7-day median when the live ask is more than
    SPIKE_Z=2 std-devs above the 7-day mean (same rule as the planner). Trends come from pick_flips (self.trends).
    Used by margin_for, so flips and crafts stop buying into a pump.
  Live check 15:00: no bait or spike on any held item, so normal trading is unaffected. Tests: ManipulationTest
  (5; they fail on the old code). Sim helper set_price() moves the book levels too. 79 tests pass.
- 14:56 + 14:59 recordings (user, trader stopped): Cobblestone buy/cancel/claim/sell, the four sell-price buttons
  (Same as Best Offer / Best Offer -0.1 / 10% of Spread / Custom Price), Custom Price -> sign -> Confirm (an overbid
  is refused: "Error! Invalid price! ... Allowed overbid: <spread>"), the confirm lore "Placing orders is on cooldown!",
  and Order options -> "Flip Order" ("Directly create a new sell offer for Nx products"). Flip Order was greyed out both
  times ("can't be flipped until it is filled!"). A fully filled order's lore says "Right-click for options!"
  (left click = claim). NOT yet recorded: what happens after an enabled Flip Order is clicked.
  The user also cancelled the trader's Whale Bait buy (3.15m) and the Fine Ruby remainder by hand, and sold the 26
  Fine Ruby (+~75k). The ledger catches up from latest.log on the next start.
- Pricing via Custom Price (user OK'd): every order has a target. Sells: sell_target = bait-free best offer - jump.
  Buys: buy_target = bait-free top + jump (kept below the best offer). jump = 0.1, or for a NEW order in a penny war
  (CROWD_RIVALS=6 rivals within 1%) min(10% of spread, JUMP_MAX=0.75% of price). Relists always step 0.1 (no race
  down). set_price(): click the preset button if its "Unit price" lore matches the target (or beats it when no jump
  is meant), else Custom Price + sign. A menu price more than price_tolerance (3%) from the target is skipped (stale
  data), so Custom Price only bridges bait-sized gaps. Cooldown: confirm lore or chat "on cooldown" -> no orders for
  COOLDOWN_S=60. A craft group isn't dropped for it; new step 3b tops up missing ingredient orders later.
  Live check: most traded items have 6+ rivals at the top, so new orders often step 0.6-0.75% (a 1.5% cap was too
  generous: up to 3% of margin per flip). Tests: ManipulationTest now 8 (Custom Price bait bypass, crowded jump,
  far-off skip, cooldown); the fake models Unit-price lore + Custom Price. 82 tests pass.
- Flip Order BUILT (recorded 15:07: 1x Enchanted Cobblestone). Flow: Manage Orders -> RIGHT-click a 100%-filled buy
  ("Right-click for options!") -> Order options (slot 15 shows "Loading..." first) -> "Flip Order" (lore "Click to
  pick new price!") -> a sign: type the price -> straight back to Co-op Bazaar Orders, NO confirm screen. Chat:
  "[Bazaar] Order Flipped! 1x Enchanted Cobblestone for 0.0 coins of total expected profit." In claim_all, a filled
  BUY of a plain flip (not a craft ingredient) is flipped instead of claimed: price = sell_target (bait-free best
  -0.1, or the penny-war step), never under the sell floor of the order's price (else it claims normally). Works
  with a full inventory. Booked from the "Order Flipped!" chat (or the list showing the new SELL offer) as bought at
  the order's price + listed. FLIP_ORDERS=True to switch off. Also seen: instant-selling far under the 7-day average
  shows a "Confirm" WARNING screen with a 5 s countdown (the trader never insta-sells). FlipOrderTest: 4 tests; 86 pass.
- NEXT: the user restarts the trader (`\bzauto dry` first is wise), then watches trader.log for `craft plan:`,
  `Crafted`, `Dropping the ... craft`, `craft group ... over`. Step 2 (multi-step chains) waits for that.

## 2026-12-15 morning run (09:32-11:15, `\bzauto run 1m`, compounding)
- 78 cycles; realised 277.7k -> 2.02m (+1.74m in 1h42m on a 1m base). Cross-checked from raw chat claims:
  sold 9.47m - bought 8.67m + held at cost 1.22m = 2,021,441 = ledger. Top earners: Ench Brown Mushroom 333k
  (fast ~25% flips), Ench Pork 251k, Ench Redstone 170k, Strong Dragon Fragment 158k, Ench Red Sand 139k.
- Planner settings for the trader (user's point: rank by turnover/volume, not margin, to compound faster):
  the planner already ranks by profit per coin per day, but capped turnovers at 4/day (a person), so fast
  high-volume flips were undervalued. bzauto now plans with PLAN_CYCLES_PER_DAY=48, PLAN_FLIP_HOURS=0.05,
  PLAN_MAX_HOURS=8, PLAN_MAX_POSITION=0.15. At 20m: 7 positions, 38-112 min per flip (e.g. Enchanted
  Golden Hopper, 25%/flip but ~10 h, drops out; Enchanted Pufferfish 11%/flip in ~1 h comes in).
  Next run: `\bzauto run 20m`.
- PlantBoy Advance (garden mutation) kept failing: its search result says "You haven't analyzed this mutation!" and
  can't be opened. open_product now skips such products for 7 days (lore "haven't analyzed"/"haven't unlocked").
- NEXT SESSION: multi-ingredient crafts, then multi-step chains. Full plan + numbers in docs/crafting-plan.md
  (multi-ingredient crafts like Tarantula Silk / Precursor Apparatus / Whale Bait Box score 7-14m/day vs flips 4-5m).
- Mouse detection too touchy (tabbing out paused the trader): bzgui.mouse_pos also returns mc.isWindowActive();
  unfocused = ignored (and re-baselined), 2 s settle after refocus, movement must exceed MOUSE_MIN_MOVE=4 GUI px on
  two checks in a row. USER_QUIET 30 -> 5 s (user's request). Tests: MouseTest.
- Inventory full (2026-12-15 13:18, 1,106 Enchanted Copper Ingot claimed): claim_all now skips BUY claims while no
  inventory slot is free (coin claims still go), says so once; SELL relists are kept (a cancel refunds items).
- Real cause of the gemstone-name bug: text from the game arrives as UTF-8 decoded as cp1252 (mojibake: "âžœ" for
  "➜", "î€ƒ" for U+E003). bzgui.clean now repairs runs of non-ASCII via cp1252->utf-8 before stripping colours/icons.
- CRAFTING (2026-12-15, from the user's /craft recording): SkyBlock Menu slot 31 "Crafting Table" = /craft -> "Craft Item"
  (45 slots; grid 10-12/19-21/28-30, result 23, Quick Craft suggestions 16/25/34 carry sb_id, "More Quick Craft
  Options" 26 -> "Quick Crafting" list from slot 10). One click on a suggestion = one craft ("Craftable: 7x" -> 6x).
  bzauto now: CRAFTING=True plans unlocked ONE-ingredient recipes (order->offer) next to flips; buys the ingredient
  (ledger item gets craft_to/craft_q/craft_count; margin checks use the output's price), each cycle crafts what it
  holds via /craft (picks the suggestion by sb_id, opens More options if needed, clicks once per craft, closes,
  counts used ingredient from the inventory, moves cost to the output lot), then lists the output. Ingredients are
  never sold while crafting; leftovers are. Size capped at CRAFT_MAX_LOADS=3 inventories. Untested in-game.
  Planner check at 22m: no crafts chosen; flips beat them per order slot (best crafts ~2.9m/day vs flips 3.8-5.5m),
  so crafts only show up when flips run dry.
- Fine Sapphire Gemstone orders were never claimed (and it bought twice): the order name carries a Hypixel font icon
  (private-use char) before "Fine Sapphire Gemstone", so it never matched a product. bzgui.clean now strips
  U+E000-F8FF and the gem symbol (keeps the menu arrow). Ledger patched (buy_started) so its 2 orders count as ours.
- Watchdog vs the user's own input: key presses + mouse buttons (EventQueue, incl. register_mouse_listener) and
  mouse movement (MouseHandler.getScaledX/YPos polled in watch) count as YOU. Then: no alarm; the trader raises
  UserActive, says it's paused, waits until USER_QUIET=30 s with no input, re-baselines position/camera/hotbar
  and carries on. Your own chat lines are ignored by the chat check. DMs/staff/teleports without input still alarm.
- 12:23 watchdog FALSE ALARM: "a menu opened while waiting: Bazaar > Oddities" = the trader's own Bazaar, which it
  leaves open between cycles. idle() now only alarms on a menu different from the one open when the wait began.
  Run 12:12-12:23: 7 cycles, 0 errors, realised 5.16m -> 5.56m; since 11:22: 2.19m -> 5.56m (+3.37m in ~1 h).
- Repo pushed to a PRIVATE GitHub repo: https://github.com/cullenry/MineScript (origin/master). API key file never
  committed (checked history). Push after each commit from now on.
- New command `\afkmode on|off`: saves the current video settings to afkmode_saved.json (game scripts folder),
  then sets render distance 2, FAST preset, entity distance 50%, 30 FPS, no vsync/clouds/shadows/smooth lighting,
  minimal particles, biome blend 0, mipmaps 0; `off` restores. Uses Options.*() OptionInstance get/set + save()
  (26.4 names checked with javap). Enums read with name(). Not tested in-game yet.
- 20m run used only ~11-12m: limited by 14 order slots (a flip needs a buy order then a sell offer) and per-item
  market caps, not a bug. User wants size to follow sell-side volume: engine.Settings.max_sell_hours (new, default
  off) caps each batch at what buyers' flow clears in that time; bzauto uses PLAN_MAX_SELL_HOURS=1.5 and
  PLAN_MAX_POSITION 0.15 -> 0.30. Planner at 20m: 17.1m -> 19.2m deployed, busy items get bigger batches
  (Singed Powder 4.8m, Tungsten Key 6m), thin ones smaller.
- Anti-detection counters (cheap ones only, see docs/human-like-input.md): log-normal `human()` waits instead of
  uniform (clicks median 0.53 s, 95% 0.94 s; cycles median 85 s, 50-151 s), 3% click hesitations, 35% overshoot +
  correction on turns > 20 deg, hotbar-slot change in the watchdog, short breaks (every 60-120 min, 3-10 min).
- WATCHDOG added to bzauto: stops at once (no closing menus) and beeps for 60 s (END silences) on: a jump > 2.5
  blocks between checks (teleport), > 4 blocks from the start spot, the camera > 15 deg off where the trader left it,
  a menu opening while it waits, a private message ("From ..."), a staff rank tag in chat, Hypixel's AFK notice, or
  someone saying your name with macro/bot/AFK/"are you there". Watchdog announcements and chat replayed from before
  the run are ignored. Not tested in-game yet.
- Errors (17, all recovered): 14x enchanted books not found (API "Enchantment Smarty Pants 1" is "Smarty Pants I"
  in-game) -> names fixed, and any product that can't be found is now skipped for 6 h; 3x "no Cancel button" =
  the order filled between reading the list and clicking it -> now logged quietly.

## 2026-12-14: `\bzauto` auto-trader (built, NOT yet tested in-game)
- The user asked for a full auto-trader on Hypixel's /bz (they chose that over an assistant). Flips only (buy order -> sell offer); crafts are not automated.
- `scripts/bzgui.py`: library that embeds a Pyjinn script (one round trip per call) to read the open menu (title, slot names, lore, SkyBlock id),
  click slots (`gameMode.handleContainerInput`, `ContainerInput.PICKUP`), fill sign line 1 (EditBox.setValue + onClose), and poll keys.
  **MC 26.4 gotcha:** the open screen is `Minecraft.getInstance().gui.screen()`; `Minecraft.screen()` doesn't exist (first recording failed on that).
  Minescript key events don't arrive while a menu is open, so END is also polled with `InputConstants.isKeyDown(269)`.
- `scripts/bzauto.py`: `record` (logs every menu + chat to bazaar/gui_record.txt), `screen`, `dry [cap]`, `run [cap]`, `status`.
  The cycle: Manage Orders -> claim our filled orders -> relist outbid buys / undercut sells (cooldown, max relists/h, cost floor, 24h stop-loss)
  -> list the stock it bought -> open new flips from the planner. Every confirm screen's "Price per unit" is checked against the API.
  It only touches orders it placed itself (ledger in bazaar/trader_state.json, git-ignored). Log: bazaar/trader.log.
  No Booster Cookie (Kiwi has none) -> it right-clicks the nearest "Bazaar" NPC and uses Search + sign instead of `/bz <name>`.
- `bazaar/bz/trader.py`: parsers (order lore, chat, purse), Ledger, decisions. Tests: test_trader.py (13) and test_bzauto_sim.py
  (5, a fake Bazaar GUI). The whole suite (49) passes.
- **All menu labels in bzauto.L and the chat regexes in trader.parse_chat are from memory.** NEXT: the user runs `\bzauto record`
  (fixed version) and clicks through a buy order, Manage Orders -> cancel, and a sell offer. Then fix L / parse_chat / parse_order from
  gui_record.txt (the first attempt only logged errors; ignore the 21:30 session), update the sim, then `\bzauto dry`, then `\bzauto run 1m`.

- 21:45 recording OK (bazaar/.cache/rec.txt). Confirmed: "Create Buy Order", "Custom Amount", "Top Order +0.1", "Confirm Buy Order"/"Buy Order" (lore "Price per unit:"),
  orders screen "Co-op Bazaar Orders" (lore "Order amount", "Price per unit", "By: [VIP] name"), "Order options" -> "Cancel Order"/"Flip Order".
  Hypixel [Bazaar] chat does NOT reach the EventQueue chat listener, so bzauto tails logs/latest.log. Co-op members' orders are skipped.
  Not yet seen: the sell-offer screens and the filled/claim lore. Next: `\bzauto dry`, then read bazaar/trader.log.

- 21:50 first dry run: a full buy flow worked (Search -> result -> Create Buy Order -> Custom Amount 1110 -> Top Order +0.1 -> confirm, price checked).
  Fixed: it closed the menu after each action and then failed to re-click the NPC, so it now walks back with 'Go Back' (leave()) and retries the NPC 3x;
  'Sell Inventory Now' was parsed as a SELL order (BUY/SELL match is now case-sensitive); search results are matched by SkyBlock id (shard names differ).
- 21:49 dry run OK end to end: NPC reopen works (the NPC is a player entity), two buy flows reached confirm and backed out. Shard names fixed
  ("Taurus Shard"). Still untested live: claiming (lore wording unknown), the sell-offer screens, cancel/relist. Next: `\bzauto run 1m` with >=1m in purse.
- The user has 20m in purse but wants at most 1m traded. The cap now covers open buys + held/listed stock (at cost) + this cycle's buys;
  orders shrink to fit and the confirm step refuses anything over the cap. `\bzauto run` without an amount refuses to start. 51 tests pass.
- User: the camera snapped down and the Bazaar kept closing and reopening. Cause: the 'Bazaar' tag stand is at foot level (I aimed 0.8 below it),
  and leave() closed the menu when the home screen was still loading (no Search button yet). Now: leave() waits for home or a Go Back and doesn't close;
  the NPC is the player entity under the tag; smooth_look() eases the turn with a curved path and fading tremor (no player_look_at);
  it skips turning if already looking at the NPC. Not yet tested in-game.
- 23:00 dry run: the full pass worked (NPC turn landed first try, it stayed in the Bazaar, 2 buys reached confirm, shard search OK). One race:
  a second Go Back fired before the menu switched and landed in 'Consumables'. click() now checks the button is still on screen and waits for
  the title to change (nav=False for claims). Next: `\\bzauto run 1m` live.
- The user found the turn stuttery. smooth_look() is now a clock-driven cubic Bezier (slight side bow) with minimum-jerk easing, one update
  per frame, no random shake (simulated: bell-shaped speed, max 5 deg/frame, max 0.35 deg/frame change).
- 23:04 first LIVE run: buys placed fine, but (1) GAME_LOG path was wrong (cwd-based) so no [Bazaar] chat was
  read: claims (145 Ench Redstone, 21 Ench Pork) never reached the ledger; (2) the orders list read right after
  claiming was half-empty, the redstone order "vanished", reconcile cleared it and it bought redstone AGAIN (two
  orders). Fixes: GAME_LOG found via __file__ + fallbacks; log read position persisted in the ledger (game_log
  {head: first line, pos}) so claims while stopped count; after claiming, Manage Orders is reopened for a clean
  read; an order must be missing 2 cycles in a row before it counts as finished; never "outbid" our own order.
- Misclicks: a player in front of the NPC opened "Ayzen6's Profile". open_bazaar now closes any non-Bazaar menu
  and retries (6 tries), aims at other spots of the NPC (head/left/right) and waits if a player is in the way.
- 23:13 user stopped with \killjob -1 (END didn't register, unknown why). Ledger repaired: game_log pos seeded to the
  23:04:3x run so the next start replays its claims (Ench Redstone 742, Ench Pork 118 (21 listed), Flaming Spider
  Shard 7, Voracious Spider Shard 5). First sell offer worked (21 Ench Pork @1,328.2). Claim loop now re-reads the
  list before each click (it shifts when an order finishes).
- PLAN (agreed with user): 1) make selling reliable (buy -> claim -> sell -> profit, from trader.log); 2) then add
  crafting for simple crafting-grid recipes (needs a \bzauto record of the craft menus; no minion/forge/anvil
  recipes). The trader currently passes no recipes to the planner, so it only flips.
- 23:15 clean live cycle: replayed missed chat, listed all held stock (742 Ench Redstone @293.4, 118 Ench Pork
  @1,328.0, 7 Flaming Spider Shard @21,994.3, 5 Voracious Spider Shard @10,649.7), relisted an outbid buy, cap
  969k/1m so no new buys. Added ANTI_AFK: between cycles, smooth small glances every 15-35 s (+ sometimes a sneak tap).
- 23:19 TWO traders ran at once (old one never stopped + new start): doubled CHAT lines, WinError 32 on the
  ledger save, both clicking. Added a single-instance lock (bazaar/trader.lock = pid, checked with OpenProcess)
  and a retrying ledger save. First profits: realised 111.6k by 23:19. Enchanted Brown Mushroom was a normal
  planned flip (171 @560.3, filled in 8 s, listed @733.8).
- Added `\bzauto finish` (no buying: cancels the trader's buy orders, sells what it holds, stops with the realised
  profit once nothing is held or open) and fill wake-ups ("Your Buy Order/Sell Offer ... was filled!" lines have §
  codes, now stripped before matching; a fill of a tracked item ends the 90 s wait after 3-8 s).
- `\bzauto run <cap>` now compounds by default: cap = base + profit banked since this run started (losses shrink
  it); `\bzauto run <cap> fixed` keeps it flat. Restarting resets the base (start with the bigger number).
  grow projection from 1m (incl. crafts, optimistic): daily % falls 172% -> 41% by 75m, i.e. growth flattens.
- 2026-12-15: added docs/human-like-input.md (server sees 20 updates/s; flags repetitive timing, snaps, endless
  sessions; staff macro checks). ABCurves checked and rejected as overkill (1 kHz mouse texture never reaches the
  server). bzauto cycle length now varies 63-117 s. Idea for later: detect interruptions (camera/position/menu
  changes the script didn't cause) and alert the user.

## 2026-12-14: account-aware defaults
- The import now also saves `account` in unlocks.json: coins (purse 91k + personal bank 76.24m = 76.33m; co-op bank not visible),
  bazaar_flipper (from community_upgrades; Kiwi has none, so 1.25% tax / 14 slots), cookie_buff (off, so trade at the Hub Bazaar),
  SkyBlock level 89, 4 co-op members.
- CLI --capital/--flipper default to these; `\bazaar` with no amount plans for your coins. 31 tests pass.

## 2026-12-14: import unlocks from Hypixel
- The user chose an API import over hand-editing. `import-unlocks <player> [profile] --key K`: Mojang name->uuid, then /v2/skyblock/profiles,
  then collections (co-op total counts vs tier thresholds, max with unlocked_coll_tiers), skills (for "Requires: Enchanting N"),
  slayers (XP thresholds + claimed_levels), and Mage/Barbarian rep. Rewrites unlocks.json. The key goes in bazaar/hypixel_key.txt (git-ignored) or env HYPIXEL_API_KEY.
- The user's player is r1zzyd1zzy, profile Kiwi (SkyBlock lvl 89). SkyCrypt pages are Cloudflare-blocked for scripts.
- DONE 21:20: imported Kiwi. Skills matched SkyCrypt; slayers Zombie 7, Spider 6, Wolf 7, Enderman 7; 1949 recipes craftable, 810 locked.
  50m plan ≈ 24m/day (Null Ovoid, Revenant Viscera top). Best missing unlocks: Pufferfish VII, Sand VII, Fig Log VI, Lotus VI.
  The key is in bazaar/hypixel_key.txt (git-ignored). Dev keys expire, so if the import gets a 403, ask the user for a new key. Name matching: 91/102 requirement names match API
  collection names; dungeon boss collections (Bonzo, Livid...) aren't imported.

## 2026-12-14: craft requirements (unlocks)
- The user pointed out that crafts need collection/slayer levels. Recipes now carry `requires`, parsed from NEU `crafttext` ("Requires: Sand VII",
  "Requires: Wolf Slayer 5"), `slayer_req` (EMAN_2) and `reputation_req` (MAGE:500). The cache was renamed to recipes_v2.json.
- New `bz/unlocks.py` + `bazaar/unlocks.json` (everything 0 by default, so only requirement-free crafts and flips are used).
  `plan`/`grow`/`crafts` filter; `item` marks LOCKED; a new `unlocks` command (and `\bazaar unlocks`) ranks missing unlocks by value.
- `--flipper N` now also sets order slots to 14 + 7N (user-pasted info; `--slots` overrides).
- 30 tests pass. Live, everything at 0: 10m ≈ 17m/day at 50m (no-trends shortlist); with --all-unlocked it would be ~2× higher.
- The user still hasn't sent what their unlocks actually are; ask them, or offer to import from the Hypixel API (needs a key + username).
- Idea from the user's paste: enchanted-book combining flips (no unlocks needed).

## 2026-12-14: `\bazaar` in-game command
- `scripts/bazaar.py` (deployed): runs the analyser from `bazaar/` (absolute path; override with env `BZ_ANALYSER_PATH`)
  and prints to chat. Subcommands: plan [capital] (default), item <id or name>, trend <id>, flips, help. `\bazaar 50m` = plan 50m.
- Tested outside the game with a fake `minescript` module (echo -> print); every subcommand works. Not yet run in-game by the user.
- The user's GPT-made bazaar GUI runs client-side on their local server (not in this repo).

## 2026-12-14: planner test pass + fixes
- Ran the unit tests (26 OK) and the live commands at 1m/10m/500m with `--max-hours 4`, `--risk 1` and `--tax 5`.
- Fixed: competition counted every order on a side. It now counts only orders within 1% of the best price (`book.near_top_orders`, crowd=10).
- Fixed: the trend shortlist only took the top items by % return, so big bankrolls missed liquid high-value flips. It now also takes the top by coin profit.
- After the fixes: 1m ≈ 3m/day (99% deployed), 10m ≈ 12m/day, 500m ≈ 38m/day with 159m deployed (14 order slots is the limit).
- The user has a GPT-made "bazaar-like interface" they want to run in MC. It's not on disk yet; review it before running.

## 2026-12-14: Bazaar planner v2 (plan / grow / trend)
- The user wanted the analyser to account for volume and demand, current and future trends, and a given bankroll (e.g. 10m), and to find the fastest *viable* growth.
  They pasted two Gemini specs. We used their facts (tax tiers, Derpy 4×, limits, NPC floor, ghost orders, inventory maths) as
  configurable settings. Gemini had the volume sides backwards: buy orders fill from sellMovingWeek, sell offers from buyMovingWeek.
- Deliberately NOT built: Gemini's in-game execution state machine (auto-placing and relisting orders through the /bz GUI). The user only asked for analysis.
- Rewrote `bazaar/` into the `bz/` package: depth walking, ghost-order filter, Coflnet 7-day trends, competition-aware fill
  rates, inventory handling time, a real-flow floor (kills lowball-bait markets), typical-vs-snapshot margins,
  resource-aware allocation (capital, order slots, offer value), and a compounding `grow` simulation. 25 tests.
- Live result on 2026-12-14: 10m plan ≈ 7m/day expected; growth levels off near 25m/day; "300m in ~14 days" is an optimistic ceiling.
- Doc: "How the Hypixel SkyBlock Bazaar works" https://claude.ai/artifact/B6n8RHyLWFvrDMKryWL6GQ (local copy: docs/bazaar-how-it-works.md).
- Ideas next: backtest the planner against Coflnet history (would the margins have held?); recipe-unlock list so locked crafts
  can be excluded; multi-step craft chains; an in-game `\bz` Minescript command that shows the plan in chat.

## 2026-12-14: Bazaar margin analyser
- The user chose a read-only Bazaar margin analyser over automated flipping or AH sniping.
- Built `bazaar/bazaar_analyser.py` with `flips`, `crafts` and `item` commands, plus `--watch` and `--csv`. Standard library only; no API key needed.
  - Data: Hypixel public Bazaar API and items API, and the NEU repo for crafting recipes (cached in `bazaar/.cache/`).
  - Margins over 30% and craft ROI over 100% are hidden by default, because live data showed they're dead or manipulated markets.
  - 14 offline unit tests in `bazaar/test_bazaar_analyser.py` (run with `python -m unittest` from `bazaar/`).
- Ideas for later: an in-game Minescript companion (chat alerts on "[Bazaar] ... filled!", `\bz` showing top flips in chat);
  multi-level crafts (e.g. sugar cane -> enchanted sugar -> enchanted sugar cane); forge recipes; price history and trends.

## 2026-12-14: profile moved to 26.4
- The user switched the `minescript` Modrinth profile to MC 26.4 (Fabric Loader 0.20.1). The mods folder still held 1.21.8 jars, so the user needs to update them in the Modrinth App.
- On 26.x, mappings aren't needed, so `\install_mappings` was dropped from the tasks.
- The user doesn't play Hypixel, so CLAUDE.md no longer has server-rule warnings.

## 2026-12-14: workspace created
- Fetched minescript.net and the GitHub docs (v5.1 README, pyjinn.md, mappings.md) into `docs/`.
- Wrote `CLAUDE.md` (auto-loaded guide), `docs/quick-reference.md`, `docs/site-overview.md`.
- Found the install: Modrinth profile `minescript`, MC 1.21.8 Fabric, Minescript 5.0b9, Python 3.13.
- Backed up all existing game scripts into `scripts/`. Left out "email spmmaer.py", which isn't a Minescript script.
- Added `templates/` (Python with stop key; Pyjinn with listeners), `tools/deploy.ps1` + `tools/pull.ps1`, and VS Code autocomplete settings.
- Initialized git.

## 2026-12-20: \mine ... max
- `\mine here ... max` / `\mine comm max`: runs a bzauto trader (\bzauto max split, Bazaar + AH snipes) every 4-8 min (TRADE_EVERY_MIN), and hands mined ore in the inventory (SELL_WORDS) to the trader to sell. bzauto.max_caps() factored out of cmd_max. Untested in-game.
