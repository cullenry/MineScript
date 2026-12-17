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

## Spread economics (quoted vs effective spread)
A flipper is a market maker: you post a bid and an offer and earn the gap. The **quoted** spread (best offer − top
bid, after tax) is an upper bound. What you actually keep is the **effective** spread, which is smaller for four reasons:

1. **Adverse selection.** A resting bid is a free option for everyone else. Sellers fill it exactly when they expect
   the price to fall, so the bid that fills is, on average, a slightly bad trade (*markout* = your list price after the
   fill vs the sell price you planned on). Defences: re-check the margin against the live ask every cycle, and drop a
   bid before its margin reaches zero (`TraderSettings.keep_margin_frac`: kept only while ≥ half of `min_margin`).
2. **Queue position.** The Bazaar fills best price first, then oldest first. Being outbid by 0.1 means zero fills
   until the orders ahead are gone. But if those orders clear in a few minutes at the item's normal flow, waiting
   beats relisting: a relist gives up 0.1+ a unit, costs a cooldown and invites the next undercut
   (`queue_wait_min` = 4 min, at most `QUEUE_WAIT_MAX_S` = 10 min in total).
3. **Price wars.** Outbid chasing raises what you pay (*chase*), and undercut chasing lowers what you get (*slip*).
4. **Inventory risk.** Stock you hold can move against you; the longer it sits, the more it costs. The planner charges
   volatility × √(holding time). The sell floor steps down from +1% to break-even to a capped loss over time.

Measured from the trader's own fills (`python bazaar_analyser.py execution`, or `\bzauto exec`). At 2026-12-17:
1,054 fills and 880m coins, all from flips. Quoted margin 11.07%, realised 10.76%, so it **kept 97% of the quoted spread**.
Buy chase was +0.28% and sell slip −0.28%. 84% of the coins sold within 30 min. Stock held 8–24 h realised 8.2%
against 11.7% quoted, with 5% of those slices at a loss. Bids that rested 4 h+ before filling did worse than fast fills.
The planner now plans every order leg at these measured costs instead of the quoted price: buy × (1 + chase),
sell × (1 + markout + slip). Each item's estimate is shrunk toward the all-item average, weighted by 20m coins of its own
fills, and only the costly side is applied. See `bazaar/bz/execution.py`.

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
