"""Market data helpers: a seeded practice-market generator and TradingView CSV import."""
from __future__ import annotations

import csv
import math
import random
from datetime import datetime, timezone

from .indicators import Bar

PRESETS = {
    "crypto": dict(start=62000.0, vol=0.031, drift=0.0028, weekends=True),
    "index": dict(start=5200.0, vol=0.010, drift=0.0009, weekends=False),
    "fx": dict(start=1.085, vol=0.0055, drift=0.0004, weekends=False),
}


def simulate(kind: str = "index", seed: int = 1, n: int = 540, end: datetime | None = None) -> list[Bar]:
    """Regime-switching market with volatility clustering. For offline practice and tests only."""
    p = PRESETS[kind]
    r = random.Random(seed)
    end = end or datetime(2026, 11, 27, tzinfo=timezone.utc)
    day = int(end.timestamp())
    dates: list[int] = []
    while len(dates) < n:
        wd = datetime.fromtimestamp(day, timezone.utc).weekday()
        if p["weekends"] or wd < 5:
            dates.append(day)
        day -= 86400
    dates.reverse()
    bars, prev, s2, last_ret = [], p["start"], p["vol"] ** 2, 0.0
    regime = r.choice([1, -1, 0])
    for t in dates:
        if r.random() < 1 / 55:
            regime = r.choice([1, -1, 0])
        s2 = 0.05 * p["vol"] ** 2 + 0.10 * last_ret ** 2 + 0.85 * s2
        sig = math.sqrt(s2) * (1.25 if regime == -1 else 1.0)
        o = prev * math.exp(r.gauss(0, 1) * sig * 0.15)
        ret = regime * p["drift"] + sig * r.gauss(0, 1)
        c = prev * math.exp(ret)
        h = max(o, c) * math.exp(abs(r.gauss(0, 1)) * sig * 0.55)
        lo = min(o, c) * math.exp(-abs(r.gauss(0, 1)) * sig * 0.55)
        bars.append(Bar(t, o, h, lo, c, 1e6))
        prev, last_ret = c, ret
    return bars


def load_csv(path: str) -> list[Bar]:
    """Read a TradingView 'Export chart data' CSV (time, open, high, low, close[, Volume])."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    head = [h.strip().lower() for h in rows[0]]

    def col(*names: str) -> int:
        for i, h in enumerate(head):
            if h in names:
                return i
        return -1

    it, io, ih, il, ic, iv = col("time", "date", "datetime", "timestamp"), col("open"), col("high"), col("low"), col("close"), col("volume", "vol")
    if min(it, io, ih, il, ic) < 0:
        raise ValueError("CSV needs time, open, high, low and close columns (TradingView: Export chart data).")
    seen, out = set(), []
    for row in rows[1:]:
        try:
            raw = row[it].strip()
            if raw.replace(".", "", 1).isdigit():
                ts = float(raw)
                ts = ts / 1000 if ts > 1e12 else ts
            else:
                ts = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
            bar = Bar(int(ts), float(row[io]), float(row[ih]), float(row[il]), float(row[ic]),
                      float(row[iv]) if iv >= 0 and row[iv] else 0.0)
        except (ValueError, IndexError):
            continue
        if bar.t in seen or not all(math.isfinite(x) for x in (bar.o, bar.h, bar.l, bar.c)):
            continue
        seen.add(bar.t)
        out.append(bar)
    out.sort(key=lambda x: x.t)
    if len(out) < 80:
        raise ValueError(f"Only {len(out)} usable bars; export at least 80.")
    return out
