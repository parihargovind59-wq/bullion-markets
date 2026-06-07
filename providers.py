"""
Data providers. All network calls live here.

Real sources (work from any normal server / your cloud box):
  - Gold history + NSE candles: Yahoo Finance chart API (keyless)
  - Gold spot tick: gold-api.com (keyless)

Set MOCK=1 to return deterministic synthetic data with no network calls
(used for local UI testing where outbound domains may be blocked).
"""
from __future__ import annotations
import os, time, math, random, asyncio
from typing import List, Dict, Optional
import httpx

from indicators import analyze, bias as bias_calc, bias_series

MOCK = os.getenv("MOCK", "0") == "1"
YF = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
GOLD_SPOT = "https://api.gold-api.com/price/XAU"

# Default scan universe: Nifty 50 (.NS = NSE). Override with NSE_UNIVERSE env (comma list).
DEFAULT_UNIVERSE = [
    "RELIANCE.NS","TCS.NS","HDFCBANK.NS","ICICIBANK.NS","INFY.NS","HINDUNILVR.NS",
    "ITC.NS","SBIN.NS","BHARTIARTL.NS","KOTAKBANK.NS","LT.NS","AXISBANK.NS",
    "BAJFINANCE.NS","ASIANPAINT.NS","MARUTI.NS","HCLTECH.NS","SUNPHARMA.NS",
    "TITAN.NS","ULTRACEMCO.NS","WIPRO.NS","NESTLEIND.NS","ONGC.NS","NTPC.NS",
    "POWERGRID.NS","TATAMOTORS.NS","TATASTEEL.NS","JSWSTEEL.NS","ADANIENT.NS",
    "ADANIPORTS.NS","COALINDIA.NS","BAJAJFINSV.NS","GRASIM.NS","HINDALCO.NS",
    "DRREDDY.NS","CIPLA.NS","BPCL.NS","BRITANNIA.NS","EICHERMOT.NS","HEROMOTOCO.NS",
    "DIVISLAB.NS","TECHM.NS","INDUSINDBK.NS","SBILIFE.NS","HDFCLIFE.NS",
    "APOLLOHOSP.NS","TATACONSUM.NS","BAJAJ-AUTO.NS","M&M.NS","UPL.NS","LTIM.NS",
]

NAME_MAP = {  # pretty names for a few; falls back to ticker root otherwise
    "RELIANCE.NS": "Reliance Industries", "TCS.NS": "Tata Consultancy",
    "HDFCBANK.NS": "HDFC Bank", "ICICIBANK.NS": "ICICI Bank", "INFY.NS": "Infosys",
    "TATAMOTORS.NS": "Tata Motors", "ADANIENT.NS": "Adani Enterprises",
}


def universe() -> List[str]:
    env = os.getenv("NSE_UNIVERSE")
    if env:
        return [s.strip() for s in env.split(",") if s.strip()]
    return DEFAULT_UNIVERSE


# ---------- MOCK generators ----------
def _mock_candles(seed: int, n: int = 60, base: float = 100.0) -> List[Dict]:
    rnd = random.Random(seed)
    px = base
    out = []
    t = int(time.time()) - n * 86400
    drift = rnd.uniform(-0.004, 0.006)
    for i in range(n):
        px *= (1 + drift + rnd.uniform(-0.02, 0.02))
        o = px * (1 + rnd.uniform(-0.005, 0.005))
        h = max(o, px) * (1 + abs(rnd.uniform(0, 0.012)))
        l = min(o, px) * (1 - abs(rnd.uniform(0, 0.012)))
        out.append({"t": t + i * 86400, "o": round(o, 2), "h": round(h, 2),
                     "l": round(l, 2), "c": round(px, 2), "v": rnd.randint(100_000, 5_000_000)})
    return out


# ---------- Yahoo candles ----------
async def _yahoo_candles(client: httpx.AsyncClient, symbol: str,
                         rng: str = "3mo", interval: str = "1d") -> List[Dict]:
    r = await client.get(YF.format(symbol=symbol),
                         params={"range": rng, "interval": interval},
                         headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(ts):
        c = q["close"][i]
        if c is None:
            continue
        out.append({"t": t, "o": q["open"][i], "h": q["high"][i],
                     "l": q["low"][i], "c": c, "v": q["volume"][i]})
    return out


# ---------- GOLD ----------
async def get_gold() -> Dict:
    if MOCK:
        candles = _mock_candles(seed=7, base=2350.0)
        spot = candles[-1]["c"] * (1 + random.uniform(-0.001, 0.001))
        b = bias_calc(candles)
        return {"price": round(spot, 2), "source": "mock", "bias": b,
                "series": bias_series(candles, 30), "asOf": int(time.time())}

    async with httpx.AsyncClient(timeout=12) as client:
        # history for bias (gold futures proxy on Yahoo)
        candles = []
        for sym in ("GC=F", "XAUUSD=X"):
            try:
                candles = await _yahoo_candles(client, sym, "3mo", "1d")
                if candles:
                    break
            except Exception:
                continue
        # freshest spot tick (optional, keyless)
        spot = candles[-1]["c"] if candles else None
        try:
            r = await client.get(GOLD_SPOT, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code == 200:
                spot = r.json().get("price", spot)
        except Exception:
            pass
        b = bias_calc(candles) if candles else {"score": 0, "label": "no data", "signals": []}
        return {"price": round(spot, 2) if spot else None,
                "source": "yahoo+gold-api", "bias": b,
                "series": bias_series(candles, 30) if candles else [],
                "asOf": int(time.time())}


# ---------- NSE SCAN ----------
async def _scan_one(client, symbol) -> Optional[Dict]:
    try:
        candles = await _yahoo_candles(client, symbol, "3mo", "1d")
        a = analyze(candles, lookback=20)
        if not a:
            return None
        a["symbol"] = symbol.replace(".NS", "")
        a["name"] = NAME_MAP.get(symbol, symbol.replace(".NS", ""))
        return a
    except Exception:
        return None


async def scan_nse(limit: int = 50) -> List[Dict]:
    syms = universe()
    if MOCK:
        rows = []
        for i, s in enumerate(syms):
            candles = _mock_candles(seed=i + 1, base=200 + i * 13)
            a = analyze(candles, 20)
            a["symbol"] = s.replace(".NS", "")
            a["name"] = NAME_MAP.get(s, s.replace(".NS", ""))
            rows.append(a)
        return rows[:limit]

    async with httpx.AsyncClient(timeout=15) as client:
        sem = asyncio.Semaphore(10)
        async def guarded(s):
            async with sem:
                return await _scan_one(client, s)
        results = await asyncio.gather(*[guarded(s) for s in syms])
    return [r for r in results if r][:limit]
