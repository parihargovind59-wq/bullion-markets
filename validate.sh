#!/bin/sh
# One-command validation battery for the gold trend system.
# Usage: ./validate.sh          (or: sh validate.sh)
set -e
PY=$(command -v python3 || command -v python)

echo "================ 1/3 Gold futures, 10 years ================"
"$PY" backtest.py --symbol GC=F --strategy trend --years 10

echo "================ 2/3 Gold futures, recent 5 years ==========="
"$PY" backtest.py --symbol GC=F --strategy trend --years 5

echo "================ 3/3 Spot-gold proxy (GLD), 10 years ========"
"$PY" backtest.py --symbol GLD --strategy trend --years 10
