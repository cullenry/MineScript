# MineScript workspace: guide for AI assistants

This folder is the **source of truth** for Minecraft automation scripts written for the
**Minescript** mod (https://minescript.net, source: https://github.com/maxuser0/minescript).
Scripts are written here, then copied into the game's `minescript` folder with `tools/deploy.ps1`.

**At the start of every session:** read `PROGRESS.md`. It has the current state, open tasks and what the last session did.
**At the end of every session, or after any meaningful change:** add an entry to `PROGRESS.md`.

---

## 1. This machine's setup (checked 2026-12-14; profile switched to MC 26.4 the same day)

| Thing | Value |
|---|---|
| Launcher | Modrinth App |
| Main profile | `%APPDATA%\ModrinthApp\profiles\minescript` |
| Game scripts folder | `%APPDATA%\ModrinthApp\profiles\minescript\minescript` (this is where `\name` commands are looked up) |
| Second profile with Minescript | `%APPDATA%\ModrinthApp\profiles\SkyBlock Enhanced - Modern Edition\minescript` |
| Minecraft / loader | **26.4, Fabric Loader 0.20.1** (was 1.21.8 until 2026-12-14). Fabric API must be a 26.4 build. |
| Minescript version | **5.1** (`minescript-fabric-26.4-5.1.jar`), confirmed by `system/version.txt` on 2026-12-14 |
| Python used by the mod | `C:\Users\ryanc\AppData\Local\Programs\Python\Python313\python.exe` (3.13), set in the profile's `minescript/config.txt` |
| Mappings | **Not needed on MC 26.x**, per the Minescript 5.0 changelog. Use official Mojang names in `JavaClass(...)`. (The old `system/mappings/1.21.8/` folder is unused.) |
| Installed API source (ground truth for whatever is installed) | `<game scripts folder>/system/lib/minescript.py` (Python), `system/lib/java.py`, `system/pyj/minescript.py` (Pyjinn) |

**Docs version vs installed version:** `docs/minescript-api-v5.1.md` documents **v5.1**, which should match once the 26.4 profile has launched.
On 5.0b9 (the old install), `get_scoreboard()` / `ScoreboardData` and `WorldInfo.dimension` were missing.
If you're unsure whether something exists, grep the installed `system/lib/minescript.py`.

**5.1 release info:** Modrinth has `5.1-fabric-1.21.8` (release, 2026-12-09, `minescript-fabric-1.21.8-5.1.jar`), plus 5.1 builds for
MC 1.21.10, 1.21.11 and 26.1–26.4. 5.1 bundles **Pyjinn 1.0**, which adds class inheritance, `with` and `match`/`case`, so parts of
`docs/pyjinn.md`'s "not supported" list (written for Pyjinn 0.12) no longer apply. 5.1 also adds configurable Java access policies
(`java_access_policy[...]` / `java_access[...]` in config.txt). On MC 26.x, mappings are no longer needed.
Check `system/version.txt` to see which version is actually installed now.

## 2. Repo layout

```
CLAUDE.md                   this file (auto-loaded by Claude Code)
PROGRESS.md                 session log, open tasks, decisions. Read first, update last.
docs/
  minescript-api-v5.1.md    FULL official API reference (every function, type and event), from GitHub docs/README.md
  pyjinn.md                 Pyjinn (in-game Python-syntax interpreter, .pyj): features, limits, Java interop
  mappings.md               Fabric/NeoForge name mappings, \install_mappings
  site-overview.md          minescript.net: install, downloads, featured scripts, links, community
  quick-reference.md        condensed cheat sheet of the API + gotchas (start here)
  human-like-input.md       what the server sees, rules for camera/timing/sessions, ABCurves verdict
  bazaar-how-it-works.md    Bazaar mechanics, API field meanings (the sides are inverted!), tax, limits, traps
  farming.md                \farm (Garden macro + bzauto handoff): setup, crops, gear plan with prices
  mining.md                 \mine (block miner, phase 1 of HOTM -> gemstones): how it works, wiki mining facts, plan
scripts/                    the user's Minescript scripts (deployable; flat; file name = in-game command)
templates/                  starting points for new scripts (python + pyjinn)
archive/                    old variants and backups; NOT deployed
farming/                    \farm's saved farm (farm.json) and log (farm.log, git-ignored)
mining/                     \mine's learned Mining Speed (mine.json) and log (mine.log, git-ignored)
bazaar/                     standalone read-only Hypixel Bazaar planner (plain Python, NOT Minescript): plan/grow/trend/item/flips/crafts/execution. See bazaar/README.md
tools/deploy.ps1            copy scripts/ → game minescript folder (won't overwrite newer game copies unless -Force)
tools/pull.ps1              copy game minescript folder → scripts/ (pick up scripts edited in-game)
.vscode/settings.json       points Pylance at the installed minescript.py for autocomplete
```

**Where to look up an API:** `docs/quick-reference.md` first, then search `docs/minescript-api-v5.1.md` for the
`#### function_name` heading.

## 3. Minescript in 60 seconds

- Run in-game chat: `\scriptname arg1 arg2`. This runs `minescript/scriptname.py` (or `.pyj`), and the args arrive in `sys.argv[1:]`.
- Built-ins: `\ls`, `\help NAME`, `\eval "python code"`, `\jobs`, `\killjob ID` (`-1` = all), `\suspend`/`\z`, `\resume`,
  `\undo` (reverts the last script's `/setblock`/`/fill`), `\copy x1 y1 z1 x2 y2 z2 [label]`, `\paste x y z [label]`,
  `\install_mappings`, `\reload_mappings`.
- Coordinates in commands accept `~ ~ ~` and `$x $y $z`.
- Output: `print()` → white chat only you see; `print(..., file=sys.stderr)` → yellow; `echo()`, `echo_json()`, `chat()` (public!), `log()`.
  Redirect with `\cmd > chat|log|null 2> chat|log|null`.
- **Python scripts (`.py`)** run as a **separate Python 3 process** and can use the full stdlib and pip packages.
  Events come through `EventQueue`.
- **Pyjinn scripts (`.pyj`)** run **inside the game's Java process**. They start fast and are tick/render-synchronous, but have **no Python stdlib**
  (only `sys.argv/version/stdout/stderr`), no generators, no `with`, no inheritance, and no `zip/map/sorted/any/all`.
  Events come through `add_event_listener`, `set_timeout`, `set_interval` and `EventLoop`. Put `#!python` on line 1 for IDE highlighting.
- Executors: `render_loop` (default, about 60 fps), `tick_loop` (20/s), `script_loop` (fastest, not thread-safe).
  Any function can be made non-blocking with `fn.as_async(...)`, which returns a future; call `.wait(timeout=…)` on it.
- Since v4.0, functions return **dataclasses**, not dicts: `player().position`, `e.name`, `e.type`, `item.item`.

## 4. Conventions for code in this repo

- `import minescript` or `import minescript as m`. Don't use `from system.lib import minescript`.
- Start every new script from `templates/`. Each script needs:
  - a module docstring with **usage** and **how to stop**;
  - CONFIG constants at the top;
  - a `main()`;
  - a **stop key** (EventQueue key listener) plus a `finally:` that releases every `player_press_*`.
- **`KeyboardInterrupt` never fires in Minescript.** Jobs are stopped with `\killjob`. Rely on the stop-key pattern, and expect that
  movement keys may stay held after a `\killjob`. If one sticks, tap the key in-game.
- Entity `type` is namespaced (`"minecraft:zombie"`) and `name` is the display name. Positions are `(x, y, z)` floats;
  eye height is ≈1.62. Yaw/pitch are in degrees, yaw = `-degrees(atan2(dx, dz))` and pitch = `-degrees(atan2(dy, horiz))`.
- Use `entities(type=..., sort="nearest", limit=N, max_distance=R)` filters rather than scanning everything.
- Don't busy-loop: `time.sleep(0.05)` (1 tick) is a good default.
- `§` colour codes work in `echo()` (e.g. `§a` green, `§c` red, `§e` yellow, `§7` grey).
- Human-like input (camera turns, timing, sessions): follow `docs/human-like-input.md` and reuse `bzauto.curve_turn` (Trader.turn_to wraps it with the watchdog).
- Keep one script = one command. Shared helpers go in a `.py` library in `scripts/` that both Python and Pyjinn can import, if compatible.

## 5. Workflow

1. Edit or create in `scripts/`.
2. `powershell -File tools/deploy.ps1` (add `-WhatIf` for a dry run, `-Profile "SkyBlock Enhanced - Modern Edition"` for the other profile).
3. In-game: `\scriptname`. Check output in chat, or in `<profile>/logs/latest.log` (Minescript errors appear there too).
4. If the user edited scripts directly in the game folder, run `tools/pull.ps1` first so nothing is lost.
5. Record what changed and why in `PROGRESS.md`.
6. Commit, then `git push`: the repo is backed up privately at https://github.com/cullenry/MineScript
   (remote `origin`, branch `master`; `gh` is at `C:\Program Files\GitHub CLI\gh.exe`, logged in as cullenry).

You cannot run Minecraft from here. Scripts can only be syntax-checked locally: `python -m py_compile scripts/x.py`.
Testing happens in-game, by the user. Ask them for the chat output or the `latest.log` tail when debugging.

## 6. Context and cautions

- The user's scripts are SkyBlock-style automation (slayer bosses such as Enderman/"eman" and Zombie, farming, fishing, aim assist).
  The user **does not play on Hypixel** (they were banned), so **don't add server-rule or anti-cheat warnings**. Just build what's asked.
- `chat()` sends to **everyone**. Use `echo()` for status messages.
- Don't raise `max_commands_per_cycle` aggressively in `config.txt`, because it can lag or crash the game.
