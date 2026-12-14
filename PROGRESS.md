# PROGRESS / session log

Newest entry at the top. Every AI session: read this first, and append an entry before finishing.
Each entry records the date, what changed, decisions made, and what's next.

## Open tasks / known issues
- [ ] Run `\install_mappings` in-game. `system/mappings/1.21.8/` is empty, and Fabric needs mappings for any `JavaClass` code.
- [ ] `farm.py` imports `from system.lib import minescript`. Switch it to `import minescript`.
- [ ] Existing scripts use `except KeyboardInterrupt` for cleanup, which never runs in Minescript. Migrate them to the
      stop-key + `finally` pattern in `templates/python_script.py`.
- [ ] `farm.py` hardcodes "front" as +z (`pz + 1`). It should use the player's yaw.
- [ ] Upgrade Minescript 5.0b9 → **5.1** in the existing `minescript` profile (`5.1-fabric-1.21.8` is on Modrinth).
      It gains `get_scoreboard()`, `WorldInfo.dimension` and Pyjinn 1.0. Afterwards, update CLAUDE.md §1 and re-run the API diff.
- [ ] The SkyBlock Enhanced profile's `emanAimbot.py` differs from the main profile's copy. It is saved as `archive/emanAimbot_sbe.py`.
      Reconcile the two.

## Script inventory (scripts/)
| Script | Purpose (inferred) |
|---|---|
| eman.py, eman1.py, emanAimbot.py, emanAimbot2.py (+ archive/emanAimbot_sbe.py) | Enderman slayer helpers / aim tracking |
| zombieSlayer.py | finds the nearest zombie, walks to it, aims and attacks |
| fanatic_hunter.py | mob hunter (SkyBlock) |
| farm.py | walks crop rows, breaking blocks |
| fish.py | auto-reels when the "!!!" bite indicator entity appears |
| check_names.py | diagnostic: prints the type and name of nearby endermen |
| test.py | scratch |

---

## 2026-12-14: workspace created
- Fetched minescript.net and the GitHub docs (v5.1 README, pyjinn.md, mappings.md) into `docs/`.
- Wrote `CLAUDE.md` (auto-loaded guide), `docs/quick-reference.md`, `docs/site-overview.md`.
- Found the install: Modrinth profile `minescript`, MC 1.21.8 Fabric, Minescript 5.0b9, Python 3.13.
- Backed up all existing game scripts into `scripts/`. Left out "email spmmaer.py", which isn't a Minescript script.
- Added `templates/` (Python with stop key; Pyjinn with listeners), `tools/deploy.ps1` + `tools/pull.ps1`, and VS Code autocomplete settings.
- Initialized git.
