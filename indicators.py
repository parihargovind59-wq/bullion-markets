"""
Pure analysis functions used for both gold and NSE scanning.
No I/O here so this module is trivially unit-testable.

A "candle" is a dict: {"t": epoch_seconds, "o","h","l","c","v"}.
Lists of candles are oldest -> newest.
"""
from __future__ import annotations
import math
from statistics import pstdev, mean
from typing import List, Dict, Optional


def _closes(candles): return [c["c"] for c in candles if c.get("c") is not None]
def _highs(candles):  return [c["h"] for c in candles if c.get("h") is not None]
def _lows(candles):   return [c["l"] for c in candles if c.get("l") is not None]


def sma(values: List[float], n: int) -> Optional[float]:
    if len(values) < n or n <= 0:
        return None
    return mean(values[-n:])


def daily_returns(closes: List[float]) -> List[float]:
    out = []
    for i in range(1, len(closes)):
        if closes[i - 1]:
            out.append(closes[i] / closes[i - 1] - 1.0)
    return out


def atr(candles: List[Dict], n: int = 14) -> Optional[float]:
    if len(candles) < n + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["h"], candles[i]["l"], candles[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return mean(trs[-n:]) if len(trs) >= n else None


def momentum_return(closes: List[float], lookback: int) -> Optional[float]:
    if len(closes) <= lookback or closes[-1 - lookback] == 0:
        return None
    return closes[-1] / closes[-1 - lookback] - 1.0


def risk_adjusted_momentum(closes: List[float], lookback: int = 20) -> Optional[float]:
    """Return over the window divided by the volatility of daily returns in it.
    Higher = strong move per unit of risk taken. This is the 'R' you care about:
    not the biggest spike, but the cleanest move relative to its own noise."""
    rets = daily_returns(closes[-(lookback + 1):])
    if len(rets) < 5:
        return None
    vol = pstdev(rets)
    if vol == 0:
        return None
    total = momentum_return(closes, min(lookback, len(closes) - 1))
    if total is None:
        return None
    # scale so the number is readable (Sharpe-like over the window)
    return (total / (vol * math.sqrt(lookback)))


def rr_proxy(price: float, candles: List[Dict], lookback: int = 20) -> Optional[float]:
    """Structural reward:risk proxy from recent swing high/low.
    reward = room to recent high, risk = drop to recent low. NOT a real trade
    setup - just a rough 'is there room above vs below right now' gauge."""
    window = candles[-lookback:]
    if not window:
        return None
    hi = max(c["h"] for c in window)
    lo = min(c["l"] for c in window)
    reward = hi - price
    risk = price - lo
    if risk <= 0:
        return None
    return reward / risk


def bias(candles: List[Dict]) -> Dict:
    """Lightweight market-bias read from price structure.
    Returns a score in [-100, 100] and a label. Bias is computed, not borrowed
    from any single site's opinion."""
    closes = _closes(candles)
    if len(closes) < 10:
        return {"score": 0, "label": "insufficient data", "signals": []}

    last = closes[-1]
    s20 = sma(closes, 20)
    s50 = sma(closes, 50)
    signals = []
    score = 0.0

    # 1. price vs moving averages
    if s20:
        if last > s20:
            score += 25; signals.append("above 20MA")
        else:
            score -= 25; signals.append("below 20MA")
    if s50:
        if last > s50:
            score += 20; signals.append("above 50MA")
        else:
            score -= 20; signals.append("below 50MA")
    if s20 and s50:
        if s20 > s50:
            score += 15; signals.append("20MA over 50MA")
        else:
            score -= 15; signals.append("20MA under 50MA")

    # 2. short-term momentum (5-day)
    m5 = momentum_return(closes, 5)
    if m5 is not None:
        score += max(-20, min(20, m5 * 400))  # ~5% move ~= full 20
        signals.append(f"5d {m5*100:+.1f}%")

    # 3. position within recent range
    window = candles[-20:]
    hi = max(c["h"] for c in window); lo = min(c["l"] for c in window)
    if hi > lo:
        pos = (last - lo) / (hi - lo)  # 0..1
        score += (pos - 0.5) * 40       # top of range bullish
        signals.append(f"{pos*100:.0f}% of 20d range")

    score = max(-100, min(100, score))
    if score >= 35:
        label = "bullish"
    elif score <= -35:
        label = "bearish"
    else:
        label = "neutral"
    return {"score": round(score, 1), "label": label, "signals": signals}


def bias_series(candles: List[Dict], points: int = 30) -> List[Dict]:
    """Bias score for each of the last `points` days, for the bias chart.
    Recomputes the bias using only data up to each day (no look-ahead)."""
    out = []
    n = len(candles)
    start = max(50, n - points)  # need history for the 50MA
    for i in range(start, n):
        b = bias(candles[: i + 1])
        out.append({"t": candles[i]["t"], "score": b["score"]})
    return out


def analyze(candles: List[Dict], lookback: int = 20) -> Dict:
    """Full per-instrument analysis used by the NSE scanner."""
    closes = _closes(candles)
    if len(closes) < 6:
        return {}
    price = closes[-1]
    prev = closes[-2]
    change_pct = (price / prev - 1.0) * 100 if prev else None
    a = atr(candles, 14)
    return {
        "price": round(price, 2),
        "changePct": round(change_pct, 2) if change_pct is not None else None,
        "riskAdjMomentum": _round(risk_adjusted_momentum(closes, lookback), 3),
        "momentumPct": _round((momentum_return(closes, lookback) or 0) * 100, 2),
        "rr": _round(rr_proxy(price, candles, lookback), 2),
        "atrPct": _round((a / price * 100) if a and price else None, 2),
        "biasScore": bias(candles)["score"],
    }


def _round(v, n):
    return round(v, n) if isinstance(v, (int, float)) else None
