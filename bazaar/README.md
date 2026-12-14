# Bazaar margin analyser

A read-only Hypixel SkyBlock Bazaar analysis tool. It's a plain Python 3 script that uses only the standard library.
It needs **no API key, no Minecraft and no account**. It never places orders. It only reads public prices and does the maths.

## Commands (run from this folder)

```powershell
python bazaar_analyser.py flips                         # best buy-order -> sell-offer flips
python bazaar_analyser.py flips --capital 300m --top 40 --sort margin
python bazaar_analyser.py flips --search gemstone --csv flips.csv
python bazaar_analyser.py crafts                        # buy ingredients by order, craft, sell by offer
python bazaar_analyser.py crafts --buy instant --sell instant   # fast/instant craft flips
python bazaar_analyser.py item ENCHANTED_DIAMOND        # order book + flip + recipe maths for one item
python bazaar_analyser.py flips --watch 60              # live view, refreshes every 60s
python -m unittest -v                                   # offline tests of the maths
```

Common options: `--capital 300m` (default 300m), `--tax 1.25` (%; lower it if you have the Bazaar Flipper upgrade),
`--share 5` (% of daily volume you expect to capture), `--show-suspicious`, `--refresh`.

## How the numbers work

- **Bid** = highest buy order (what an instant-sell gets). **Ask** = lowest sell offer (what an instant-buy costs).
  Hypixel's API names these the other way round (`sell_summary` holds the buy orders); the tool handles this.
- **Flip:** buy order at `bid + 0.1`, sell offer at `ask - 0.1`. Profit/unit = `sell × (1 - tax) - buy`.
- **Vol/day** = `min(7-day instant-sold, 7-day instant-bought) / 7`. Both legs have to fill, so the slower one limits you.
- **Est profit/day** = `min(Vol/day × share, capital / price) × profit/unit`. Treat it as a rough ceiling: undercutting,
  order limits and price moves all reduce it.
- **Crafts:** cost = Σ ingredient qty × price (bid + 0.1 for orders, ask for instant); revenue = product price × (1 - tax) × output count.
  Crafts/day is limited by the slowest ingredient or by the product's volume.
- **Hidden by default:** flips with margin > 30% and crafts with ROI > 100%. These are almost always dead or manipulated markets,
  or bad recipe data. Use `--show-suspicious` to see them.
- **Orders** column = number of competing orders on both sides (higher = more undercutting).

## Data sources and caching (`.cache/`, git-ignored)

| Data | Source | Refreshed |
|---|---|---|
| Prices and volumes | `https://api.hypixel.net/v2/skyblock/bazaar` | every run (20s cache) |
| Item names | `https://api.hypixel.net/v2/resources/skyblock/items` | every 24h |
| Crafting recipes | NotEnoughUpdates-REPO (GitHub zip, ~23 MB) | every 7 days |

Only crafting-table recipes are used (no forge, NPC shop or drops). Many need a collection unlock. NEU data is community-maintained,
so double-check a recipe in-game before committing big money.

If you ever hit API rate limits or want authenticated endpoints, you can get a key from the Hypixel developer dashboard.
This tool doesn't need one.
