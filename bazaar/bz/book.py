"""Order-book maths: depth-weighted fills and ghost-order-resistant top-of-book."""
from __future__ import annotations


def depth(levels: list) -> int:
    return int(sum(l["amount"] for l in levels))


def walk(levels: list, qty: float) -> float | None:
    """Total coins to fill `qty` units by eating levels in order (instant buy/sell). None if the visible book is too thin."""
    if qty <= 0:
        return 0.0
    left, total = qty, 0.0
    for l in levels:
        take = min(left, l["amount"])
        total += take * l["pricePerUnit"]
        left -= take
        if left <= 0:
            return total
    return None


def true_top(levels: list, min_cum: float) -> float | None:
    """Price of the first level where cumulative amount reaches `min_cum`.

    Skips 'ghost' bait (e.g. a 1-item buy order far above market): those tiny levels fill and vanish
    before they matter, so the price you actually compete with is the first level with real size.
    """
    if not levels:
        return None
    cum = 0.0
    for l in levels:
        cum += l["amount"]
        if cum >= min_cum:
            return l["pricePerUnit"]
    return levels[-1]["pricePerUnit"]
