# The Bullion Markets Trader Playbook

A complete setup for trading **gold (XAU)** and **NSE equities**, built on the
tools already in this repository. It covers every topic in the classic
"13 prompts" checklist — strategy generation, backtesting, risk-reward,
regime detection, multi-factor, optimization, portfolio construction, trade
setups, Monte Carlo, drawdowns, macro, and edge — but grounded in numbers
**you generate yourself** with `backtest.py`, not numbers someone made up.

---

## 0. Read this first (the part the Instagram posts skip)

- **Nobody can hand you a guaranteed-profitable strategy.** If a strategy's
  edge were certain and public, it would already be arbitraged away. What a
  professional actually has: a small statistical edge, ruthless risk control,
  and the discipline to survive long enough for the edge to play out.
- **Your job as a beginner is not to make money. It is to not lose money
  while you collect data on yourself.** Expect the first 6–12 months to be
  tuition.
- **Every claim in this playbook is testable.** Run `backtest.py` before you
  believe anything — including this document.

---

## 1. Strategy generation — three complete strategies

All three are implemented exactly as written in [`backtest.py`](backtest.py),
long-only, daily timeframe, sized off $10,000 capital and 1% risk per trade
(change with `--capital` and `--risk`).

### Strategy A — Trend following (`--strategy trend`)
Best fit: **gold (GC=F / XAUUSD)**, index ETFs.

| Component | Rule |
|---|---|
| Indicators | SMA(20), SMA(50), ATR(14) — same functions as `indicators.py` |
| Entry | SMA20 > SMA50 **and** close > SMA20 → buy next open |
| Initial stop | entry − 2.5 × ATR(14) |
| Trailing stop | ratchets up to close − 2.5 × ATR, never down |
| Exit | trailing stop hit, or SMA20 crosses under SMA50 |
| Take-profit | none — trend trades die by trailing stop, that's the point |
| Works best | sustained one-directional markets (gold in a rate-cut cycle) |
| Breaks in | choppy, range-bound markets → death by whipsaw |
| Edge rationale | slow diffusion of macro information; herding causes trends to persist longer than random |

### Strategy B — Breakout (`--strategy breakout`)
Best fit: **momentum NSE names** your scanner ranks highly.

| Component | Rule |
|---|---|
| Indicators | 20-day highest high, 10-day lowest low (Donchian), ATR(14) |
| Entry | close above the prior 20-day high → buy next open |
| Initial stop | entry − 2.0 × ATR(14) |
| Exit | close below the prior 10-day low, or stop hit |
| Works best | after volatility compression; new all-time-high regimes |
| Breaks in | false-breakout ranges; low-liquidity names that gap against you |
| Edge rationale | breakouts force short covering and pull in trend followers; anchoring makes traders fade new highs too early |

### Strategy C — Pullback mean reversion (`--strategy meanrev`)
Best fit: **large-cap NSE stocks in uptrends** (your Nifty-50 universe).

| Component | Rule |
|---|---|
| Indicators | SMA(20), SMA(200), ATR(14) |
| Regime filter | close > SMA(200) — only buy dips inside uptrends |
| Entry | close < SMA20 − 1.5 × ATR → buy next open |
| Stop | entry − 2.0 × ATR(14) |
| Take-profit | close back at/above SMA20 |
| Time stop | 10 bars — if the bounce hasn't come, the thesis is wrong |
| Works best | orderly bull markets with regular 3–5% dips |
| Breaks in | trend reversals — the "dip" keeps dipping. The 200-SMA filter and time stop exist precisely for this |
| Edge rationale | short-term overreaction to news inside intact long-term trends |

---

## 2. Backtesting — get your own numbers

```bash
# Gold, 10 years, all three strategies
python backtest.py --symbol GC=F --strategy all --years 10

# A Nifty stock, or the index itself
python backtest.py --symbol RELIANCE.NS --strategy breakout --years 10
python backtest.py --symbol ^NSEI --strategy trend --years 10
```

You get **CAGR, Sharpe, max drawdown, win rate, avg R, exposure**, and a
Monte Carlo resample — the exact metrics list from the checklist.

How to read the output:
- **Sharpe < 0.5** → not worth trading as-is. 0.5–1.0 is respectable for a
  single simple system. Anything above ~2 on a daily system should make you
  suspicious of a bug, not proud.
- **Win rate is meaningless alone.** Trend systems win 30–40% of the time and
  still profit because winners are multiples of losers. Judge
  `win_rate × avg_win − loss_rate × avg_loss` (expectancy), which `avg R`
  summarizes: positive avg R = positive expectancy.
- **Fewer than ~30 trades = no conclusion.** The script refuses to run Monte
  Carlo under 10 trades for this reason.
- The engine fills at the **next open** after a signal (no look-ahead) but
  ignores slippage and commissions — treat every result as an **upper bound**.

What breaks each system is listed per-strategy above. Verify it yourself:
run trend on 2015–2019 gold vs 2020–2022 gold and watch the same rules
produce different results. That variation is normal, not failure.

---

## 3. Risk-reward analysis — the actual job

**Risk per trade: 1% of equity. Never more than 2%. This is the one rule
that is not negotiable.**

Position size formula (this is what `backtest.py` does internally):

```
risk_amount   = equity × 1%
stop_distance = entry_price − stop_price
position_size = risk_amount / stop_distance
```

Example: $10,000 account, gold at 2400, stop at 2370 → risk $100 over a $30
stop → 3.33 oz-equivalent (size your MT5 lots accordingly).

- Think in **R multiples**: a trade risking $100 that makes $250 is +2.5R.
  Your journal, your backtests, and your self-talk should all be in R.
- Minimum reward-to-risk at entry: **1.5R for mean reversion, open-ended for
  trend/breakout** (the trailing stop defines it after the fact).
- Drawdown patterns: at 1% risk, a 10-loss streak = ~9.6% drawdown. At 5%
  risk, the same streak = ~40% and you're functionally dead. Streaks of 8–12
  losses are *statistically expected* in trend systems — size for them.

Three ways to reduce risk (checklist item): (1) halve size whenever equity is
>10% below its peak; (2) skip entries in the 30 min around red-flag events on
your `/calendar` endpoint (Fed, CPI, RBI); (3) cap total open risk at 3%
across all positions. Two ways to raise returns without raising risk:
(1) trade the same signals across uncorrelated instruments (gold + Nifty
names) so capital is used more often at the same per-trade risk; (2) remove
your discretionary overrides — in most journals the manually-skipped trades
outperform the taken ones.

---

## 4. Market regime detection — you already built it

Your `/gold` endpoint runs `indicators.bias()`: price vs 20/50 SMA, 5-day
momentum, and position in the 20-day range → score −100…+100.

| Bias score | Regime | Trade | Avoid |
|---|---|---|---|
| ≥ +35 (bullish) | uptrend | Trend (A), Breakout (B) | shorting, fading strength |
| −35…+35 (neutral) | range/chop | Mean reversion (C), or nothing | trend entries — whipsaw zone |
| ≤ −35 (bearish) | downtrend | stand aside (these systems are long-only) | "buying the dip" without the 200-SMA filter |

Volatility check: `atrPct` from `/nse/scan`. If a stock's ATR% has doubled
versus its norm, halve position size — same rupee risk, wilder ride.

**"What to avoid right now"** is the more valuable half of regime detection:
the neutral zone is where beginners donate money by forcing trades.

---

## 5. Multi-factor strategy — your scanner is one

`/nse/scan` already computes the factors; here's the weighting scheme:

| Factor | Field | Logic | Weight |
|---|---|---|---|
| Momentum | `riskAdjMomentum` | 20d return ÷ realized vol (Sharpe-like) | 40% |
| Trend | `biasScore` | structure score from `bias()` | 30% |
| Volatility | `atrPct` | prefer moderate (1–3%); penalize extremes | 15% |
| Structure/value proxy | `rr` | room to 20d high vs drop to 20d low | 15% |

Process: rank the universe by the weighted score → take the **top 5** → equal
rupee-risk per name (1% each) → **rebalance weekly** (daily = churn and
costs). Example portfolio: whatever the top 5 is *this* week — the point of a
factor system is that you don't get attached to names.

---

## 6. Strategy optimization — without lying to yourself

Goals per the checklist: raise Sharpe, cut drawdown. The honest procedure:

1. Change **one parameter at a time** (e.g. trend stop 2.5× → 2.0× or 3.0×
   ATR) and rerun `backtest.py`. Keep a before/after table.
2. **Walk-forward split:** tune only on the first ~7 years, then run the
   tuned settings once on the last ~3 years. If out-of-sample collapses, you
   optimized noise. Revert.
3. A parameter is only trustworthy if its **neighbors also work**. If 2.5×
   ATR is great but 2.0× and 3.0× both lose, 2.5 is a coincidence.
4. Filters worth testing: skip entries when ATR% > 2× its 1y average
   (volatility filter); require volume above its 20d average on breakouts.
5. Hard rule: **more than ~5 tuned parameters = curve fitting.** The three
   strategies here have 2–3 each. Keep it that way.

---

## 7. Portfolio construction

For a $10,000 account trading this stack (gold + NSE + cash), by risk
tolerance and a 1–3 year horizon:

| Sleeve | Low risk | Medium | High | Why it's included |
|---|---|---|---|---|
| Gold trend system (A) | 20% | 30% | 35% | crisis hedge; low correlation to equities; trends hard in macro shifts |
| NSE factor top-5 (§5) | 20% | 35% | 45% | equity growth engine; momentum premium |
| NSE mean reversion (C) | 0% | 10% | 15% | harvests chop that hurts the other two |
| Cash / liquid fund | 60% | 25% | 5% | dry powder; drawdown dampener; the position that lets you think |

Expected return and volatility: **generate them, don't quote them** — run
each sleeve through `backtest.py` and combine (the Monte Carlo block gives
you the drawdown distribution per sleeve). Any fixed number printed here
would be fiction. Rebalance sleeves quarterly or when one drifts >10 points
from target.

---

## 8. Trade setup generation — the daily routine

Signals must come from data on the day — not from a document written in the
past. The routine (15 minutes, before market open):

1. `GET /brief` — sentiment, themes, catalysts. Red-flag event today? → no
   new entries around it.
2. `GET /gold` — bias score → which strategy class is allowed today (§4).
3. `GET /nse/scan` — rank by §5 weights, shortlist top 5.
4. For each candidate compute, **before entry**: entry price, stop
   (2×ATR), target or trail rule, size from the §3 formula, and one sentence
   of technical + one of macro reasoning. **No sentence, no trade.**
5. Log it in the journal (§14) — win or lose.

That's the checklist's "entry, stop-loss, take-profit, risk-reward,
reasoning" — produced fresh each day by you, which is the only version that
works.

---

## 9. Monte Carlo simulation

Built into `backtest.py` (runs automatically after each backtest): it
resamples **your own trade sequence** 2,000 times and reports probability of
ending below starting capital, the 5/50/95th percentile outcomes, and the
median and 95th-percentile max drawdown.

Robust vs fragile:
- **Robust:** P(loss) low, and the 5th-percentile path is survivable (you'd
  keep trading through it). The strategy's fate doesn't hinge on trade order.
- **Fragile:** fine median but a brutal 95th-percentile drawdown → the same
  trades in unlucky order break you. Cut risk per trade until the 95th
  percentile drawdown is one you can actually sit through.

Worst case beyond the simulation: overnight gaps through stops (the engine
fills stops at the stop price; reality can be worse), correlated losses
across your five NSE names on an index-wide down day. Monte Carlo can't see
those — your 3% total-open-risk cap (§3) is the defense.

---

## 10–11. Drawdown analysis and the recovery protocol

Get your max drawdown and recovery time from `backtest.py` output — per
strategy, per instrument. Then internalize the asymmetry:

| Drawdown | Gain needed to recover |
|---|---|
| −10% | +11% |
| −20% | +25% |
| −33% | +50% |
| −50% | +100% |

**Three ways to reduce drawdowns:**
1. The regime filter (§4) — most trend-system drawdown accrues in neutral
   markets it shouldn't have been trading.
2. Anti-martingale sizing: risk 1% of **current** equity, so size shrinks
   automatically in a losing streak (this is how `backtest.py` sizes).
3. Equity circuit breaker: −10% from peak → halve risk to 0.5%; −15% → stop,
   review journal, paper trade until you understand why.

**Position sizing improvements:** volatility-normalized size (rupee risk ÷
ATR distance — already the §3 formula) beats fixed lots everywhere it's
tested; and cap any single position at 20% of equity notional regardless of
how tight the stop makes the formula's answer.

---

## 12. Macro-based strategy (gold's home turf)

| Factor | Gold (XAU) | NSE equities | Watch via |
|---|---|---|---|
| Interest rates ↑ | headwind (gold pays no yield; real rates are its gravity) | headwind, esp. financials/growth | Fed + RBI events on `/calendar` |
| Inflation ↑ | tailwind *if* real rates stay low; hostile if hikes outpace | margin squeeze; mixed | CPI prints on `/calendar`, themes in `/brief` |
| Growth ↓ / risk-off | tailwind (safe-haven bid) | headwind | `/brief` sentiment turning negative |
| USD ↑ | headwind (gold is priced in USD) | FII outflow pressure | DXY |

Entry/exit signals from macro: macro sets **direction permission**, technicals
set **timing**. Example trade: CPI surprises low → market prices cuts → real
rates fall → gold bias flips bullish on your `/gold` endpoint → take the next
Strategy-A entry signal, normal 2.5×ATR stop. Example on the avoid side:
strong US jobs print + hawkish Fed → skip gold longs that week even if the
20/50 cross is still technically bullish. Never trade *into* the release
itself — spreads blow out and stops get hunted in the first minutes.

---

## 13. Alpha and edge detection — what's realistically available to you

Underexploited opportunities for a small retail trader (your *actual* edges —
none of them are secret indicators):

**Behavioral inefficiencies**
1. **Post-event overreaction** in large-cap NSE names: single-stock bad news
   inside an intact uptrend → Strategy C's setup. Most traders miss it
   because buying red days is psychologically hard — that difficulty *is*
   the edge. Execute: 200-SMA filter, 1.5×ATR discount, time stop, mechanical.
2. **Trend persistence** post-macro-shift in gold: traders anchor to old
   price levels and fade moves after regime changes. Execute: Strategy A and
   the patience to hold through pullbacks instead of banking +1R.

**Market structure gaps**
3. **Size itself.** You can enter and exit Nifty-50 names without moving the
   price; funds can't. Your only structural advantages are small size, no
   career risk, and the option to hold 60% cash with nobody asking why.
   Most traders throw all three away by overtrading.

Why most traders miss these: they need discipline rather than cleverness, and
they pay off over months rather than days. Step-by-step execution for all of
them is §§1, 4, 8 of this document — that's not a coincidence; a real edge is
just a boring process, repeated.

---

## 14. The 90-day beginner ramp (do this, in order)

**Days 1–30 — paper.** Run the §8 routine daily against your own service.
Log every signal in the journal below. Risk: zero real money. Also run
`backtest.py` on 5 symbols × 3 strategies and read every number.

**Days 31–60 — tiny real.** Smallest possible size (1 share / 0.01 lots).
Goal is executing stops without flinching, not profit. Risk per trade 0.25%.

**Days 61–90 — 0.5–1% risk,** only if your journal shows: ≥30 logged trades,
every stop honored, no revenge trades. Any of those missing → repeat the
previous phase. This gate is the whole system.

**Journal template (one line per trade):**

```
date | symbol | strategy(A/B/C) | bias@entry | entry | stop | size | exit | R | followed_plan(Y/N) | note
```

The `followed_plan` column is the one that predicts whether you'll make it.

---

## Final disclaimers, because they're true

This playbook is education, not investment advice. Backtested performance —
even honestly backtested — does not guarantee future results. Gold CFDs and
leveraged MT5 products can lose more than your deposit. Never trade money
whose loss would change your life, and check SEBI/local regulations for the
products you trade.
