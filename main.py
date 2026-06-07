"""
Bullion Markets service.

Endpoints
  GET  /health
  GET  /gold              -> {price, bias:{score,label,signals}, asOf}
  GET  /nse/scan?limit=   -> [{symbol,name,price,changePct,riskAdjMomentum,rr,...}]
  POST /positions         -> agent pushes MT5 snapshot (needs X-Bridge-Token)
  GET  /positions         -> last cached snapshot + how stale it is

Deploy anywhere (Render/Railway/Fly/VPS). Set BRIDGE_TOKEN to a long random
string and give the same value to the MT5 agent. CORS is open so your
GitHub Pages Bullion can call it from the browser.
"""
from __future__ import annotations
import os, time
from typing import Optional
from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import providers
import brief as briefmod
import sectors as sectormod
import options as optionsmod

app = FastAPI(title="Bullion Markets", version="1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("ALLOW_ORIGINS", "*").split(","),
    allow_methods=["*"], allow_headers=["*"],
)

BRIDGE_TOKEN = os.getenv("BRIDGE_TOKEN", "")

# in-memory cache of the latest positions snapshot pushed by the agent
_positions = {"snapshot": None, "receivedAt": 0}


class PositionsPayload(BaseModel):
    account: dict
    positions: list
    asOf: Optional[int] = None


@app.get("/health")
async def health():
    return {"ok": True, "mock": providers.MOCK, "t": int(time.time())}


@app.get("/gold")
async def gold():
    return await providers.get_gold()


@app.get("/nse/scan")
async def nse_scan(limit: int = Query(50, ge=1, le=200)):
    rows = await providers.scan_nse(limit=limit)
    return {"asOf": int(time.time()), "count": len(rows), "rows": rows}


@app.get("/news")
async def news(limit: int = Query(30, ge=5, le=60)):
    return await briefmod.get_news(limit=limit)


@app.get("/calendar")
async def calendar():
    return {"events": await briefmod.get_calendar(), "asOf": int(time.time())}


@app.get("/brief")
async def brief(limit: int = Query(30, ge=5, le=60)):
    news_data = await briefmod.get_news(limit=limit)
    cal = await briefmod.get_calendar()
    gold = await providers.get_gold()
    summary = await briefmod.get_brief(news_data, cal, gold.get("bias", {}))
    return {
        "asOf": int(time.time()),
        "summary": summary,
        "sentiment": news_data["sentiment"],
        "themes": news_data["themes"],
        "headlines": news_data["items"],
        "catalysts": cal,
        "gold": {"price": gold.get("price"), "bias": gold.get("bias"), "series": gold.get("series", [])},
    }


@app.get("/sectors")
async def sectors():
    return await sectormod.get_sectors()


@app.get("/sector")
async def sector(name: str = Query(...)):
    return await sectormod.get_sector(name)


@app.get("/candles")
async def candles(symbol: str = Query(...), range: str = Query("1mo")):
    return await sectormod.get_candles(symbol, range)


@app.get("/options/chain")
async def option_chain(underlying: str = Query("NIFTY"), expiry: str = Query(None)):
    return await optionsmod.get_option_chain(underlying, expiry)


@app.get("/options/expiries")
async def option_expiries(underlying: str = Query("NIFTY")):
    return {"underlying": underlying.upper(), "expiries": await optionsmod.get_expiries(underlying)}


@app.post("/positions")
async def push_positions(payload: PositionsPayload,
                         x_bridge_token: str = Header(default="")):
    if not BRIDGE_TOKEN or x_bridge_token != BRIDGE_TOKEN:
        raise HTTPException(status_code=401, detail="bad or missing X-Bridge-Token")
    _positions["snapshot"] = payload.model_dump()
    _positions["receivedAt"] = int(time.time())
    return {"ok": True, "receivedAt": _positions["receivedAt"]}


@app.get("/positions")
async def get_positions():
    snap = _positions["snapshot"]
    if not snap:
        return {"connected": False, "snapshot": None, "ageSec": None}
    age = int(time.time()) - _positions["receivedAt"]
    return {"connected": age < 30, "ageSec": age, "snapshot": snap}
