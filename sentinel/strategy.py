"""The chart-reading model. Same rules as the Sentinel Desk dashboard.

Each completed bar gets a score from -100 (strong sell) to +100 (strong buy),
built from trend (EMA 20/50/200), trend strength (ADX), momentum (MACD, RSI)
and 20-bar breakouts. Every point of the score comes with a plain-English reason.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .indicators import Bar, Indicators, finite, isnan


@dataclass(frozen=True)
class Rules:
    entry: int = 40          # |score| needed to open a trade
    exit_flip: int = 10      # score against the position that closes it
    atr_stop: float = 2.5    # initial and trailing stop distance, in ATRs
    cost_pct: float = 0.10   # assumed fees + slippage per side (backtest only)


@dataclass
class Signal:
    score: int
    reasons: list[tuple[str, str]] = field(default_factory=list)
    ready: bool = True
    atr: float = 0.0
    close: float = 0.0


def analyze(b: list[Bar], ind: Indicators, i: int, rules: Rules = Rules()) -> Signal:
    if i < 1 or not finite(ind.e50[i], ind.adx[i], ind.hist[i - 1], ind.rsi[i], ind.d_hi[i], ind.atr[i]):
        return Signal(0, [("·", "Warming up indicators (needs about 60 bars).")], ready=False)
    c = b[i].c
    why: list[tuple[str, str]] = []
    trend = 0.0
    if c > ind.e50[i]:
        trend += 12; why.append(("+", f"Price {c:.6g} is above the 50-bar EMA {ind.e50[i]:.6g}: medium-term trend is up."))
    else:
        trend -= 12; why.append(("-", f"Price {c:.6g} is below the 50-bar EMA {ind.e50[i]:.6g}: medium-term trend is down."))
    if ind.e20[i] > ind.e50[i]:
        trend += 12; why.append(("+", "EMA 20 is above EMA 50: short-term trend agrees."))
    else:
        trend -= 12; why.append(("-", "EMA 20 is below EMA 50: short-term trend is weak."))
    if not isnan(ind.e200[i]):
        if ind.e50[i] > ind.e200[i]:
            trend += 10; why.append(("+", "EMA 50 above EMA 200: long-term bull structure."))
        else:
            trend -= 10; why.append(("-", "EMA 50 below EMA 200: long-term bear structure."))
    adx = ind.adx[i]
    strong = adx >= 22
    trend *= 1.3 if strong else 0.6
    why.append(("!" if strong else "·", f"ADX {adx:.0f}: " + ("strong trend, trend signals count more." if strong else "weak or choppy trend, trend signals discounted.")))
    s = trend
    h, hp = ind.hist[i], ind.hist[i - 1]
    if h > 0 and h > hp:
        s += 12; why.append(("+", "MACD histogram positive and rising: momentum building."))
    elif h > 0:
        s += 5; why.append(("+", "MACD histogram positive but fading."))
    elif h < hp:
        s -= 12; why.append(("-", "MACD histogram negative and falling: selling pressure building."))
    else:
        s -= 5; why.append(("-", "MACD histogram negative but recovering."))
    r = ind.rsi[i]
    if r >= 72:
        s -= 6; why.append(("-", f"RSI {r:.0f}: overbought, buying here is chasing."))
    elif r >= 55:
        s += 10; why.append(("+", f"RSI {r:.0f}: bullish momentum with room to run."))
    elif r <= 28:
        s += 6; why.append(("+", f"RSI {r:.0f}: oversold, selling here is chasing."))
    elif r <= 45:
        s -= 10; why.append(("-", f"RSI {r:.0f}: bearish momentum."))
    else:
        why.append(("·", f"RSI {r:.0f}: neutral momentum."))
    if c > ind.d_hi[i]:
        s += 16; why.append(("+", f"Breakout: closed above the 20-bar high {ind.d_hi[i]:.6g}."))
    elif c < ind.d_lo[i]:
        s -= 16; why.append(("-", f"Breakdown: closed below the 20-bar low {ind.d_lo[i]:.6g}."))
    atr = ind.atr[i]
    why.append(("·", f"Volatility: ATR is {atr / c * 100:.2f}% of price; stop sits {rules.atr_stop}x ATR away."))
    score = int(max(-100, min(100, round(s))))
    return Signal(score, why, True, atr, c)


def trail_stop(side: int, stop: float, extreme: float, atr: float, rules: Rules = Rules()) -> float:
    """Chandelier trailing stop: only ever moves in the trade's favour."""
    if side > 0:
        return max(stop, extreme - rules.atr_stop * atr)
    return min(stop, extreme + rules.atr_stop * atr)
