# How the Hypixel SkyBlock Bazaar works (reference, 2026-12-14)

Shareable version: https://claude.ai/artifact/B6n8RHyLWFvrDMKryWL6GQ. This file is the local copy for AI sessions.
Hypixel's API and Coflnet history were checked live. Limits and tax-upgrade figures come from community guides
and are marked "reported".

## Model
- A limit order book per stackable item. **Bid** = highest buy order, which is what an instant sell gets.
  **Ask** = lowest sell offer, which is what an instant buy costs. Profit comes from the **spread** between them.
- Example: Enchanted Diamond had bid 1,345.2 and ask 1,348.8 (0.27% spread).

## Four actions
| Action | Price | Filled by | Waits | Taxed |
|---|---|---|---|---|
| Buy order | yours, usually bid+0.1 | others' instant sells | yes | no |
| Sell offer | yours, usually ask−0.1 | others' instant buys | yes | yes (on claim) |
| Instant buy | ask, then worse levels (depth) | existing sell offers | no | no |
| Instant sell | bid, then worse levels | existing buy orders | no | yes |

Orders at the same price fill FIFO, so beating the best price by 0.1 puts you at the front. Big orders fill partially, and you
can claim the filled part. A filled buy order can be "flipped" into a sell offer from the menu (reported).

## Tax (sales only)
Base 1.25%; Bazaar Flipper I 1.125%; II 1.0% (reported). Mayor **Derpy** ("QUAD TAXES") gives 4× (5%). The analyser reads the
mayor from `/v2/resources/skyblock/election` and applies it automatically.

## Limits (reported; all configurable in the analyser)
14 open orders at base (more with upgrades) · 71,680 items per order · 1B coins of open sell offers ·
15B coins of orders placed per day (resets 00:00 GMT; cancelled orders still count) · orders expire after 7 days ·
custom prices limited to roughly 0.5×–2× of the best order.

## API (`GET https://api.hypixel.net/v2/skyblock/bazaar`, no key, ~2,263 products)
| Field | Really means |
|---|---|
| `sell_summary` | BUY ORDERS, highest first, ≤30 levels |
| `buy_summary` | SELL OFFERS, lowest first, ≤30 levels |
| `quick_status.sellMovingWeek` | units instant-SOLD in 7d = the flow that fills **buy orders** |
| `quick_status.buyMovingWeek` | units instant-BOUGHT in 7d = the flow that fills **sell offers** |
| `quick_status.sellPrice/buyPrice` | top-2% weighted averages, not the best price |
| `quick_status.sellOrders/buyOrders` | count of buy orders / sell offers (competition) |

**Gemini's notes got the volume sides backwards.** Product demand for sell offers = `buyMovingWeek`. Ingredient supply for
buy orders = `sellMovingWeek`.

Other free sources: `/v2/resources/skyblock/items` (names, `npc_sell_price`); Coflnet
`https://sky.coflnet.com/api/bazaar/<ID>/history/week` (~2-hourly, 7 days; `buy` = ask, `sell` = bid; `/history/day` is
5-minute points; `/history` is daily back to 2021); NEU repo zip for crafting recipes.

## Economics
`profit = P_sell × units × (1 − tax) − Σ P_buy,i × q_i`. Craft routes: Order→Offer (best margin, slowest), Order→Insta,
Insta→Offer, Insta→Insta (rare arbitrage). Fill time ≈ qty ÷ (flow × your share); keep batches ≤1–2% of weekly flow.
NPC sell price is a floor: if your cost is at or below it, the worst case is breaking even.

## Craft requirements and account limits
- To use the Bazaar you need SkyBlock Level 7.
- Crafting a recipe needs its **collection tier** (e.g. Sand VII for Enchanted Glass) or a **slayer level** (e.g. Enderman 2 for Null
  Ovoid). A few need Crimson Isle reputation. Forge recipes need Heart of the Mountain 2+.
- Craft margins exist partly *because* recipes are locked, so the best ones are often the ones you can't make yet.
  The analyser's `unlocks.json` handles this; see `bazaar/README.md`.
- Bazaar Flipper (Community Shop) reportedly gives +7 order slots per level (14 → 21 → 28) and −0.125% tax per level.
- Book combining (two tier-N books → tier N+1 on an anvil) needs no unlocks. It isn't in the analyser yet.

## Traps (why raw scans lie)
Lowball-bait markets (5-coin bids on million-coin items) · ghost 1-item orders at the top of the book · dead or manipulated
markets (>30% flip, >100% craft) · spikes (live price >2σ above the 7d mean) · transient margins (only exist right now) ·
competition (hundreds of queued orders) · your own size · inventory handling time (35 slots per claim) · locked recipes.
The analyser's filters for each are described in `bazaar/README.md`.
