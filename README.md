# MineScript

Minecraft automation scripts for the [Minescript](https://minescript.net) mod (v5.1, MC 26.4, Fabric), aimed at
Hypixel SkyBlock. The main tools are a Bazaar trading bot (`\bzauto`) and a Garden farming macro (`\farm`)
that hands the game over to the trader every few minutes, so both earn at the same time.

Scripts are written here and copied into the game's `minescript` folder with `tools/deploy.ps1`. In game you
run a script by typing `\<filename>` in chat.

## Start here

| Read | For |
|---|---|
| [docs/farming.md](docs/farming.md) | `\farm`: setup, which crop, gear to buy (with prices and payback times) |
| [docs/bazaar-how-it-works.md](docs/bazaar-how-it-works.md) | Bazaar mechanics, tax, limits, API traps |
| [bazaar/README.md](bazaar/README.md) | the Bazaar planner (plain Python, read-only) that `\bzauto` uses |
| [docs/human-like-input.md](docs/human-like-input.md) | camera, timing and session rules every script follows |
| [docs/quick-reference.md](docs/quick-reference.md) | Minescript API cheat sheet and gotchas |
| [PROGRESS.md](PROGRESS.md) | session log: what changed, decisions, open tasks (newest first) |
| [CLAUDE.md](CLAUDE.md) | machine setup and conventions (for AI assistants, but useful to anyone) |

## Main scripts

### `\farm`: Garden farming + trading
Walks a lane farm with left click held. It turns round at each lane end and warps back with `/warp garden`
after each lap. Every 4-8 minutes it runs one `\bzauto` cycle through `/bz`, and it sells the farmed
crops by sell offer, taking them out of your sacks with `/gfs`. From Garden 5 it also hunts pests: it flies
to each one with your vacuum, then warps back and farms on.

```
\farm setup carrot left        at the first lane start (then set your Garden spawn there)
\farm end                      at the last lane end
\farm solo                     farm only (test one lap first)
\farm run 40m                  farm + trade with a 40m cap   (options: slots N, fixed, hours H)
\farm pests                    what the pest hunter sees (check this near some pests first)
```
Needs an Agronomy Sack plus a Personal Farming Compactor, a Replenish tool, and a Booster Cookie.
Details: [docs/farming.md](docs/farming.md).

### `\bzauto`: Bazaar trader
Buys with buy orders and sells with sell offers. It picks flips and crafts with the planner in `bazaar/`.
It keeps a ledger of what it owns, so it never sells your own items. It relists when outbid or undercut,
Quick Crafts ingredient sets, and checks every confirm screen against the API price.

```
\bzauto dry                    one full cycle that stops at every confirm screen (try this first)
\bzauto run 40m                trade with at most 40m tied up (profit compounds; add "fixed" to stop that)
\bzauto run 40m ah 15m          same, plus AH sniping: every new AH listing is judged within seconds of each API
                               update; a really good deal pulls the trader out of its Bazaar cycle to buy it
                               (at most 15m in AH items). Watch deals without the game: python -m bz.ahflip snipes
\bzauto run 40m ah 15m afk      same; if the watchdog stops it (DM, staff, teleport, menu it didn't open...)
                               it also leaves the server (Disconnect, as in the pause menu)
\bzauto finish                 stop buying, sell what it holds, then stop
\bzauto status                 ledger and realised profit
```

Both stop with **END**. A key press or mouse movement pauses them. Anything they didn't cause (a teleport, a
camera turn, a DM, staff in chat) stops them and sounds an alarm.

### `\visitors`: serve the Garden visitors
Teleports to the barn (`/tptoplot barn`) and walks up to each visitor. It reads the offer, and takes it if the cost is
under 500k and the cost minus the rewards (Garden XP valued at 1.5k, Brass at 2k) is under 150k. Items come from your
sacks (`/gfs`), and any shortfall is bought instantly on the Bazaar. `\farm` runs it every 20-35 minutes. Garden XP is
what unlocks crops, plots and gear.

```
\visitors                      serve everyone waiting        \visitors nobuy   sacks/inventory only
\visitors look                 show the offers, change nothing
```

### `\ahshop`: buy farming gear on the Auction House
Ranks every active BIN listing of the farming gear (armour, Peony/Blossom equipment, Farmer/Rancher's Boots,
vacuums, Mooshroom/Elephant pets, Green Bandana) by Farming Fortune per coin. It reads each item's actual reforge,
recombobulator, Pesterminator level and pet level, and also prices "buy a clean one and apply the best reforge stone
yourself". Then it buys exactly the listings you name, through `/viewauction` (Booster Cookie). Before each click it checks
the item id and the price on screen.

```
\ahshop                        ranked list for your level, numbered   (add "all" for locked gear too)
\ahshop plan 10m               best set, one item per slot, for a budget
\ahshop buy 3 7                buy listings 3 and 7      \ahshop buy plan   buy the whole plan
\ahshop claim                  collect bought items if they weren't collected straight away
```
Offline version: `cd bazaar; python -m bz.ah --plan 10m` (`--all`, `--farming N`, `--garden N`).

### `\ahflip`: Auction House flipping (first version)
It finds Buy It Now listings priced well under what the same item resells for. The value comes from our own sales
history, falling back to sky.coflnet.com's median while ours is short, and is capped at the next listing; profit is
counted after listing fee, duration fee and the 1% tax. It buys through `/viewauction` (item and price checked on
screen), lists as a 48 h BIN just under the next listing (never under cost + 2%), and collects coins or expired
items. Items with extras it can't price (gemstones, attributes, skins...) are never bought.

```
\ahflip scan [budget]          verified flips now, numbered
\ahflip buy 2 5                buy those          \ahflip sell     list what it bought
\ahflip claim                  collect sold/expired auctions      \ahflip status   ledger + profit
\ahflip run 20m [hours H]      the whole loop, at most 20m tied up (try the manual steps first)
```
Keep the sales history running on the PC: `cd bazaar; python -m bz.ahflip collect` (offline scan:
`python -m bz.ahflip scan --budget 20m`).

### Others
| Script | What it does |
|---|---|
| `bazaar.py` | the planner's answers in chat (read-only) |
| `bzgui.py` | library: reads and clicks chest menus and fills signs (used by bzauto) |
| `afkmode.py` | drops video settings while unattended and puts them back after |
| `eman*.py`, `zombieSlayer.py`, `fanatic_hunter.py` | older slayer / mob helpers |
| `fish.py` | reels in when the bite indicator appears |

## Layout

```
scripts/     deployable scripts (file name = in-game command)
docs/        guides and the full Minescript API reference
bazaar/      Bazaar planner + trader logic + tests (plain Python)
farming/     \farm's saved farm and log (created on first setup)
templates/   starting points for new scripts
archive/     old versions, not deployed
tools/       deploy.ps1 (repo -> game), pull.ps1 (game -> repo)
```

## Workflow

```powershell
powershell -File tools/deploy.ps1            # copy scripts/ into the game (-WhatIf for a dry run)
cd bazaar; python -m unittest                # offline tests (bzauto sim, trader, planner, farm sim, ahshop, visitors, ahflip)
```
You can't run the game from here. Scripts are tested in game, and errors show in chat and in
`<profile>/logs/latest.log`.
