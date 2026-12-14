"""\\bazaar: the Bazaar analyser in chat (read-only; reads Hypixel's public Bazaar API).

Usage (in-game chat):
  \\bazaar                       -> plan for your coins (purse + bank from the last import; else 10m)
  \\bazaar plan 50m              -> best positions for a 50m bankroll, with the exact orders to place
  \\bazaar item enchanted_coal   -> best prices, volumes, flip + recipe maths for one item
  \\bazaar trend enchanted_coal  -> 7-day price trend
  \\bazaar flips                 -> top quick flips
  \\bazaar unlocks               -> which collections/slayers would open the best crafts (edit bazaar/unlocks.json)
  \\bazaar help

The analyser code lives in the MineScript workspace (bazaar/). This script just runs it and formats the output for chat.
Set the BZ_ANALYSER_PATH environment variable if the workspace ever moves.
"""
import os
import sys
import traceback

ANALYSER_PATH = os.environ.get("BZ_ANALYSER_PATH", r"C:\Users\ryanc\Documents\MineScript\bazaar")
sys.path.insert(0, ANALYSER_PATH)

import minescript as m  # noqa: E402

TAG = "§6[Bazaar]§r"
TOP = 8          # rows shown in chat
UNL = None       # bz.unlocks, set by load_libs()


def say(text: str) -> None:
    m.echo(text)


def load_libs():
    try:
        from bz import cli, data, engine, fmt, history, planner, scan, unlocks  # noqa: F401
        global UNL
        UNL = unlocks
        return cli, data, engine, fmt, history, planner, scan
    except ImportError as e:
        say(f"{TAG} §cCan't load the analyser from {ANALYSER_PATH}: {e}")
        raise SystemExit(1)


def account():
    return UNL.load_unlocks().account if UNL else {}


def tax_and_mayor(data, base_pct=None):
    if base_pct is None:     # Bazaar Flipper: -0.125% per level
        base_pct = 1.25 - 0.125 * int(account().get("bazaar_flipper", 0))
    mayor = data.load_mayor()
    mult = mayor.tax_multiplier if mayor else 1.0
    label = f"{base_pct * mult:g}%" + (f", {mayor.name}" if mayor else "") + (" §c(DERPY x4!)§7" if mult > 1 else "")
    return base_pct * mult / 100, label


def short_steps(p, names, fmt) -> str:
    """One compact line: BUY ... -> craft N -> SELL ...  (§b = queued order, §d = instant)."""
    o = p.opp
    buy = "§bOrder" if o.buy == "order" else "§dInsta-buy"
    legs = " + ".join(f"§f{p.n * q:,} {names.get(i)} §7@{fmt.fmt_price(p.buy_prices[i])}" for i, q in o.inputs)
    sell = "§bOffer" if o.sell == "offer" else "§dInsta-sell"
    craft = f" §7-> craft {p.n:,}" if o.kind == "craft" else ""
    return f"{buy} {legs}{craft} §7-> {sell} §f{p.units_out:,} §7@{fmt.fmt_price(p.sell_price)}"


def cmd_plan(args, libs):
    cli, data, engine, fmt, history, planner, scan = libs
    capital = fmt.parse_amount(args[0]) if args else float(account().get("coins") or 10e6)
    say(f"{TAG} §7Planning for §f{fmt.fmt(capital)}§7... (~5-10s)")
    tax, tax_label = tax_and_mayor(data)
    products, _ = data.load_bazaar()
    names, npc = data.load_items()
    slots = 14 + 7 * int(account().get("bazaar_flipper", 0))
    ctx = engine.Context(products, names, npc, {}, engine.Settings(tax=tax, slots=slots))
    unl = UNL.load_unlocks()
    recipes, locked = UNL.split_recipes(data.load_recipes(), unl)
    opps = engine.enumerate_opportunities(products, recipes)
    opps, ctx = planner.with_trends(ctx, opps, [capital])
    plan, _ = planner.build_plan(ctx, opps, capital)
    s = ctx.settings
    if not plan:
        say(f"{TAG} §cNo viable positions right now.")
        return
    plan.sort(key=lambda p: p.daily_profit(s), reverse=True)
    daily = sum(p.daily_profit(s) for p in plan)
    used = sum(p.cost for p in plan)
    say(f"{TAG} §e{fmt.fmt(capital)}§7: §a~{fmt.fmt(daily)}/day §7({daily / capital:.0%}) | "
        f"{fmt.fmt(used)} used | {sum(p.slots for p in plan)}/{s.slots} slots | tax {tax_label}")
    for i, p in enumerate(plan[:TOP], 1):
        flags = f" §8{' '.join(f.lower() for f in p.flags)}" if p.flags else ""
        say(f"§e{i}. §f{p.name} §a+{fmt.fmt(p.daily_profit(s))}/day §7| {fmt.fmt(p.cost)} in, "
            f"§a+{p.roi:.0%}§7 per {fmt.fmt_hours(p.hours)}{flags}")
        say(f"   §7{short_steps(p, names, fmt)}")
    if account() and not account().get("cookie_buff", True):
        say("§8No Booster Cookie: trade at the Hub Bazaar in person.")
    say(f"§8{len(locked)} recipes skipped as locked ({unl.source}); \\bazaar unlocks shows the best ones to get.")
    say("§8§bOrder§8/§bOffer§8 = queue at best price, §dInsta§8 = instant. Optimistic estimates; re-run before trading.")


def cmd_item(args, libs):
    cli, data, engine, fmt, history, planner, scan = libs
    if not args:
        say(f"{TAG} §cUsage: \\bazaar item <ITEM_ID>")
        return
    products, _ = data.load_bazaar()
    names, npc = data.load_items()
    query = "_".join(args)
    pid = query.upper()
    if pid not in products:
        matches = [x for x in products if query.lower().replace("_", " ") in (x + " " + names.get(x)).lower().replace("_", " ")]
        if len(matches) != 1:
            say(f"{TAG} §cNo single match for '{query}'." + (f" §7Try: {', '.join(matches[:8])}" if matches else ""))
            return
        pid = matches[0]
    p = products[pid]
    tax, tax_label = tax_and_mayor(data)
    say(f"{TAG} §f{names.get(pid)} §8[{pid}]" + (f" §7NPC {fmt.fmt_price(npc[pid])}" if pid in npc else ""))
    say(f"  §7Instant-buy (ask) §f{fmt.fmt_price(p.ask) if p.ask else '-'}  §7Instant-sell (bid) §f{fmt.fmt_price(p.bid) if p.bid else '-'}")
    say(f"  §77d bought §f{fmt.fmt(p.bought_week)}  §77d sold §f{fmt.fmt(p.sold_week)}  §7orders §f{p.bid_orders}§7/§f{p.ask_orders}")
    f = scan.compute_flips({pid: p}, names, tax=tax, share=0.05, capital=10e6)
    if f:
        say(f"  §7Flip: buy order §f{fmt.fmt_price(f[0].buy_at)} §7-> sell offer §f{fmt.fmt_price(f[0].sell_at)} "
            f"§a+{fmt.fmt_price(f[0].profit_unit)}/u §7({f[0].margin_pct:.1f}% after tax)")
    else:
        say("  §7Flip: §cno profitable spread right now")
    unl = UNL.load_unlocks()
    for r in [r for r in data.load_recipes() if r["output"] == pid]:
        miss = unl.missing(r)
        status = (f"§cLOCKED: needs {UNL.fmt_reqs(miss)}" if miss else
                  f"§aunlocked" + (f" §8({UNL.fmt_reqs(r['requires'])})" if r.get("requires") else ""))
        for buy, sell in (("order", "offer"), ("instant", "instant")):
            for c in scan.compute_crafts(products, names, [r], tax=tax, share=0.05, capital=10e6,
                                         buy_mode=buy, sell_mode=sell):
                say(f"  §7Craft ({buy}->{sell}): §f{c.ingredients} §7cost §f{fmt.fmt(c.cost)} §7-> "
                    f"§a+{fmt.fmt(c.profit_craft)} §7({c.roi_pct:.1f}%) {status}")


def cmd_trend(args, libs):
    cli, data, engine, fmt, history, planner, scan = libs
    if not args:
        say(f"{TAG} §cUsage: \\bazaar trend <ITEM_ID>")
        return
    pid = "_".join(args).upper()
    names, _ = data.load_items()
    tr = history.compute_trend(history.fetch_week(pid))
    if tr is None:
        say(f"{TAG} §cNo history for {pid}. Check the ID with \\bazaar item {pid.lower()}")
        return
    say(f"{TAG} §f{names.get(pid)} §7- 7-day trend ({tr.points} points)")
    for label, st in (("Ask (instant-buy)", tr.ask), ("Bid (instant-sell)", tr.bid)):
        col = "§a" if st.slope_pct_day > 0 else "§c"
        say(f"  §7{label}: §f{fmt.fmt_price(st.now)} §7median §f{fmt.fmt_price(st.median)} §7trend {col}{st.slope_pct_day:+.2f}%/day "
            f"§7(fit {st.r2:.2f}) vol §f{st.vol_pct_day:.1f}% §7z §f{st.z:+.1f} §724h §f{st.change_24h_pct:+.1f}%")
    say(f"  §7Demand {tr.demand_change_pct:+.0f}%, supply {tr.supply_change_pct:+.0f}% over the week. "
        f"§8(fit near 1 = steady trend; z > 2 = spike)")


def cmd_flips(args, libs):
    cli, data, engine, fmt, history, planner, scan = libs
    tax, tax_label = tax_and_mayor(data)
    products, _ = data.load_bazaar()
    names, _ = data.load_items()
    flips = scan.compute_flips(products, names, tax=tax, share=0.05, capital=10e6, min_daily_coins=10e6,
                               show_suspicious=False)
    flips.sort(key=lambda f: f.est_profit_day, reverse=True)
    say(f"{TAG} §fTop flips §7(tax {tax_label}; quick scan, no sizing/trends)")
    for i, f in enumerate(flips[:TOP], 1):
        say(f"§e{i}. §f{f.name} §7buy §f{fmt.fmt_price(f.buy_at)} §7sell §f{fmt.fmt_price(f.sell_at)} "
            f"§a+{fmt.fmt_price(f.profit_unit)} §7({f.margin_pct:.1f}%) vol/day §f{fmt.fmt(f.daily_units)}")


def cmd_unlocks(args, libs):
    cli, data, engine, fmt, history, planner, scan = libs
    tax, _ = tax_and_mayor(data)
    products, _ = data.load_bazaar()
    names, _ = data.load_items()
    unl = UNL.load_unlocks()
    allowed, locked = UNL.split_recipes(data.load_recipes(), unl)
    rows = UNL.unlock_value(products, names, locked, unl, tax=tax, share=0.05, capital=10e6)
    say(f"{TAG} §f{len(allowed)} recipes craftable, {len(locked)} locked §7({unl.source}). Best unlocks to get:")
    for i, g in enumerate(rows[:TOP], 1):
        say(f"§e{i}. §f{g['needs']} §7-> {g['best']} §a~{fmt.fmt(g['profit_day'])}/day")
    say("§8Edit bazaar/unlocks.json in the MineScript folder with what you have.")


def cmd_import(args, libs):
    if not args:
        say(f"{TAG} §cUsage: \\bazaar import <player> [profile]")
        return
    key = UNL.read_key()
    if not key:
        say(f"{TAG} §cNo Hypixel API key yet. Run once on your PC: python bazaar_analyser.py import-unlocks "
            f"<player> <profile> --key YOUR_KEY")
        return
    say(f"{TAG} §7Importing {args[0]}...")
    out, warnings = UNL.import_unlocks(args[0], args[1] if len(args) > 1 else None, key)
    for w in warnings:
        say(f"§e{w}")
    sl = ", ".join(f"{k} {v}" for k, v in out["slayers"].items())
    say(f"{TAG} §aImported {out['_imported']['profile']}§7: slayers {sl}. Now try \\bazaar unlocks")


def cmd_help(args, libs):
    say(f"{TAG} §fCommands:")
    for line in ("\\bazaar plan [capital]  §7best positions + exact orders (default: your coins)",
                 "\\bazaar item <id>  §7prices, volumes, flip & recipe maths",
                 "\\bazaar trend <id>  §77-day price trend",
                 "\\bazaar flips  §7quick top flips",
                 "\\bazaar unlocks  §7which collections/slayers would earn most",
                 "\\bazaar import <player> [profile]  §7refresh unlocks from Hypixel"):
        say("  §e" + line)


COMMANDS = {"plan": cmd_plan, "item": cmd_item, "trend": cmd_trend, "flips": cmd_flips, "unlocks": cmd_unlocks,
            "import": cmd_import, "help": cmd_help}


def main(argv):
    cmd = argv[0].lower() if argv else "plan"
    if cmd not in COMMANDS:          # "\bazaar 50m" -> plan 50m
        argv, cmd = ["plan"] + argv, "plan"
    libs = load_libs()
    try:
        COMMANDS[cmd](argv[1:], libs)
    except Exception as e:
        say(f"{TAG} §cError: {e}")
        traceback.print_exc()        # full trace goes to stderr / latest.log


if __name__ == "__main__":
    main(sys.argv[1:])
