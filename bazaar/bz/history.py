"""Price history + trend statistics from Coflnet's public Bazaar history API (no key).

Endpoint: https://sky.coflnet.com/api/bazaar/<ID>/history/week  -> ~2-hourly points over 7 days, newest first:
  {"buy": instant-buy price (= ask), "sell": instant-sell price (= bid), "maxBuy", "minBuy", "maxSell", "minSell",
   "buyVolume", "sellVolume", "buyMovingWeek", "sellMovingWeek", "timestamp": "2026-12-14T14:00:00"}
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone

from .data import cached_json, http_get

WEEK_URL = "https://sky.coflnet.com/api/bazaar/{id}/history/week"
CACHE_S = 30 * 60


@dataclass
class SideTrend:
    now: float
    median: float
    mean: float
    sd: float
    slope_pct_day: float     # fitted exponential trend, % per day
    r2: float                # 0..1 how well a straight trend explains the moves (trust in slope)
    vol_pct_day: float       # 1-day volatility (std of log returns scaled to a day), %
    z: float                 # (now - mean) / std over the window: >2 = unusually high (spike), <-2 = dip
    change_24h_pct: float


@dataclass
class Trend:
    ask: SideTrend           # instant-buy price series
    bid: SideTrend           # instant-sell price series
    demand_change_pct: float  # change in 7d instant-buy volume across the window (buyers growing/shrinking)
    supply_change_pct: float  # change in 7d instant-sell volume across the window
    points: int
    days: float

    def side(self, which: str) -> SideTrend:
        return self.ask if which == "ask" else self.bid

    def z_live(self, which: str, live_price: float) -> float:
        st = self.side(which)
        return (live_price - st.mean) / st.sd if st.sd > 0 else 0.0


def _ts(s: str) -> float:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp() / 86400.0   # days


def linfit(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    """Least squares y = a + b x. Returns (b, a, r2)."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0:
        return 0.0, my, 0.0
    b = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    return b, my - b * mx, r2


def side_trend(t: list[float], p: list[float]) -> SideTrend | None:
    pts = [(ti, pi) for ti, pi in zip(t, p) if pi and pi > 0]
    if len(pts) < 6:
        return None
    t, p = [x for x, _ in pts], [y for _, y in pts]
    logs = [math.log(x) for x in p]
    b, _, r2 = linfit(t, logs)
    rets = []
    for i in range(1, len(p)):
        dt = t[i] - t[i - 1]
        if dt > 0:
            rets.append((logs[i] - logs[i - 1]) / math.sqrt(dt))
    vol = statistics.pstdev(rets) * 100 if len(rets) > 2 else 0.0
    mean = statistics.fmean(p)
    sd = statistics.pstdev(p)
    now = p[-1]
    day_ago = min(pts, key=lambda q: abs(q[0] - (t[-1] - 1.0)))[1]
    return SideTrend(now=now, median=statistics.median(p), mean=mean, sd=sd,
                     slope_pct_day=(math.exp(b) - 1) * 100, r2=r2, vol_pct_day=vol,
                     z=(now - mean) / sd if sd > 0 else 0.0,
                     change_24h_pct=(now / day_ago - 1) * 100)


def compute_trend(points: list[dict]) -> Trend | None:
    pts = sorted((q for q in points if q.get("timestamp")), key=lambda q: q["timestamp"])
    if len(pts) < 6:
        return None
    t = [_ts(q["timestamp"]) for q in pts]
    ask = side_trend(t, [q.get("buy") for q in pts])
    bid = side_trend(t, [q.get("sell") for q in pts])
    if ask is None or bid is None:
        return None

    def change(key):
        a, b = pts[0].get(key) or 0, pts[-1].get(key) or 0
        return (b / a - 1) * 100 if a > 0 else 0.0
    return Trend(ask=ask, bid=bid, demand_change_pct=change("buyMovingWeek"),
                 supply_change_pct=change("sellMovingWeek"), points=len(pts), days=t[-1] - t[0])


def fetch_week(pid: str, refresh: bool = False) -> list[dict]:
    return cached_json(f"history/{pid}.json", CACHE_S,
                       lambda: json.loads(http_get(WEEK_URL.format(id=pid), timeout=30)), refresh)


def load_trends(ids, refresh: bool = False, workers: int = 4) -> dict[str, Trend]:
    """Trend per product id (missing if Coflnet has no data / request fails)."""
    ids = sorted(set(ids))
    out: dict[str, Trend] = {}
    failures = 0

    def one(pid):
        try:
            return pid, compute_trend(fetch_week(pid, refresh))
        except Exception:
            return pid, None
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for pid, tr in ex.map(one, ids):
            if tr is not None:
                out[pid] = tr
            else:
                failures += 1
    if ids and failures == len(ids):
        print("warning: no price history available (Coflnet unreachable?); trends disabled", file=sys.stderr)
    return out
