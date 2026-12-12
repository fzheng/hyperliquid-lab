#!/usr/bin/env bash
set -euo pipefail

# One-click local Aoying system runner.
# Modes:
#   ./scripts/run_aoying.sh          # quick: ingest + derivatives + daily
#   ./scripts/run_aoying.sh full     # quick + SEC + exchange + calendars
#   ./scripts/run_aoying.sh watch    # watch loop with Aoying daily refresh
#   ./scripts/run_aoying.sh test     # unit tests only
# Options:
#   --no-install   skip venv/dependency setup
#   --open         open the generated report on macOS
#   --symbols BTC,ETH,SOL
#
# This script never places orders and never reads wallet keys.

MODE="quick"
DO_INSTALL=1
DO_OPEN=0
SYMBOLS="BTC,ETH,SOL,HYPE,XRP,DOGE"

while [[ $# -gt 0 ]]; do
  case "$1" in
    quick|full|watch|test)
      MODE="$1"
      shift
      ;;
    --no-install)
      DO_INSTALL=0
      shift
      ;;
    --open)
      DO_OPEN=1
      shift
      ;;
    --symbols)
      SYMBOLS="${2:?--symbols needs a value}"
      shift 2
      ;;
    -h|--help)
      sed -n '1,22p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p data/reports

if [[ ! -x .venv/bin/python ]]; then
  if [[ "$DO_INSTALL" -eq 0 ]]; then
    echo ".venv missing and --no-install set" >&2
    exit 1
  fi
  echo "Creating .venv..."
  python3 -m venv .venv
fi

PY=".venv/bin/python"

if [[ "$DO_INSTALL" -eq 1 ]]; then
  MARKER=".venv/.requirements-installed"
  if [[ ! -f "$MARKER" || requirements.txt -nt "$MARKER" ]]; then
    echo "Installing requirements..."
    "$PY" -m pip install -r requirements.txt
    touch "$MARKER"
  fi
fi

if [[ ! -f .env ]]; then
  echo "Note: .env not found. SEC filings need EVENT_RADAR_SEC_USER_AGENT in local .env."
elif ! grep -q '^EVENT_RADAR_SEC_USER_AGENT=.\+' .env; then
  echo "Note: EVENT_RADAR_SEC_USER_AGENT is empty in .env; SEC step may fail."
fi

run_step() {
  local name="$1"
  shift
  echo
  echo "==> $name"
  if "$@"; then
    echo "OK: $name"
  else
    echo "WARN: $name failed; continuing" >&2
  fi
}

if [[ "$MODE" == "test" ]]; then
  "$PY" -m unittest tests.test_event_radar -v
  exit 0
fi

if [[ "$MODE" == "watch" ]]; then
  echo "Starting watch loop. Ctrl+C to stop. No orders will be placed."
  exec "$PY" -m event_radar watch \
    --interval 300 \
    --min-score 60 \
    --alert-min-score 60 \
    --sec \
    --exchange \
    --aoying-daily \
    --alert-log data/alerts.jsonl
fi

run_step "Ingest RSS/news/market events" "$PY" -m event_radar ingest
run_step "Liquidation / basis" \
  "$PY" -m event_radar derivatives "$SYMBOLS" --out data/derivatives_report.md

if [[ "$MODE" == "full" ]]; then
  run_step "SEC filings" "$PY" -m event_radar sec-filings --forms 8-K,10-Q,10-K --days 14
  run_step "Exchange announcements" "$PY" -m event_radar exchange-announcements --days 14
  run_step "Hyperliquid universe diff" "$PY" -m event_radar hyperliquid-universe
  run_step "Earnings calendar" "$PY" -m event_radar earnings-calendar --days 14
  run_step "Macro calendar" "$PY" -m event_radar macro-calendar --days 14
  run_step "FOMC calendar" "$PY" -m event_radar fomc-calendar
fi

REPORT="data/reports/$(date +%F)-aoying.md"
run_step "Aoying daily report" "$PY" -m event_radar aoying-daily --out "$REPORT"

echo
echo "Done."
echo "Report: $ROOT/$REPORT"
echo "Derivatives: $ROOT/data/derivatives_report.md"
echo "No orders were placed."

if [[ "$DO_OPEN" -eq 1 ]]; then
  if command -v open >/dev/null 2>&1; then
    open "$REPORT"
  else
    echo "--open is only available where the macOS open command exists" >&2
  fi
fi
