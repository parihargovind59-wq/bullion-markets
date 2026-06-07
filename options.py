"""
Dhan options provider — Nifty / BankNifty (and any underlying) option chain
with OI, PCR, and Greeks.

Credentials come from the environment (never hard-coded, never in the repo):
  DHAN_ACCESS_TOKEN   - your DhanHQ v2 access token
  DHAN_CLIENT_ID      - your Dhan client id

Endpoints used (DhanHQ v2):
  POST https://api.dhan.co/v2/optionchain/expirylist   -> list of expiries
  POST https://api.dhan.co/v2/optionchain               -> full chain (OI, greeks, IV)
Rate limit: option chain is 1 request / 3 seconds, so results are cached.

MOCK=1 returns a synthetic chain so the UI works with no token.
"""
from __future__ import annotations
import os, time, math, random
from typing import Dict, List, Optional
import httpx

MOCK = os.getenv("MOCK", "0") == "1"
DHAN_TOKEN = os.getenv("DHAN_ACCESS_TOKEN", "")
DHAN_CLIENT = os.getenv("DHAN_CLIENT_ID", "")
BASE = "https://api.dhan.co/v2"

# Underlying security ids on Dhan (IDX_I segment). These are the standard index ids.
UNDERLYINGS = {
    "NIFTY":     {"scrip": 13,  "seg": "IDX_I", "step": 50},
    "BANKNIFTY": {"scrip": 25,  "seg": "IDX_I", "step": 100},
}

_cache: Dict[str, Dict] = {}          # key -> {"t": epoch, "data": ...}
_CACHE_TTL = 4                         # seconds (respect the 1-req / 3s limit)


def _headers():
    return {"access-token": DHAN_TOKEN, "client-id": DHAN_CLIENT,
            "Content-Type": "application/json", "Accept": "application/json"}


def configured() -> bool:
    return bool(DHAN_TOKEN and DHAN_CLIENT)


# ---------------- MOCK ----------------
def _mock_chain(underlying: str) -> Dict:
    cfg = UNDERLYINGS.get(underlying, {"step": 50})
    step = cfg["step"]
    rnd = random.Random(hash(underlying) % 9999)
    spot = (23400 if underlying == "NIFTY" else 51500) + rnd.uniform(-120, 120)
    atm = round(spot / step) * step
    rows = []
    for k in range(-8, 9):
        strike = atm + k * step
        dist = abs(k)
        ce_oi = int(max(0, rnd.gauss(3_000_000 - dist * 250_000, 400_000)))
        pe_oi = int(max(0, rnd.gauss(3_000_000 - dist * 250_000, 400_000)))
        # puts build below spot, calls above (rough realism)
        if k < 0: pe_oi = int(pe_oi * 1.4)
        if k > 0: ce_oi = int(ce_oi * 1.4)
        moneyness = (spot - strike) / spot
        ce_ltp = max(2, spot * 0.012 * math.exp(-abs(k) * 0.18) + max(0, spot - strike) * 0.5)
        pe_ltp = max(2, spot * 0.012 * math.exp(-abs(k) * 0.18) + max(0, strike - spot) * 0.5)
        rows.append({
            "strike": strike,
            "ce": {"oi": ce_oi, "prevOi": int(ce_oi * rnd.uniform(0.85, 1.1)),
                    "ltp": round(ce_ltp, 2), "iv": round(rnd.uniform(9, 16), 2),
                    "delta": round(max(0.02, min(0.98, 0.5 + moneyness * 4)), 3),
                    "volume": int(ce_oi * rnd.uniform(0.5, 3))},
            "pe": {"oi": pe_oi, "prevOi": int(pe_oi * rnd.uniform(0.85, 1.1)),
                    "ltp": round(pe_ltp, 2), "iv": round(rnd.uniform(9, 16), 2),
                    "delta": round(min(-0.02, max(-0.98, -0.5 + moneyness * 4)), 3),
                    "volume": int(pe_oi * rnd.uniform(0.5, 3))},
        })
    return _summarize(underlying, round(spot, 2), atm, "2026-06-12", rows)


# ---------------- REAL ----------------
async def _expiry_list(client, underlying) -> List[str]:
    cfg = UNDERLYINGS[underlying]
    r = await client.post(f"{BASE}/optionchain/expirylist", headers=_headers(),
                          json={"UnderlyingScrip": cfg["scrip"], "UnderlyingSeg": cfg["seg"]})
    r.raise_for_status()
    return r.json().get("data", [])


async def _fetch_chain(client, underlying, expiry) -> Dict:
    cfg = UNDERLYINGS[underlying]
    r = await client.post(f"{BASE}/optionchain", headers=_headers(),
                          json={"UnderlyingScrip": cfg["scrip"], "UnderlyingSeg": cfg["seg"],
                                "Expiry": expiry})
    r.raise_for_status()
    return r.json().get("data", {})


def _summarize(underlying, spot, atm, expiry, rows) -> Dict:
    tot_ce_oi = sum(r["ce"]["oi"] for r in rows)
    tot_pe_oi = sum(r["pe"]["oi"] for r in rows)
    pcr = round(tot_pe_oi / tot_ce_oi, 3) if tot_ce_oi else None
    # max OI strikes = where the walls are
    max_ce = max(rows, key=lambda r: r["ce"]["oi"]) if rows else None
    max_pe = max(rows, key=lambda r: r["pe"]["oi"]) if rows else None
    if pcr is None:
        label = "—"
    elif pcr >= 1.3:
        label = "bullish (heavy puts)"
    elif pcr <= 0.7:
        label = "bearish (heavy calls)"
    else:
        label = "balanced"
    return {
        "underlying": underlying, "spot": spot, "atm": atm, "expiry": expiry,
        "pcr": pcr, "pcrLabel": label,
        "totalCeOi": tot_ce_oi, "totalPeOi": tot_pe_oi,
        "callWall": max_ce["strike"] if max_ce else None,   # resistance
        "putWall": max_pe["strike"] if max_pe else None,    # support
        "rows": rows, "asOf": int(time.time()),
        "source": "mock" if MOCK else "dhan",
    }


def _parse_dhan(underlying, expiry, data) -> Dict:
    spot = data.get("last_price")
    oc = data.get("oc", {})
    rows = []
    for strike_str, sides in sorted(oc.items(), key=lambda kv: float(kv[0])):
        strike = round(float(strike_str), 2)
        ce = sides.get("ce", {}) or {}
        pe = sides.get("pe", {}) or {}
        rows.append({
            "strike": strike,
            "ce": {"oi": ce.get("oi", 0), "prevOi": ce.get("previous_oi", 0),
                    "ltp": ce.get("last_price"), "iv": round(ce.get("implied_volatility", 0), 2),
                    "delta": (ce.get("greeks") or {}).get("delta"), "volume": ce.get("volume", 0)},
            "pe": {"oi": pe.get("oi", 0), "prevOi": pe.get("previous_oi", 0),
                    "ltp": pe.get("last_price"), "iv": round(pe.get("implied_volatility", 0), 2),
                    "delta": (pe.get("greeks") or {}).get("delta"), "volume": pe.get("volume", 0)},
        })
    cfg = UNDERLYINGS.get(underlying, {"step": 50})
    atm = round((spot or 0) / cfg["step"]) * cfg["step"] if spot else None
    return _summarize(underlying, spot, atm, expiry, rows)


async def get_option_chain(underlying: str = "NIFTY", expiry: Optional[str] = None) -> Dict:
    underlying = underlying.upper()
    if underlying not in UNDERLYINGS:
        return {"error": "unsupported underlying", "underlying": underlying, "rows": []}

    if MOCK:
        return _mock_chain(underlying)

    if not configured():
        return {"error": "Dhan token not set. Add DHAN_ACCESS_TOKEN and DHAN_CLIENT_ID "
                          "to the service environment.", "underlying": underlying, "rows": []}

    key = f"{underlying}:{expiry or 'near'}"
    cached = _cache.get(key)
    if cached and time.time() - cached["t"] < _CACHE_TTL:
        return cached["data"]

    async with httpx.AsyncClient(timeout=15) as client:
        try:
            if not expiry:
                expiries = await _expiry_list(client, underlying)
                if not expiries:
                    return {"error": "no expiries returned", "underlying": underlying, "rows": []}
                expiry = expiries[0]
            data = await _fetch_chain(client, underlying, expiry)
            result = _parse_dhan(underlying, expiry, data)
        except httpx.HTTPStatusError as e:
            return {"error": f"Dhan API {e.response.status_code} — token may be expired or "
                             f"rate-limited (1 req / 3s).", "underlying": underlying, "rows": []}
        except Exception as e:
            return {"error": str(e)[:140], "underlying": underlying, "rows": []}

    _cache[key] = {"t": time.time(), "data": result}
    return result


async def get_expiries(underlying: str = "NIFTY") -> List[str]:
    underlying = underlying.upper()
    if MOCK:
        return ["2026-06-12", "2026-06-19", "2026-06-26"]
    if not configured():
        return []
    async with httpx.AsyncClient(timeout=12) as client:
        try:
            return await _expiry_list(client, underlying)
        except Exception:
            return []
