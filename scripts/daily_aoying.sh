#!/usr/bin/env bash
set -uo pipefail

# Daily Aoying automation: one scheduled run = ingest + derivatives +
# (full: SEC/exchange/calendars) + watch --once alerts + Aoying daily
# report + sample library export. Never places orders, never reads keys.
#
# Usage:
#   ./scripts/daily_aoying.sh            # full run (default)
#   ./scripts/daily_aoying.sh quick      # ingest + derivatives + report
#   ./scripts/daily_aoying.sh --dry-run  # print steps, run nothing
#
# Scheduling: see AUTOMATION.md (macOS launchd template + cron example).

MODE="full"
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    quick|full) MODE="$arg" ;;
    --dry-run) DRY_RUN=1 ;;
    -h|--help) sed -n '1,16p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $arg" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p data/reports data/logs
TODAY="$(date +%F)"
LOG="data/logs/${TODAY}-daily.log"
REPORT="data/reports/${TODAY}-aoying.md"
PY=".venv/bin/python"

steps=(
  "run_aoying $MODE"
  "watch --once (alerts, deduped)"
  "x-fetch watchlist (only if token configured)"
  "samples export (jsonl/csv/report)"
)

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "Dry run ($MODE). Steps:"
  printf ' - %s\n' "${steps[@]}"
  echo "Report: $ROOT/$REPORT"
  echo "Log: $ROOT/$LOG"
  exit 0
fi

# Single-instance lock (mkdir is atomic); stale locks older than 6h are cleared.
LOCK="data/.daily_aoying.lock"
if [[ -d "$LOCK" ]]; then
  if [[ -n "$(find "$LOCK" -maxdepth 0 -mmin +360 2>/dev/null)" ]]; then
    rmdir "$LOCK" 2>/dev/null || true
  fi
fi
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "Another daily run is in progress ($LOCK); exiting." | tee -a "$LOG"
  exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

if [[ ! -x "$PY" ]]; then
  echo ".venv missing; run ./scripts/run_aoying.sh once first." | tee -a "$LOG" >&2
  exit 1
fi

{
  echo "=== daily_aoying $MODE $(date '+%F %T %Z') ==="
  ./scripts/run_aoying.sh "$MODE" --no-install || echo "WARN: run_aoying failed"
  echo "==> watch --once"
  "$PY" -m event_radar watch --once --min-score 60 --alert-min-score 60 \
    --alert-log data/alerts.jsonl || echo "WARN: watch failed"
  # X fetch only when a token is actually configured; never print values.
  if grep -qE '^(X_BEARER_TOKEN|X_CLIENT_ID)=.+' .env 2>/dev/null; then
    echo "==> x-fetch watchlist"
    "$PY" -m event_radar x-fetch --mode watchlist --max-accounts 20 --max-results 20 \
      || echo "WARN: x-fetch failed"
  else
    echo "==> x-fetch skipped (no X token configured)"
  fi
  echo "==> samples export"
  "$PY" -m event_radar samples --out data/sample_library.md \
    --export-jsonl data/samples.jsonl --export-csv data/samples.csv \
    || echo "WARN: samples export failed"
  echo "=== done $(date '+%F %T %Z') report=$REPORT ==="
} >>"$LOG" 2>&1

# Keep last 30 daily logs.
ls -t data/logs/*-daily.log 2>/dev/null | tail -n +31 | xargs -r rm -f

echo "Daily run complete."
echo "Report: $ROOT/$REPORT"
echo "Log: $ROOT/$LOG"
grep -E "Action queue|no ticket candidate|ticket_candidate|backfill outcome" "$REPORT" 2>/dev/null | head -5 || true
echo "No orders were placed."
