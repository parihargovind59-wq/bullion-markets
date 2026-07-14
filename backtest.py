"""
Backtester for the strategies in TRADER_PLAYBOOK.md.

Fetches daily candles from Yahoo Finance (keyless, same source as
providers.py), runs one of three long-only strategies with honest
next-open execution and ATR-based stops, and prints the metrics the
playbook asks you to verify BEFORE risking money:

  CAGR, Sharpe ratio, max drawdown, win rate, avg R, exposure,
  plus a Monte Carlo resample of the trade sequence (probability of
  loss, drawdown distribution, 5/50/95 percentile outcomes).

Usage
  python backtest.py --symbol GC=F --strategy trend --years 10
  python backtest.py --symbol RELIANCE.NS --strategy all
  python backtest.py --symbol ^NSEI --strategy breakout --risk 1.0 --capital 10000

No look-ahead: signals are computed on day i's close, fills happen at
day i+1's open. Stops are checked against the intraday low. One position
at a time. This still ignores slippage, commissions and gaps beyond the
open print, so treat results as an upper bound, not a promise.
"""
from __future__ import annotations
import argparse, math, random, statistics, sys, time
from typing import Dict, List, Optional

import httpx

from indicators import sma, atr

YF = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
TRADING_DAYS = 252


# ---------- data ----------
def fetch_candles(symbol: str, years: int) -> List[Dict]:
    rng = f"{years}y" if years < 100 else "max"
    with httpx.Client(timeout=20) as client:
        r = client.get(YF.format(symbol=symbol),
                       params={"range": rng, "interval": "1d"},
                       headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 404:
            sys.exit(f"Yahoo has no data for '{symbol}'. Try: GC=F or GLD (gold), "
                     f"^NSEI (Nifty), RELIANCE.NS (NSE stocks), GOLDBEES.NS (gold ETF in INR).")
        r.raise_for_status()
        res = r.json()["chart"]["result"][0]
    ts = res["timestamp"]
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(ts):
        c = q["close"][i]
        o = q["open"][i]
        if c is None or o is None:
            continue
        out.append({"t": t, "o": o, "h": q["high"][i], "l": q["low"][i],
                    "c": c, "v": q["volume"][i]})
    return out


# ---------- strategy signal functions ----------
# Each returns ("enter", stop_price) / ("exit", None) / (None, None),
# looking ONLY at candles[: i + 1] (data up to and including today's close).

def sig_trend(candles: List[Dict], i: int, pos: Optional[Dict]):
    closes = [c["c"] for c in candles[: i + 1]]
    s20, s50 = sma(closes, 20), sma(closes, 50)
    a = atr(candles[: i + 1], 14)
    if s20 is None or s50 is None or a is None:
        return None, None
    c = closes[-1]
    if pos is None:
        if s20 > s50 and c > s20:
            return "enter", c - 2.5 * a
    else:
        pos["stop"] = max(pos["stop"], c - 2.5 * a)  # ratchet trailing stop
        if s20 < s50:
            return "exit", None
    return None, None


def sig_breakout(candles: List[Dict], i: int, pos: Optional[Dict]):
    if i < 21:
        return None, None
    window = candles[max(0, i - 20): i]          # prior 20 days, excl. today
    hi20 = max(x["h"] for x in window)
    lo10 = min(x["l"] for x in candles[max(0, i - 10): i])
    a = atr(candles[: i + 1], 14)
    if a is None:
        return None, None
    c = candles[i]["c"]
    if pos is None:
        if c > hi20:
            return "enter", c - 2.0 * a
    else:
        if c < lo10:
            return "exit", None
    return None, None


def sig_meanrev(candles: List[Dict], i: int, pos: Optional[Dict]):
    closes = [c["c"] for c in candles[: i + 1]]
    s20, s200 = sma(closes, 20), sma(closes, 200)
    a = atr(candles[: i + 1], 14)
    if s20 is None or s200 is None or a is None:
        return None, None
    c = closes[-1]
    if pos is None:
        if c > s200 and c < s20 - 1.5 * a:       # pullback inside an uptrend
            return "enter", c - 2.0 * a
    else:
        pos["bars"] = pos.get("bars", 0) + 1
        if c >= s20 or pos["bars"] >= 10:        # target reached or time stop
            return "exit", None
    return None, None


STRATEGIES = {"trend": sig_trend, "breakout": sig_breakout, "meanrev": sig_meanrev}


# ---------- engine ----------
def run(candles: List[Dict], strategy: str, capital: float, risk_pct: float) -> Dict:
    sig = STRATEGIES[strategy]
    equity = capital
    pos: Optional[Dict] = None
    pending: Optional[str] = None      # order queued for next open
    pending_stop: Optional[float] = None
    trades: List[Dict] = []
    curve: List[float] = []
    days_in = 0

    for i in range(len(candles)):
        # 1. fill orders queued yesterday at today's open (no look-ahead)
        today = candles[i]
        if pending == "enter" and pos is None and pending_stop and pending_stop > 0:
            entry = today["o"]
            size = (equity * risk_pct / 100) / pending_stop
            pos = {"entry": entry, "stop": entry - pending_stop, "size": size,
                   "bars": 0, "risk_amt": equity * risk_pct / 100}
        elif pending == "exit" and pos is not None:
            trades.append(_close(pos, today["o"], equity))
            equity = trades[-1]["equity_after"]
            pos = None
        pending, pending_stop = None, None

        # 2. intraday stop check
        if pos is not None:
            if today["l"] is not None and today["l"] <= pos["stop"]:
                trades.append(_close(pos, pos["stop"], equity))
                equity = trades[-1]["equity_after"]
                pos = None

        # 3. compute signal on today's close for tomorrow's open
        action, stop_price = sig(candles, i, pos)
        if action == "enter" and pos is None:
            pending = "enter"
            pending_stop = today["c"] - stop_price  # stop distance in price terms
        elif action == "exit" and pos is not None:
            pending = "exit"

        # 4. mark to market
        if pos is not None:
            days_in += 1
            curve.append(equity + pos["size"] * (today["c"] - pos["entry"]))
        else:
            curve.append(equity)

    if pos is not None:  # close any open position at the last close
        trades.append(_close(pos, candles[-1]["c"], equity))
        equity = trades[-1]["equity_after"]
        curve.append(equity)

    return _metrics(trades, curve, capital, len(candles), days_in, strategy, risk_pct)


def _close(pos: Dict, price: float, equity: float) -> Dict:
    pnl = pos["size"] * (price - pos["entry"])
    return {"pnl": pnl, "r": pnl / pos["risk_amt"], "equity_after": equity + pnl}


def _metrics(trades, curve, capital, n_days, days_in, strategy, risk_pct) -> Dict:
    years = n_days / TRADING_DAYS
    final = curve[-1] if curve else capital
    cagr = (final / capital) ** (1 / years) - 1 if years > 0 and final > 0 else float("nan")
    rets = [curve[i] / curve[i - 1] - 1 for i in range(1, len(curve)) if curve[i - 1] > 0]
    sharpe = (statistics.mean(rets) / statistics.pstdev(rets) * math.sqrt(TRADING_DAYS)
              if len(rets) > 2 and statistics.pstdev(rets) > 0 else float("nan"))
    peak, maxdd = -1e18, 0.0
    for v in curve:
        peak = max(peak, v)
        if peak > 0:
            maxdd = max(maxdd, 1 - v / peak)
    wins = [t for t in trades if t["pnl"] > 0]
    return {
        "strategy": strategy, "risk_pct": risk_pct, "years": round(years, 1),
        "trades": len(trades),
        "win_rate": len(wins) / len(trades) if trades else float("nan"),
        "avg_r": statistics.mean(t["r"] for t in trades) if trades else float("nan"),
        "cagr": cagr, "sharpe": sharpe, "max_dd": maxdd,
        "exposure": days_in / n_days if n_days else 0.0,
        "final_equity": final, "r_list": [t["r"] for t in trades],
    }


# ---------- Monte Carlo ----------
def monte_carlo(r_list: List[float], capital: float, risk_pct: float,
                sims: int = 2000, seed: int = 42) -> Optional[Dict]:
    if len(r_list) < 10:
        return None
    rnd = random.Random(seed)
    finals, maxdds = [], []
    for _ in range(sims):
        eq, peak, dd = capital, capital, 0.0
        for _ in range(len(r_list)):
            r = rnd.choice(r_list)
            eq += eq * (risk_pct / 100) * r
            peak = max(peak, eq)
            dd = max(dd, 1 - eq / peak)
        finals.append(eq)
        maxdds.append(dd)
    finals.sort(); maxdds.sort()
    pct = lambda xs, p: xs[int(p / 100 * (len(xs) - 1))]
    return {
        "prob_loss": sum(1 for f in finals if f < capital) / sims,
        "p5": pct(finals, 5), "p50": pct(finals, 50), "p95": pct(finals, 95),
        "dd_median": pct(maxdds, 50), "dd_p95": pct(maxdds, 95),
    }


# ---------- report ----------
def report(m: Dict, capital: float):
    print(f"\n=== {m['strategy'].upper()}  ({m['years']}y, {m['trades']} trades, "
          f"risk {m['risk_pct']}%/trade) ===")
    print(f"  CAGR          {m['cagr']*100:8.2f} %")
    print(f"  Sharpe        {m['sharpe']:8.2f}")
    print(f"  Max drawdown  {m['max_dd']*100:8.2f} %")
    print(f"  Win rate      {m['win_rate']*100:8.1f} %")
    print(f"  Avg R/trade   {m['avg_r']:8.2f}")
    print(f"  Time in mkt   {m['exposure']*100:8.1f} %")
    print(f"  Final equity  {m['final_equity']:10.2f}  (start {capital:.0f})")
    mc = monte_carlo(m["r_list"], capital, m["risk_pct"])
    if mc:
        print(f"  Monte Carlo (2000 resamples of your own trade sequence):")
        print(f"    P(end below start)   {mc['prob_loss']*100:6.1f} %")
        print(f"    final equity 5/50/95 {mc['p5']:.0f} / {mc['p50']:.0f} / {mc['p95']:.0f}")
        print(f"    max DD median/95th   {mc['dd_median']*100:.1f}% / {mc['dd_p95']*100:.1f}%")
    else:
        print("  Monte Carlo: skipped (fewer than 10 trades - sample too small "
              "to say anything honest)")


def main():
    ap = argparse.ArgumentParser(description="Backtest playbook strategies on Yahoo daily data")
    ap.add_argument("--symbol", required=True,
                    help="Yahoo symbol, e.g. GC=F, XAUUSD=X, RELIANCE.NS, ^NSEI")
    ap.add_argument("--strategy", default="all", choices=[*STRATEGIES, "all"])
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--risk", type=float, default=1.0, help="%% of equity risked per trade")
    ap.add_argument("--capital", type=float, default=10000)
    ap.add_argument("--mock", action="store_true",
                    help="use synthetic candles (engine smoke test, no network)")
    args = ap.parse_args()

    if args.mock:
        from providers import _mock_candles
        print(f"MOCK mode: {args.years}y of synthetic candles (engine test only)")
        candles = _mock_candles(seed=7, n=args.years * TRADING_DAYS, base=2350.0)
    else:
        print(f"Fetching {args.years}y of daily candles for {args.symbol} ...")
        candles = fetch_candles(args.symbol, args.years)
    if len(candles) < 220:
        sys.exit(f"Only {len(candles)} candles - not enough history to test honestly.")
    print(f"{len(candles)} candles, "
          f"{time.strftime('%Y-%m-%d', time.gmtime(candles[0]['t']))} -> "
          f"{time.strftime('%Y-%m-%d', time.gmtime(candles[-1]['t']))}")

    names = list(STRATEGIES) if args.strategy == "all" else [args.strategy]
    for name in names:
        report(run(candles, name, args.capital, args.risk), args.capital)
    print("\nReminder: past performance never guarantees future results. "
          "Paper trade any strategy for 30+ trades before using real money.")


if __name__ == "__main__":
    main()
