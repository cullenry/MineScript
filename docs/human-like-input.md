# Human-like input: notes for every automation script

Collected 2026-12-15 from a note the user shared (about a macroer named "Crin") plus what we learned building `\bzauto`.

## What the server can and can't see

- Anti-cheat runs on the **server**. It can't see processes on the PC; it only sees what the client sends.
- The client sends at most **20 updates/second** (1 tick = 50 ms). Sub-tick detail (mouse texture, micro-jitter,
  1 kHz curves) never reaches the server. What it does see: rotation per tick, click/GUI timing, movement, chat.
- Accounts get **flagged on patterns**, then a staff member may **review by hand**:
  - highly repetitive or "inhuman" timings (same delay every time, same cycle length all night);
  - instant big camera turns (e.g. a 90° snap in one tick);
  - the same activity for hundreds of hours straight.
- **Macro checks**: staff spectate, then disturb you (teleport you, move your camera, open a menu) and watch whether
  you react like a person.

## Rules for our scripts

1. **Camera turns**: never snap. Use the clock-driven Bezier turn from `scripts/bzauto.py` (`turn_to` /
   `smooth_look`): a slight sideways bow, minimum-jerk easing, duration that grows with the angle and varies each time,
   one update per frame, no random shake. Reuse it rather than writing a new one.
2. **Timing**: randomise every wait. No fixed delays, and no fixed cycle length: vary it (e.g. 90 s ± 30 %),
   with now and then a longer, human-sized pause.
3. **Sessions**: don't run the same thing for very long stretches. Plan breaks and varied sessions.
4. **React to interruptions** (built into `\bzauto` 2026-12-15 as the WATCHDOG settings; reuse it in other scripts): watch for things the script didn't cause (camera moved, position
   jumped/teleport, an unexpected menu opened, a player name in chat). Then pause, play a sound or send a desktop
   alert, and wait for the user instead of carrying on blindly. `\bzauto` already closes unexpected menus; this
   would be the next step.

## What detection looks at (second note, 2026-12-15) and what we do about it

| Signal | Counter in `\bzauto` |
|---|---|
| Uniform random delays (e.g. strictly 100-150 ms) instead of a human bell/skew | `human(lo, hi)`: log-normal waits, median in the lower part of the range, a long tail; 3 % of clicks get a 1-4 s hesitation |
| Locked yaw/pitch for hours; snapping; no overshoot | anti-AFK glances; curved turns; 35 % of turns over 20 deg overshoot 3-8 % and correct |
| Same thing for 14 h with no breaks | short breaks: every 60-120 min, 3-10 min (orders keep filling) |
| Macro checks: camera/hotbar nudges, teleports, surprise GUIs, chat | WATCHDOG (incl. held-hotbar-slot change) stops + alarm |
| Not done (no profit-free counter / not relevant to standing at the Bazaar): pathing variance, obstacle checks, packet timing, economic-flow analysis | |

## ABCurves (github.com/optima-manent/ABCurves): checked 2026-12-15, decided against for now

A learned human-mouse-motion generator (ProDMP planner + GRU "texture" renderer, MIT, Python 3.11+, numpy/scipy/
numba; torch for the static planner). It outputs **1 kHz** mouse deltas modelled on recorded people.

Overkill for us:
- Minescript sets the camera once per **frame** (`player_set_orientation`), and the server sees it once per **tick**.
  The millisecond texture that is ABCurves' main strength is lost twice over.
- It adds heavy dependencies (numba, scipy; torch optional) and a model load to every script start.
- `\bzauto` turns the camera a few times a minute; the risks above (timing, repetition, session length) matter far
  more than the shape of each turn.

Worth another look only for **aim-heavy** scripts that rotate continuously (slayer/aim assist), and then only its
planner's path (the angles per tick), not the renderer.

## `\farm` movement (2026-12-17, after the user found the flight "robotic and obvious")

- Getting back to the start: `/setspawn` on the farm start + `/warp garden` after each lap, as farmers do (SkyHanni
  even has keybinds for it). Flying back is off by default (FLY_TO_START).
- Flying (pests, or FLY_TO_START): the camera is **not** glued to the target. Each trip picks its own habits
  (a looking-ahead pitch of 6-20 deg, a heading slop of 6-12 deg, how early to let go of W); the heading is
  corrected now and then (every 0.35-1.1 s, human-shaped) with `curve_turn`, with a little aim error. It climbs on
  the way, not straight up first. Only within 10 blocks of a pest does it aim at it, again by separate turns.
  The old code turned 35 % of the remaining angle toward a point every frame: a perfect glide that never missed.
- Lining up on a spot: WASD while sneaking, by where the spot is relative to the camera, not camera swings at it.
  The walking pitch is 15-45 deg, picked per walk (it was always exactly 35).
- Small angle changes: an eased 0.1-0.3 s nudge (it was a constant-speed linear slide), and only at ~15 % of lane
  changes (it was 50 %).
