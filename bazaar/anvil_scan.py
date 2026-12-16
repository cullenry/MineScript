"""Rough scan: Bazaar book-combine flips (2x level N -> 1x N+1). Includes IMPOSSIBLE combines (e.g. Sharpness 6->7);
no anvil-limit data or XP cost yet. Run from anywhere: python bazaar/anvil_scan.py"""
import re, sys
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
from bz import data
P, _ = data.load_bazaar(refresh=True)
names, _ = data.load_items()
tax = 0.0125
rows = []
books = {}
for pid, p in P.items():
    m = re.match(r"ENCHANTMENT_(.+)_(\d+)$", pid)
    if m:
        books[(m.group(1), int(m.group(2)))] = p
for (e, n), lo in books.items():
    hi = books.get((e, n + 1))
    if not hi or not lo.bid or not hi.ask:
        continue
    buy = lo.bid + 0.1                    # buy order on the lower book
    sell = (hi.ask - 0.1) * (1 - tax)     # sell offer on the higher book
    profit = sell - 2 * buy
    if profit <= 0:
        continue
    # outputs per hour: limited by how fast N+1 sells (instabuys) and how fast N fills (instasells / 2)
    per_h = min(hi.bought_week / 168, lo.sold_week / 168 / 2)
    rows.append((profit * per_h, profit, profit / (2 * buy), per_h, e, n, buy, hi.ask))
rows.sort(reverse=True)
print(f"{'enchant':32} {'N->N+1':7} {'2x cost':>12} {'sells@':>12} {'profit/ea':>11} {'ROI':>6} {'out/h':>7} {'coins/h':>10}")
for cph, prof, roi, per_h, e, n, buy, ask in rows[:30]:
    print(f"{e[:32]:32} {n}->{n+1:<4} {2*buy:12,.0f} {ask:12,.0f} {prof:11,.0f} {roi*100:5.0f}% {per_h:7.2f} {cph:10,.0f}")
print(len(rows), "profitable combines")
