"""
Gold Brief providers: news aggregation, sentiment, economic calendar, and an
AI-written summary.

Sources (all keyless except the optional AI brief):
  - News: Google News RSS (aggregates many publishers) + any feeds in NEWS_FEEDS
  - Sentiment: VADER (offline, no key) over headlines
  - Calendar: Forex Factory weekly JSON via faireconomy (keyless)
  - AI brief: Anthropic API if ANTHROPIC_API_KEY is set; otherwise a templated brief

MOCK=1 returns synthetic data with no network calls.
"""
from __future__ import annotations
import os, time, html, random
from typing import List, Dict
import httpx

MOCK = os.getenv("MOCK", "0") == "1"

CALENDAR_URL = "https://cdn-nfs.faireconomy.media/ff_calendar_thisweek.json"
DEFAULT_FEEDS = [
    "https://news.google.com/rss/search?q=gold+price+OR+XAUUSD+when:2d&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=gold+Federal+Reserve+OR+inflation+OR+geopolitical+when:3d&hl=en-US&gl=US&ceid=US:en",
    "https://news.google.com/rss/search?q=central+bank+gold+buying+OR+safe+haven+when:5d&hl=en-US&gl=US&ceid=US:en",
]

# Driver tagging keywords -> theme
DRIVERS = {
    "Fed / policy": ["fed", "fomc", "powell", "rate cut", "rate hike", "hawkish", "dovish", "monetary", "interest rate"],
    "Inflation": ["inflation", "cpi", "ppi", "pce", "price index"],
    "US dollar": ["dollar", "dxy", "greenback", "usd"],
    "Yields": ["yield", "treasury", "bond"],
    "Geopolitical": ["war", "conflict", "tension", "sanction", "attack", "crisis", "middle east", "ukraine", "tariff", "election", "israel", "iran"],
    "Central banks": ["central bank", "pboc", "reserve bank", "gold buying", "gold reserves"],
    "Safe haven": ["safe haven", "haven demand", "risk-off", "uncertainty"],
}

_vader = None
def _sentiment(text: str) -> float:
    global _vader
    if _vader is None:
        try:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
            _vader = SentimentIntensityAnalyzer()
        except Exception:
            _vader = False
    if not _vader:
        return 0.0
    return _vader.polarity_scores(text)["compound"]


def _tag(text: str) -> List[str]:
    t = text.lower()
    return [theme for theme, kws in DRIVERS.items() if any(k in t for k in kws)]


def _label(score: float) -> str:
    if score >= 0.12:
        return "bullish"
    if score <= -0.12:
        return "bearish"
    return "neutral"


# ---------- MOCK ----------
_MOCK_HEADLINES = [
    ("Gold edges higher as traders await US CPI print", "Reuters", 0),
    ("Dollar softens ahead of Fed decision, supporting bullion", "FXStreet", 1),
    ("Safe-haven demand lifts gold amid Middle East tensions", "Kitco", 2),
    ("Central banks add to gold reserves for third straight month", "Bloomberg", 4),
    ("Treasury yields tick up, capping gold's advance", "Investing.com", 6),
    ("Analysts split on whether gold can hold above key level", "MarketWatch", 8),
    ("Powell signals patience; gold pares gains", "CNBC", 12),
    ("Inflation data could decide gold's next move, say strategists", "DailyFX", 16),
]

def _mock_news() -> Dict:
    now = int(time.time())
    items = []
    for title, src, hrs in _MOCK_HEADLINES:
        s = _sentiment(title)
        items.append({"title": title, "source": src, "url": "https://example.com",
                       "published": now - hrs * 3600, "sentiment": round(s, 3),
                       "drivers": _tag(title)})
    overall = round(sum(i["sentiment"] for i in items) / len(items), 3)
    themes = {}
    for i in items:
        for d in i["drivers"]:
            themes[d] = themes.get(d, 0) + 1
    return {"items": items,
            "sentiment": {"score": overall, "label": _label(overall), "count": len(items)},
            "themes": sorted([{"name": k, "count": v} for k, v in themes.items()],
                              key=lambda x: -x["count"])}

def _mock_calendar() -> List[Dict]:
    now = int(time.time())
    base = [("CPI m/m", "High", 1), ("FOMC Statement", "High", 2),
            ("Fed Chair Powell Speaks", "High", 2), ("Unemployment Claims", "Medium", 3),
            ("Non-Farm Payrolls", "High", 5)]
    return [{"title": t, "currency": "USD", "impact": imp,
             "date": now + d * 86400} for t, imp, d in base]


# ---------- REAL ----------
def _parse_feeds(feeds: List[str], limit: int) -> List[Dict]:
    import feedparser
    seen, items = set(), []
    for url in feeds:
        try:
            parsed = feedparser.parse(url)
        except Exception:
            continue
        for e in parsed.entries[:40]:
            title = html.unescape(getattr(e, "title", "")).strip()
            if not title or title.lower() in seen:
                continue
            seen.add(title.lower())
            src = ""
            if hasattr(e, "source") and getattr(e.source, "title", None):
                src = e.source.title
            elif " - " in title:
                src = title.rsplit(" - ", 1)[-1]
            pub = 0
            if getattr(e, "published_parsed", None):
                pub = int(time.mktime(e.published_parsed))
            items.append({"title": title, "source": src or "news",
                           "url": getattr(e, "link", ""), "published": pub,
                           "sentiment": round(_sentiment(title), 3),
                           "drivers": _tag(title)})
    items.sort(key=lambda x: x["published"], reverse=True)
    return items[:limit]


async def get_news(limit: int = 30) -> Dict:
    if MOCK:
        return _mock_news()
    feeds = os.getenv("NEWS_FEEDS", "").split(",") if os.getenv("NEWS_FEEDS") else DEFAULT_FEEDS
    items = _parse_feeds([f.strip() for f in feeds if f.strip()], limit)
    if not items:
        return {"items": [], "sentiment": {"score": 0, "label": "no data", "count": 0}, "themes": []}
    overall = round(sum(i["sentiment"] for i in items) / len(items), 3)
    themes = {}
    for i in items:
        for d in i["drivers"]:
            themes[d] = themes.get(d, 0) + 1
    return {"items": items,
            "sentiment": {"score": overall, "label": _label(overall), "count": len(items)},
            "themes": sorted([{"name": k, "count": v} for k, v in themes.items()],
                              key=lambda x: -x["count"])}


async def get_calendar() -> List[Dict]:
    if MOCK:
        return _mock_calendar()
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            r = await client.get(CALENDAR_URL, headers={"User-Agent": "Mozilla/5.0"})
            r.raise_for_status()
            data = r.json()
    except Exception:
        return []
    import dateutil.parser as dp
    now = time.time()
    out = []
    for e in data:
        if e.get("country") != "USD":
            continue
        if e.get("impact") not in ("High", "Medium"):
            continue
        try:
            ts = int(dp.parse(e["date"]).timestamp())
        except Exception:
            continue
        if ts < now - 3600:
            continue
        out.append({"title": e.get("title", ""), "currency": e.get("country"),
                     "impact": e.get("impact"), "date": ts})
    out.sort(key=lambda x: x["date"])
    return out[:12]


def _templated_brief(news: Dict, calendar: List[Dict], gold_bias: Dict) -> str:
    s = news["sentiment"]
    parts = []
    parts.append(f"News sentiment is {s['label']} ({s['score']:+.2f}) across {s['count']} recent headlines.")
    if gold_bias:
        parts.append(f"Technical bias reads {gold_bias.get('label','?')} ({gold_bias.get('score',0):+.0f}).")
    if news["themes"]:
        top = ", ".join(f"{t['name']} ({t['count']})" for t in news["themes"][:3])
        parts.append(f"Dominant themes: {top}.")
    if calendar:
        nxt = calendar[0]
        when = time.strftime("%a %H:%M UTC", time.gmtime(nxt["date"]))
        parts.append(f"Next catalyst: {nxt['title']} ({nxt['impact']}) at {when}.")
    parts.append("Use as context, not a signal — let your technicals time entries.")
    return " ".join(parts)


async def get_brief(news: Dict, calendar: List[Dict], gold_bias: Dict) -> Dict:
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return {"summary": _templated_brief(news, calendar, gold_bias), "ai": False}

    model = os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001")
    headlines = "\n".join(f"- {i['title']} ({i['source']})" for i in news["items"][:25])
    cal = "\n".join(f"- {time.strftime('%a %H:%M UTC', time.gmtime(c['date']))} {c['title']} [{c['impact']}]"
                    for c in calendar[:8])
    prompt = (
        "You are a markets analyst writing a brief for a gold (XAUUSD) trader. "
        "Using only the inputs below, write a concise brief in 4 short labelled lines:\n"
        "DRIVERS: what is moving gold right now.\n"
        "BIAS: net lean (bullish/neutral/bearish) and why, in one sentence.\n"
        "RISKS: the main two-sided risks.\n"
        "CATALYSTS: the next scheduled events to watch.\n"
        "Be sober and factual. Make clear this is context, not a trade signal. "
        "Do not invent facts beyond the inputs.\n\n"
        f"TECHNICAL BIAS: {gold_bias.get('label')} ({gold_bias.get('score')})\n"
        f"NEWS SENTIMENT: {news['sentiment']['label']} ({news['sentiment']['score']})\n"
        f"HEADLINES:\n{headlines}\n\nUPCOMING USD EVENTS:\n{cal or '- none this week'}\n"
    )
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                         "content-type": "application/json"},
                json={"model": model, "max_tokens": 400,
                      "messages": [{"role": "user", "content": prompt}]},
            )
            r.raise_for_status()
            data = r.json()
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
            return {"summary": text.strip() or _templated_brief(news, calendar, gold_bias),
                    "ai": True, "model": model}
    except Exception as e:
        return {"summary": _templated_brief(news, calendar, gold_bias),
                "ai": False, "error": str(e)[:120]}
