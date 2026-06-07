"""
Sector-level market structure for NSE.

/sectors        -> every sector's performance + Nifty context (the heatmap)
/sector?name=   -> the stocks inside one sector, ranked, each vs Nifty
/candles?symbol -> candles for one stock (the mini chart)

Sector performance uses the Yahoo sectoral index ticker when available, with a
fallback to the average of a few constituents if the index ticker fails.
"""
from __future__ import annotations
import os, time, asyncio
from typing import List, Dict, Optional
import httpx

from indicators import analyze, bias as bias_calc
import providers  # reuse _yahoo_candles, _mock_candles, MOCK

NIFTY = "^NSEI"

SECTORS: Dict[str, Dict] = {
    "Bank": {"index": "^NSEBANK", "stocks": [
        "HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK",
        "INDUSINDBK", "BANKBARODA", "PNB", "IDFCFIRSTB", "AUBANK"]},
    "IT": {"index": "^CNXIT", "stocks": [
        "TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM",
        "PERSISTENT", "COFORGE", "MPHASIS", "OFSS"]},
    "Auto": {"index": "^CNXAUTO", "stocks": [
        "MARUTI", "TATAMOTORS", "M&M", "BAJAJ-AUTO", "EICHERMOT",
        "HEROMOTOCO", "TVSMOTOR", "ASHOKLEY", "BHARATFORG", "MOTHERSON"]},
    "FMCG": {"index": "^CNXFMCG", "stocks": [
        "HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "TATACONSUM",
        "DABUR", "GODREJCP", "MARICO", "COLPAL", "VBL"]},
    "Pharma": {"index": "^CNXPHARMA", "stocks": [
        "SUNPHARMA", "DRREDDY", "CIPLA", "DIVISLAB", "AUROPHARMA",
        "LUPIN", "TORNTPHARM", "ALKEM", "ZYDUSLIFE", "BIOCON"]},
    "Metal": {"index": "^CNXMETAL", "stocks": [
        "TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "COALINDIA",
        "JINDALSTEL", "NMDC", "SAIL", "NATIONALUM", "APLAPOLLO"]},
    "Energy": {"index": "^CNXENERGY", "stocks": [
        "RELIANCE", "ONGC", "NTPC", "POWERGRID", "BPCL",
        "IOC", "GAIL", "TATAPOWER", "ADANIGREEN", "ADANIENSOL"]},
    "Realty": {"index": "^CNXREALTY", "stocks": [
        "DLF", "GODREJPROP", "OBEROIRLTY", "PRESTIGE", "PHOENIXLTD",
        "BRIGADE", "LODHA", "SOBHA"]},
    "Financial Services": {"index": "NIFTY_FIN_SERVICE.NS", "stocks": [
        "BAJFINANCE", "BAJAJFINSV", "HDFCLIFE", "SBILIFE", "ICICIPRULI",
        "SHRIRAMFIN", "CHOLAFIN", "HDFCAMC", "ICICIGI", "MUTHOOTFIN"]},
    "PSU Bank": {"index": "^CNXPSUBANK", "stocks": [
        "SBIN", "BANKBARODA", "PNB", "CANBK", "UNIONBANK",
        "INDIANB", "BANKINDIA", "IOB", "CENTRALBK", "MAHABANK"]},
    "Media": {"index": "^CNXMEDIA", "stocks": [
        "ZEEL", "SUNTV", "PVRINOX", "NETWORK18", "TV18BRDCST", "SAREGAMA", "NAZARA"]},
}


def _ns(sym: str) -> str:
    return sym if (sym.startswith("^") or sym.endswith(".NS")) else sym + ".NS"


async def _change_and_metrics(candles) -> Optional[Dict]:
    a = analyze(candles, lookback=20)
    if not a:
        return None
    return a


# ---------- /sectors ----------
async def get_sectors() -> Dict:
    if providers.MOCK:
        rows = []
        for i, name in enumerate(SECTORS):
            c = providers._mock_candles(seed=100 + i, base=20000 + i * 800)
            a = analyze(c, 20)
            rows.append({"name": name, "price": a["price"], "changePct": a["changePct"],
                          "riskAdjMomentum": a["riskAdjMomentum"], "biasScore": a["biasScore"]})
        nifty_c = providers._mock_candles(seed=1, base=23500)
        na = analyze(nifty_c, 20)
        rows.sort(key=lambda r: (r["changePct"] or -99), reverse=True)
        return {"asOf": int(time.time()),
                "nifty": {"price": na["price"], "changePct": na["changePct"], "biasScore": na["biasScore"]},
                "sectors": rows}

    async with httpx.AsyncClient(timeout=15) as client:
        sem = asyncio.Semaphore(8)

        async def one(name, cfg):
            async with sem:
                # try the sector index ticker first
                for tk in (cfg["index"], None):
                    try:
                        if tk:
                            c = await providers._yahoo_candles(client, tk, "3mo", "1d")
                        else:
                            # fallback: average of first 4 constituents
                            cs = await asyncio.gather(*[
                                providers._yahoo_candles(client, _ns(s), "3mo", "1d")
                                for s in cfg["stocks"][:4]], return_exceptions=True)
                            cs = [x for x in cs if isinstance(x, list) and x]
                            if not cs:
                                return None
                            c = _avg_candles(cs)
                        a = analyze(c, 20)
                        if a:
                            return {"name": name, "price": a["price"], "changePct": a["changePct"],
                                    "riskAdjMomentum": a["riskAdjMomentum"], "biasScore": a["biasScore"]}
                    except Exception:
                        continue
                return None

        async def nifty():
            try:
                c = await providers._yahoo_candles(client, NIFTY, "3mo", "1d")
                a = analyze(c, 20)
                return {"price": a["price"], "changePct": a["changePct"], "biasScore": a["biasScore"]}
            except Exception:
                return {"price": None, "changePct": None, "biasScore": 0}

        results = await asyncio.gather(nifty(), *[one(n, c) for n, c in SECTORS.items()])
    nifty_data = results[0]
    rows = [r for r in results[1:] if r]
    rows.sort(key=lambda r: (r["changePct"] if r["changePct"] is not None else -99), reverse=True)
    return {"asOf": int(time.time()), "nifty": nifty_data, "sectors": rows}


def _avg_candles(list_of_candle_lists):
    """Build a synthetic index from the average close of several stocks."""
    n = min(len(c) for c in list_of_candle_lists)
    out = []
    for i in range(n):
        idx = [c[len(c) - n + i] for c in list_of_candle_lists]
        avg = sum(x["c"] for x in idx) / len(idx)
        hi = sum(x["h"] for x in idx) / len(idx)
        lo = sum(x["l"] for x in idx) / len(idx)
        out.append({"t": idx[0]["t"], "o": avg, "h": hi, "l": lo, "c": avg, "v": 0})
    return out


# ---------- /sector?name= ----------
async def get_sector(name: str) -> Dict:
    cfg = SECTORS.get(name)
    if not cfg:
        return {"error": "unknown sector", "name": name, "stocks": []}

    if providers.MOCK:
        nifty_chg = analyze(providers._mock_candles(seed=1, base=23500), 20)["changePct"]
        stocks = []
        for i, s in enumerate(cfg["stocks"]):
            a = analyze(providers._mock_candles(seed=200 + i, base=500 + i * 60), 20)
            a["symbol"] = s
            a["vsNifty"] = round((a["changePct"] or 0) - (nifty_chg or 0), 2)
            stocks.append(a)
        stocks.sort(key=lambda r: (r["changePct"] or -99), reverse=True)
        return {"name": name, "asOf": int(time.time()),
                "nifty": {"changePct": nifty_chg}, "stocks": stocks}

    async with httpx.AsyncClient(timeout=15) as client:
        sem = asyncio.Semaphore(8)

        async def one(sym):
            async with sem:
                try:
                    c = await providers._yahoo_candles(client, _ns(sym), "3mo", "1d")
                    a = analyze(c, 20)
                    if a:
                        a["symbol"] = sym
                        return a
                except Exception:
                    return None
            return None

        async def nifty():
            try:
                c = await providers._yahoo_candles(client, NIFTY, "5d", "1d")
                a = analyze(c, 3)
                return a["changePct"]
            except Exception:
                return None

        nifty_chg, *rows = await asyncio.gather(nifty(), *[one(s) for s in cfg["stocks"]])
    stocks = [r for r in rows if r]
    for s in stocks:
        s["vsNifty"] = round((s["changePct"] or 0) - (nifty_chg or 0), 2)
    stocks.sort(key=lambda r: (r["changePct"] if r["changePct"] is not None else -99), reverse=True)
    return {"name": name, "asOf": int(time.time()),
            "nifty": {"changePct": nifty_chg}, "stocks": stocks}


# ---------- /candles?symbol= ----------
async def get_candles(symbol: str, rng: str = "1mo") -> Dict:
    if providers.MOCK:
        c = providers._mock_candles(seed=hash(symbol) % 999, base=500)
        return {"symbol": symbol, "candles": c[-22:]}
    async with httpx.AsyncClient(timeout=12) as client:
        try:
            c = await providers._yahoo_candles(client, _ns(symbol), rng, "1d")
            return {"symbol": symbol, "candles": c}
        except Exception as e:
            return {"symbol": symbol, "candles": [], "error": str(e)[:120]}
