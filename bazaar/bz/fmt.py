"""Number parsing/formatting and plain-text tables."""
from __future__ import annotations

import argparse
import csv
import re
from dataclasses import asdict, is_dataclass


def parse_amount(text: str) -> float:
    """'300m' -> 300_000_000; '1.5b', '250k', '12345' also accepted."""
    m = re.fullmatch(r"\s*([\d.]+)\s*([kmb]?)\s*", str(text).lower())
    if not m:
        raise argparse.ArgumentTypeError(f"bad amount: {text!r} (try 300m, 1.5b, 250k)")
    return float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6, "b": 1e9}[m.group(2)]


def fmt(n: float) -> str:
    a = abs(n)
    for div, suf in ((1e9, "b"), (1e6, "m"), (1e3, "k")):
        if a >= div:
            return f"{n / div:.2f}{suf}"
    return f"{n:.1f}"


def fmt_price(n: float) -> str:
    """Prices need full precision when small (a 0.1 step matters); abbreviate big ones."""
    return f"{n:,.1f}" if abs(n) < 100_000 else fmt(n)


def fmt_hours(h: float) -> str:
    if h < 1:
        return f"{h * 60:.0f}m"
    if h < 48:
        return f"{h:.1f}h"
    return f"{h / 24:.1f}d"


def pct(x: float, digits: int = 1) -> str:
    return f"{x * 100:.{digits}f}%"


def trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "~"


def print_table(headers: list[str], rows: list[list[str]], right_from: int = 1) -> None:
    widths = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(headers)]

    def line(cells):
        return "  ".join(c.rjust(w) if i >= right_from else c.ljust(w)
                         for i, (c, w) in enumerate(zip(cells, widths))).rstrip()
    print(line(headers))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print(line(r))


def write_csv(path: str, rows: list) -> None:
    if not rows:
        return
    dicts = [r if isinstance(r, dict) else (asdict(r) if is_dataclass(r) else vars(r)) for r in rows]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(dicts[0]))
        w.writeheader()
        w.writerows(dicts)
    print(f"wrote {len(rows)} rows to {path}")
