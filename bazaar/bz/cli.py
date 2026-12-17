"""Command-line interface. Run via ../bazaar_analyser.py"""
from __future__ import annotations

import argparse
import math
import sys
import time

from . import execution, scan
from .data import ingame_names, load_bazaar, load_items, load_mayor, load_recipes
from .unlocks import fmt_reqs, import_unlocks, load_unlocks, read_key, split_recipes, unlock_value
from .engine import Context, Settings, enumerate_chains, enumerate_opportunities
from .fmt import fmt, fmt_hours, fmt_price, parse_amount, pct, print_table, trunc, write_csv
from .history import compute_trend, fetch_week
from .planner import build_plan, simulate_growth, with_trends

FLIPPER_TAX = {0: 1.25, 1: 1.125, 2: 1.0}


# ------------------------------------------------------------------ shared setup

def account_defaults(a) -> None:
    """Fill --capital / --flipper from the account saved by import-unlocks when not given."""
    acct = load_unlocks(a.unlocks).account
    if a.capital is None:
        a.capital = float(acct.get("coins") or parse_amount("300m"))
    if a.flipper is None:
        a.flipper = int(acct.get("bazaar_flipper", 0))
    if acct and not acct.get("cookie_buff", True) and a.cmd in ("plan", "grow"):
        print("(no Booster Cookie active: you'll need to trade at the Hub Bazaar in person)", file=sys.stderr)


def resolve_tax(a) -> None:
    base = a.tax if a.tax is not None else FLIPPER_TAX[a.flipper]
    a.mayor = None if a.no_mayor else load_mayor(a.refresh)
    mult = a.mayor.tax_multiplier if a.mayor else 1.0
    a.tax_eff = base * mult / 100


def header(updated: float, a, extra: str = "") -> None:
    age = time.time() - updated if updated else 0
    mayor = ""
    if a.mayor:
        mayor = f" ({a.mayor.name}{', QUAD TAX x4!' if a.mayor.tax_multiplier > 1 else ''})"
    print(f"Bazaar data {time.strftime('%H:%M:%S', time.localtime(updated))} ({age:.0f}s old) | "
          f"tax {a.tax_eff * 100:g}%{mayor} | capital {fmt(a.capital)} | market share {a.share:g}%{extra}\n")


def settings_from(a) -> Settings:
    return Settings(tax=a.tax_eff, share=a.share / 100, max_hours=a.max_hours, slots=a.slots or 14 + 7 * a.flipper,
                    risk_aversion=a.risk, max_cycles_per_day=a.cycles_per_day,
                    max_position_frac=a.max_position / 100, min_roi=a.min_roi / 100,
                    use_trends=not a.no_trends, allow_suspicious=a.show_suspicious,
                    min_leg_coins_day=a.min_daily_coins)


def usable_recipes(a, quiet: bool = False) -> list[dict]:
    """Recipes your account can craft (per unlocks.json), plus anvil book combines (unless --no-anvil)."""
    unl = load_unlocks(a.unlocks, a.all_unlocked)
    allowed, locked = split_recipes(load_recipes(a.refresh), unl)
    books = []
    if not getattr(a, "no_anvil", False):
        from . import anvil
        products, _ = load_bazaar(a.refresh)
        books = anvil.recipes(products, anvil.load_table_max(a.refresh), anvil.load_learned())
    if not quiet:
        print(f"(unlocks: {unl.source}; {len(allowed)} craftable recipes, {len(locked)} locked"
              f"{f', + {len(books)} anvil book combines' if books else ''}. "
              f"See: python bazaar_analyser.py unlocks)", file=sys.stderr)
    return allowed + books


def exec_costs(products, names) -> dict:
    """Per-item execution costs measured from the auto-trader's fills (bz/execution.py); {} without a trader.log."""
    shown = dict(names)
    ingame_names(shown, products)
    model = execution.load(shown)
    if not model.fills:
        return {}
    print(f"(execution costs from {len(model.fills):,} trader fills: unseen items buy +{model.buy_adj(''):.2%}, "
          f"sell {model.sell_adj(''):.2%}; --no-execution to plan at the quoted spread)", file=sys.stderr)
    return model.adjustments(shown)


def cmd_execution(a) -> None:
    products, _ = load_bazaar(a.refresh)
    names, _ = load_items(a.refresh)
    shown = dict(names)
    ingame_names(shown, products)
    print(execution.report(execution.load(shown, max_age_s=0), top=a.top))


def load_context(a, capitals: list[float]):
    products, updated = load_bazaar(a.refresh)
    names, npc = load_items(a.refresh)
    recipes = usable_recipes(a)
    ctx = Context(products, names, npc, {}, settings_from(a))
    if not getattr(a, "no_execution", False):
        ctx.settings.execution = exec_costs(products, names)
    opps = enumerate_opportunities(products, recipes)
    if getattr(a, "chains", False):
        opps += enumerate_chains(products, recipes)
    if ctx.settings.use_trends:
        print("(checking 7-day price history for the shortlist via Coflnet...)", file=sys.stderr)
    opps, ctx = with_trends(ctx, opps, capitals, a.refresh)
    return ctx, opps, updated


# ------------------------------------------------------------------ plan / grow

def describe(p, names) -> str:
    o, n = p.opp, p.n
    if o.kind == "flip":
        return (f"buy order {n:,}x @ {fmt_price(p.buy_prices[o.output])}  ->  "
                f"sell offer {p.units_out:,}x @ {fmt_price(p.sell_price)}")
    verb = "buy order" if o.buy == "order" else "instant-buy"
    legs = ", ".join(f"{n * q:,}x {names.get(i)} @ {fmt_price(p.buy_prices[i])}" for i, q in o.inputs)
    sell = "sell offer" if o.sell == "offer" else "instant-sell"
    steps = "".join(f"craft {n * c:,}x {names.get(i)}  ->  " for i, c, *_ in o.steps)
    return f"{verb} {legs}  ->  {steps}craft {n:,}x  ->  {sell} {p.units_out:,}x @ {fmt_price(p.sell_price)}"


def cmd_plan(a) -> None:
    ctx, opps, updated = load_context(a, [a.capital])
    s = ctx.settings
    plan, ranked = build_plan(ctx, opps, a.capital)
    trends = f" | trends: {len(ctx.trends)} items" if s.use_trends else " | trends: off"
    header(updated, a, f" | cycle <= {a.max_hours:g}h | {s.slots} slots{trends}")
    if not plan:
        print("No viable positions with these settings. Try --max-hours 24, --share 10 or --min-roi 1.")
        return
    plan.sort(key=lambda p: p.daily_profit(s), reverse=True)
    print_table(
        ["#", "Item", "Route", "Batch", "Capital", "Exp profit", "ROI/cycle", "Cycle", "Cycles/day", "Profit/day", "Flags"],
        [[str(i + 1), trunc(p.name, 26), p.opp.route, f"{p.n:,}" + (f"x{p.opp.count}" if p.opp.count > 1 else ""),
          fmt(p.cost), fmt(p.score), pct(p.roi), fmt_hours(p.hours), f"{p.cycles_per_day(s):.1f}",
          fmt(p.daily_profit(s)), " ".join(p.flags)] for i, p in enumerate(plan)],
        right_from=3)
    used = sum(p.cost for p in plan)
    daily = sum(p.daily_profit(s) for p in plan)
    print(f"\nCapital used {fmt(used)} of {fmt(a.capital)} ({used / a.capital:.0%}) | "
          f"order slots {sum(p.slots for p in plan)}/{s.slots} | "
          f"expected profit/day ~{fmt(daily)} ({daily / a.capital:.1%} of bankroll/day, risk-adjusted)")
    if daily > 0 and a.capital > 0:
        r = daily / a.capital
        print(f"If that rate held: 2x in ~{math.log(2) / math.log(1 + r):.0f} days "
              f"(but returns shrink as you grow; see the 'grow' command)")
    print("\nHOW TO RUN IT")
    for i, p in enumerate(plan, 1):
        print(f"{i:>2}. {p.name} [{p.opp.route}]: {describe(p, ctx.names)}")
        print(f"    buy fill ~{fmt_hours(p.buy_hours)}, sell fill ~{fmt_hours(p.sell_hours)}; "
              f"profit if prices hold {fmt(p.profit)}, trend-adjusted {fmt(p.exp_profit)}, 1-sigma risk {fmt(p.risk)}")
    if a.alternatives:
        chosen = {p.opp.output for p in plan}
        alts = [p for p in ranked if p.opp.output not in chosen][: a.alternatives]
        print("\nNEXT BEST (not chosen: capital/slots/diversification)")
        for p in alts:
            print(f"  - {p.name} [{p.opp.route}] daily ROI {pct(p.daily_roi(s))}, cycle {fmt_hours(p.hours)} {' '.join(p.flags)}")
    print("\nFlags: SPIKE price unusually high now (we priced at its 7d median) | RISING/FALLING 7d trend | "
          "VOLATILE >15%/day | DEMAND-DOWN buyers shrinking | TRANSIENT today's margin is >2x its 7-day norm (we used the norm) | "
          "NPC-SAFE can't lose (NPC floor >= cost) | NO-HISTORY no trend data")
    if a.csv:
        write_csv(a.csv, [dict(item=p.name, route=p.opp.route, batch=p.n, capital=p.cost, exp_profit=p.score,
                               roi=p.roi, hours=p.hours, profit_day=p.daily_profit(s), steps=describe(p, ctx.names),
                               flags=" ".join(p.flags)) for p in plan])


def cmd_grow(a) -> None:
    capitals = [a.capital]
    c = a.capital
    while c < a.target:
        c *= 4
        capitals.append(min(c, a.target))
    ctx, opps, updated = load_context(a, capitals)
    header(updated, a, f" | target {fmt(a.target)} | cycle <= {a.max_hours:g}h")
    rows = simulate_growth(ctx, opps, a.capital, a.target, a.days)
    shown = rows if len(rows) <= 40 else rows[:15] + rows[-25:]
    print_table(["Day", "Capital", "Profit/day", "Daily %", "Deployed", "Positions", "Biggest earners"],
                [[str(r.day), fmt(r.capital), fmt(r.profit), pct(r.profit / r.capital) if r.capital else "-",
                  fmt(r.used), str(r.positions), trunc(r.top, 60)] for r in shown],
                right_from=1)
    last = rows[-1] if rows else None
    if last and last.capital >= a.target:
        print(f"\nReaches {fmt(a.target)} in ~{last.day - 1} days at today's prices (risk-adjusted, "
              f"{a.cycles_per_day:g} cycles/day max).")
    elif last:
        print(f"\nAfter {last.day} days: {fmt(last.capital + last.profit)}. Target not reached in {a.days} days.")
    print("Assumes today's market every day. Real results vary: competition, price moves and your own impact "
          "all reduce it. Re-run 'plan' each session instead of following this blindly.")


# ------------------------------------------------------------------ trend / item / quick scans

def cmd_trend(a) -> None:
    pid = a.product_id.upper()
    names, _ = load_items(a.refresh)
    tr = compute_trend(fetch_week(pid, a.refresh))
    if tr is None:
        print(f"No history for {pid} (check the ID with: item {a.product_id})")
        return
    print(f"{names.get(pid)}  [{pid}]  {tr.points} points over {tr.days:.1f} days (Coflnet)\n")
    rows = []
    for label, st in (("Instant-buy / ask", tr.ask), ("Instant-sell / bid", tr.bid)):
        rows.append([label, fmt_price(st.now), fmt_price(st.median), f"{st.slope_pct_day:+.2f}%",
                     f"{st.r2:.2f}", f"{st.vol_pct_day:.1f}%", f"{st.z:+.1f}", f"{st.change_24h_pct:+.1f}%"])
    print_table(["Series", "Now", "7d median", "Trend/day", "Fit R2", "Vol/day", "Z", "24h"], rows)
    print(f"\nDemand (7d instant-buy volume) {tr.demand_change_pct:+.1f}% over the window; "
          f"supply (instant-sell volume) {tr.supply_change_pct:+.1f}%")
    print("Fit R2 near 1 = steady trend you can lean on; near 0 = noise. Z > 2 = spiking (likely to fall back).")


def cmd_flips(a) -> None:
    products, updated = load_bazaar(a.refresh)
    names, _ = load_items(a.refresh)
    flips = scan.compute_flips(products, names, tax=a.tax_eff, share=a.share / 100, capital=a.capital,
                               min_daily_coins=a.min_daily_coins, min_price=a.min_price, max_price=a.max_price,
                               search=a.search, show_suspicious=a.show_suspicious)
    key = {"profit": lambda f: f.est_profit_day, "margin": lambda f: f.margin_pct,
           "unit": lambda f: f.profit_unit, "volume": lambda f: f.daily_coins}[a.sort]
    flips.sort(key=key, reverse=True)
    header(updated, a)
    print_table(
        ["#", "Item", "Buy order", "Sell offer", "Profit/u", "Margin", "Vol/day", "Coins/day", "Orders", "Units/day", "Est profit/day"],
        [[str(i + 1), trunc(f.name, 30) + f.flag, fmt_price(f.buy_at), fmt_price(f.sell_at), fmt_price(f.profit_unit),
          f"{f.margin_pct:.1f}%", fmt(f.daily_units), fmt(f.daily_coins), str(f.competition),
          fmt(f.est_units_day), fmt(f.est_profit_day)] for i, f in enumerate(flips[: a.top])],
        right_from=2)
    print(f"\n{len(flips)} profitable flips." + (" '!' = margin over 30%: often thin or manipulated."
          if a.show_suspicious else " Margins over 30% hidden (usually dead/manipulated); --show-suspicious shows them."))
    print("Quick top-of-book scan. For sizing, depth, trends and a full allocation use: plan --capital <amount>")
    if a.csv:
        write_csv(a.csv, flips)


def cmd_crafts(a) -> None:
    products, updated = load_bazaar(a.refresh)
    names, _ = load_items(a.refresh)
    crafts = scan.compute_crafts(products, names, usable_recipes(a), tax=a.tax_eff, share=a.share / 100,
                                 capital=a.capital, buy_mode=a.buy, sell_mode=a.sell,
                                 min_profit_day=a.min_profit_day, search=a.search,
                                 show_suspicious=a.show_suspicious)
    key = {"profit": lambda c: c.est_profit_day, "roi": lambda c: c.roi_pct, "unit": lambda c: c.profit_craft}[a.sort]
    crafts.sort(key=key, reverse=True)
    header(updated, a)
    print(f"Buying ingredients by {'BUY ORDER' if a.buy == 'order' else 'INSTANT BUY'}, "
          f"selling by {'SELL OFFER' if a.sell == 'offer' else 'INSTANT SELL'}.\n")
    print_table(
        ["#", "Product", "Ingredients (per craft)", "Cost", "Revenue", "Profit/craft", "ROI", "Crafts/day", "Est profit/day", "Instant-both"],
        [[str(i + 1), trunc(c.name, 28) + c.flag + (f" x{c.count}" if c.count > 1 else ""), trunc(c.ingredients, 38),
          fmt(c.cost), fmt(c.revenue), fmt(c.profit_craft), f"{c.roi_pct:.1f}%", fmt(c.crafts_day),
          fmt(c.est_profit_day), fmt(c.instant_profit_craft)] for i, c in enumerate(crafts[: a.top])],
        right_from=3)
    print(f"\n{len(crafts)} profitable crafts." + (" '!' = ROI over 100%: probably bad data or a dead market."
          if a.show_suspicious else " ROI over 100% hidden; --show-suspicious shows them."))
    print("Recipes from the NEU repo; many need a collection unlock. Full sizing/trends/allocation: plan --capital <amount>")
    if a.csv:
        write_csv(a.csv, crafts)


def cmd_item(a) -> None:
    products, updated = load_bazaar(a.refresh)
    names, npc = load_items(a.refresh)
    pid = a.product_id.upper()
    if pid not in products:
        matches = [p for p in products if a.product_id.lower() in (p + " " + names.get(p)).lower()]
        if len(matches) == 1:
            pid = matches[0]
        else:
            print(f"No product '{a.product_id}'." + (f" Did you mean: {', '.join(matches[:15])}" if matches else ""))
            return
    p = products[pid]
    header(updated, a)
    print(f"{names.get(pid)}  [{pid}]" + (f"   NPC sell price: {fmt_price(npc[pid])}" if pid in npc else ""))
    print(f"  instant-buy (lowest offer): {fmt_price(p.ask) if p.ask else '-'}   "
          f"instant-sell (highest order): {fmt_price(p.bid) if p.bid else '-'}")
    print(f"  7d instant-bought: {fmt(p.bought_week)}   7d instant-sold: {fmt(p.sold_week)}   "
          f"buy orders: {p.bid_orders}   sell offers: {p.ask_orders}\n")

    def level(side, i):
        if i >= len(side):
            return ["", "", ""]
        return [fmt_price(side[i]["pricePerUnit"]), fmt(side[i]["amount"]), str(side[i]["orders"])]
    depth_n = max(len(p.bids[:5]), len(p.asks[:5]))
    print_table(["Buy orders (price)", "amount", "orders", "Sell offers (price)", "amount ", "orders "],
                [level(p.bids, i) + level(p.asks, i) for i in range(depth_n)], right_from=0)
    f = scan.compute_flips({pid: p}, names, tax=a.tax_eff, share=a.share / 100, capital=a.capital)
    print("\nFlip: " + (f"buy order {fmt_price(f[0].buy_at)} -> sell offer {fmt_price(f[0].sell_at)} = "
                         f"{fmt_price(f[0].profit_unit)}/unit ({f[0].margin_pct:.2f}%) after tax"
                         if f else "no profitable spread right now"))
    unl = load_unlocks(a.unlocks, a.all_unlocked)
    for r in [r for r in load_recipes(a.refresh) if r["output"] == pid]:
        miss = unl.missing(r)
        status = f"LOCKED, needs {fmt_reqs(miss)}" if miss else (
            f"unlocked ({fmt_reqs(r.get('requires'))})" if r.get("requires") else "no requirement")
        print(f"Recipe [{status}]")
        for mode in (("order", "offer"), ("instant", "instant")):
            for x in scan.compute_crafts(products, names, [r], tax=a.tax_eff, share=a.share / 100,
                                         capital=a.capital, buy_mode=mode[0], sell_mode=mode[1]):
                print(f"  Craft ({mode[0]}/{mode[1]}): {x.ingredients} -> cost {fmt(x.cost)}, "
                      f"revenue {fmt(x.revenue)}, profit {fmt(x.profit_craft)} ({x.roi_pct:.1f}%)")
    print(f"\nPrice trend: python bazaar_analyser.py trend {pid}")


def cmd_unlocks(a) -> None:
    products, updated = load_bazaar(a.refresh)
    names, _ = load_items(a.refresh)
    unl = load_unlocks(a.unlocks, a.all_unlocked)
    allowed, locked = split_recipes(load_recipes(a.refresh), unl)
    header(updated, a)
    print(f"Unlocks from {unl.source}: {len(allowed)} recipes craftable, {len(locked)} locked.\n")
    rows = unlock_value(products, names, locked, unl, tax=a.tax_eff, share=a.share / 100, capital=a.capital)
    print_table(["#", "You need", "Best craft it opens", "Est profit/day", "Recipes"],
                [[str(i + 1), trunc(g["needs"], 44), trunc(g["best"], 32), fmt(g["profit_day"]), str(g["recipes"])]
                 for i, g in enumerate(rows[: a.top])], right_from=3)
    print("\nEst profit/day is the quick-scan figure (order->offer, top of book). Edit unlocks.json with what you "
          "have,\nthen plan/crafts only use recipes you can make.")


def cmd_import(a) -> None:
    key = read_key(a.key)
    if not key:
        print("Need a Hypixel API key: get one at https://developer.hypixel.net, then run once with --key YOUR_KEY "
              "(saved to bazaar/hypixel_key.txt, git-ignored).")
        return
    out, warnings = import_unlocks(a.player, a.profile, key)
    for w in warnings:
        print("WARNING:", w)
    ac = out["account"]
    print(f"Account: {fmt(ac['coins'])} coins (purse {fmt(ac['purse'])}, bank {fmt(ac['bank'])}), Bazaar Flipper "
          f"{ac['bazaar_flipper']}, cookie {'on' if ac['cookie_buff'] else 'off'}, SkyBlock level {ac['skyblock_level']}")
    sl = ", ".join(f"{k} {v}" for k, v in out["slayers"].items())
    got = sum(1 for v in out["collections"].values() if v > 0)
    print(f"Imported {a.player} / {out['_imported']['profile']}: {got} collections/skills above 0; slayers: {sl}; "
          f"rep: Mage {out['reputation']['Mage']:,}, Barbarian {out['reputation']['Barbarian']:,}")
    print("Saved to unlocks.json. Next: python bazaar_analyser.py unlocks   (or plan --capital 10m)")


# ------------------------------------------------------------------ argparse

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("money & account")
    g.add_argument("--capital", type=parse_amount, default=None,
                   help="your bankroll, e.g. 10m (default: your coins from the last import-unlocks, else 300m)")
    g.add_argument("--flipper", type=int, choices=[0, 1, 2], default=None,
                   help="Bazaar Flipper upgrade level -> tax 1.25%% / 1.125%% / 1%% (default: from import, else 0)")
    g.add_argument("--tax", type=float, default=None, help="override base tax %% (mayor multiplier still applies)")
    g.add_argument("--no-mayor", action="store_true", help="don't check the current mayor (Derpy = 4x tax)")
    g.add_argument("--share", type=float, default=5, help="%% of each item's market flow you expect to win (default 5)")
    g.add_argument("--refresh", action="store_true", help="ignore caches and re-download")
    g.add_argument("--watch", type=int, default=0, metavar="SECONDS", help="re-run every N seconds (min 20)")
    g.add_argument("--unlocks", default=None, metavar="FILE",
                   help="your collections/slayers/reputation (default bazaar/unlocks.json)")
    g.add_argument("--all-unlocked", action="store_true", help="ignore craft requirements")

    planning = argparse.ArgumentParser(add_help=False)
    g = planning.add_argument_group("planning")
    g.add_argument("--max-hours", type=float, default=12, help="longest acceptable cycle: buy fill + craft + sell fill (default 12)")
    g.add_argument("--slots", type=int, default=None,
                   help="concurrent Bazaar orders (default 14 + 7 per --flipper level: 14/21/28)")
    g.add_argument("--risk", type=float, default=0.5, help="risk aversion: 0 = ignore volatility, 1 = cautious (default 0.5)")
    g.add_argument("--cycles-per-day", type=float, default=4, help="how often per day you'll re-run positions (default 4)")
    g.add_argument("--max-position", type=float, default=25, help="max %% of capital in one position (default 25)")
    g.add_argument("--min-roi", type=float, default=2, help="min risk-adjusted return per cycle, %% (default 2)")
    g.add_argument("--no-trends", action="store_true", help="skip price-history checks (faster, less safe)")
    g.add_argument("--min-daily-coins", type=parse_amount, default=parse_amount("5m"),
                   help="each leg must trade at least this many coins/day at our price (default 5m)")
    g.add_argument("--chains", action="store_true",
                   help="also consider multi-step crafts (craft an ingredient yourself when that's cheaper than buying it)")
    g.add_argument("--no-anvil", action="store_true",
                   help="leave out anvil book combines (2x level N -> N+1 with /av; needs the Booster Cookie)")
    g.add_argument("--show-suspicious", action="store_true",
                   help="allow flips >30%%/cycle and crafts >100%%/cycle (usually fake/dead markets)")
    g.add_argument("--no-execution", action="store_true",
                   help="plan at the quoted spread, ignoring the execution costs measured from trader.log")

    ap = argparse.ArgumentParser(description="Hypixel SkyBlock Bazaar analyser (read-only). See README.md.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", parents=[common, planning], help="best portfolio of flips/crafts for your capital")
    p.add_argument("--alternatives", type=int, default=5, help="also list N runner-ups (default 5)")
    p.add_argument("--csv")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("grow", parents=[common, planning], help="simulate compounding from --capital to --target")
    p.add_argument("--target", type=parse_amount, default=parse_amount("300m"))
    p.add_argument("--days", type=int, default=90)
    p.set_defaults(func=cmd_grow)

    p = sub.add_parser("trend", parents=[common], help="7-day price/volume trend for one product")
    p.add_argument("product_id")
    p.set_defaults(func=cmd_trend)

    f = sub.add_parser("flips", parents=[common], help="quick scan: buy-order/sell-offer flips")
    f.add_argument("--top", type=int, default=25)
    f.add_argument("--sort", choices=["profit", "margin", "unit", "volume"], default="profit")
    f.add_argument("--min-daily-coins", type=parse_amount, default=parse_amount("10m"))
    f.add_argument("--min-price", type=parse_amount, default=0)
    f.add_argument("--max-price", type=parse_amount, default=float("inf"))
    f.add_argument("--search", default="")
    f.add_argument("--show-suspicious", action="store_true")
    f.add_argument("--csv")
    f.set_defaults(func=cmd_flips)

    c = sub.add_parser("crafts", parents=[common], help="quick scan: craft flips")
    c.add_argument("--top", type=int, default=25)
    c.add_argument("--sort", choices=["profit", "roi", "unit"], default="profit")
    c.add_argument("--buy", choices=["order", "instant"], default="order")
    c.add_argument("--sell", choices=["offer", "instant"], default="offer")
    c.add_argument("--min-profit-day", type=parse_amount, default=parse_amount("100k"))
    c.add_argument("--search", default="")
    c.add_argument("--show-suspicious", action="store_true")
    c.add_argument("--csv")
    c.set_defaults(func=cmd_crafts)

    u = sub.add_parser("unlocks", parents=[common], help="which missing collections/slayers would earn most")
    u.add_argument("--top", type=int, default=25)
    u.set_defaults(func=cmd_unlocks)

    im = sub.add_parser("import-unlocks", parents=[common], help="fill unlocks.json from your Hypixel profile (needs an API key)")
    im.add_argument("player")
    im.add_argument("profile", nargs="?", default=None, help="profile name, e.g. Kiwi (default: selected profile)")
    im.add_argument("--key", default=None, help="Hypixel API key (saved for next time)")
    im.set_defaults(func=cmd_import)

    x = sub.add_parser("execution", parents=[common],
                       help="the auto-trader's execution quality: quoted vs realised spread, adverse selection")
    x.add_argument("--top", type=int, default=30)
    x.set_defaults(func=cmd_execution)

    i = sub.add_parser("item", parents=[common], help="order book + flip/craft maths for one product")
    i.add_argument("product_id")
    i.set_defaults(func=cmd_item)
    return ap


def main(argv=None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    a = build_parser().parse_args(argv)
    account_defaults(a)
    resolve_tax(a)
    if not a.watch:
        a.func(a)
        return
    interval = max(20, a.watch)
    try:
        while True:
            print("\033[2J\033[H", end="")
            a.func(a)
            a.refresh = False
            print(f"\n(refreshing every {interval}s, Ctrl+C to stop)")
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
