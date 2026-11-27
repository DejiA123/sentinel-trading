"""Technical indicators. Every value at index i uses only bars 0..i (no look-ahead)."""
from __future__ import annotations

import math
from dataclasses import dataclass

NaN = float("nan")


@dataclass
class Bar:
    t: int          # unix seconds (bar open time, UTC)
    o: float
    h: float
    l: float
    c: float
    v: float = 0.0


def isnan(x: float) -> bool:
    return x != x


def ema(src: list[float], n: int) -> list[float]:
    out = [NaN] * len(src)
    k = 2 / (n + 1)
    prev, total, cnt = NaN, 0.0, 0
    for i, v in enumerate(src):
        if isnan(v):
            continue
        if isnan(prev):
            total += v
            cnt += 1
            if cnt == n:
                prev = total / n
                out[i] = prev
        else:
            prev = v * k + prev * (1 - k)
            out[i] = prev
    return out


def wilder(src: list[float], n: int, start: int) -> list[float]:
    out = [NaN] * len(src)
    prev, total, cnt = NaN, 0.0, 0
    for i in range(start, len(src)):
        v = src[i]
        if isnan(prev):
            total += v
            cnt += 1
            if cnt == n:
                prev = total / n
                out[i] = prev
        else:
            prev = (prev * (n - 1) + v) / n
            out[i] = prev
    return out


@dataclass
class Indicators:
    e20: list[float]
    e50: list[float]
    e200: list[float]
    atr: list[float]
    rsi: list[float]
    adx: list[float]
    hist: list[float]
    d_hi: list[float]
    d_lo: list[float]


def compute(b: list[Bar]) -> Indicators:
    n = len(b)
    c = [x.c for x in b]
    tr, up, dn, gain, loss = [NaN] * n, [0.0] * n, [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n):
        tr[i] = max(b[i].h - b[i].l, abs(b[i].h - b[i - 1].c), abs(b[i].l - b[i - 1].c))
        um, dm = b[i].h - b[i - 1].h, b[i - 1].l - b[i].l
        up[i] = um if (um > dm and um > 0) else 0.0
        dn[i] = dm if (dm > um and dm > 0) else 0.0
        d = c[i] - c[i - 1]
        gain[i], loss[i] = max(d, 0.0), max(-d, 0.0)
    atr = wilder(tr, 14, 1)
    s_up, s_dn = wilder(up, 14, 1), wilder(dn, 14, 1)
    ag, al = wilder(gain, 14, 1), wilder(loss, 14, 1)
    rsi = [NaN if isnan(g) else 100 - 100 / (1 + g / (al[i] or 1e-12)) for i, g in enumerate(ag)]
    dx = []
    for i, v in enumerate(s_up):
        if isnan(v) or not atr[i]:
            dx.append(NaN)
            continue
        pdi, mdi = v / atr[i], s_dn[i] / atr[i]
        dx.append(100 * abs(pdi - mdi) / ((pdi + mdi) or 1e-12))
    first = next((i for i, v in enumerate(dx) if not isnan(v)), n)
    adx = wilder(dx, 14, first)
    e12, e26 = ema(c, 12), ema(c, 26)
    macd = [a - b_ for a, b_ in zip(e12, e26)]
    sig = ema(macd, 9)
    hist = [a - b_ for a, b_ in zip(macd, sig)]
    d_hi, d_lo = [NaN] * n, [NaN] * n
    for i in range(20, n):
        d_hi[i] = max(x.h for x in b[i - 20:i])
        d_lo[i] = min(x.l for x in b[i - 20:i])
    return Indicators(ema(c, 20), ema(c, 50), ema(c, 200), atr, rsi, adx, hist, d_hi, d_lo)


def finite(*xs: float) -> bool:
    return all(not isnan(x) and math.isfinite(x) for x in xs)
