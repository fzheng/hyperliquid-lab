# AGENTS.md — how to run and work on this repo

For any agent (or human) picking up this project cold. Read this first,
then `DESIGN.md` for origin/purpose and `AOYING_SYSTEM.md` for principles.

## What this is

An Aoying （熬鹰）-style event-driven trading research system plus a
Hyperliquid lab. The research layer (`event_radar/`) detects hot events,
measures attention/volume, maps transmission chains to second-order
assets, judges regime/liquidity and crowded/forced flow, drafts trade
tickets, gates them with risk budget + preflight, and accumulates
outcome samples. **It has no order-placement code.** `approve` and
`preflight` are discipline checks for human review only.

The Hyperliquid lab (repo root `main.py` etc.) is separate: paper /
testnet / live modes with hard guardrails. No real order has been
placed and no real key has been used in this project.

## Hard boundaries — do not cross

1. Email-scan stock setups must NOT define the system's universe,
   scoring, examples, or roadmap. The center is the Aoying system.
2. Do not integrate TradingView "Long & short 1h–1W v1.2" signals.
   The owner explicitly declined this.
3. Never place a real order or use real wallet keys without explicit
   step-by-step owner go-ahead. Live mode stays behind its confirmation
   phrase and default limits ($100/order, $500 position, $50 daily-loss
   halt, 1x leverage).
4. Secrets never enter git or chat: `.env`, `data/` (DB, reports, X
   OAuth tokens, accounts/state), `.venv/`, `reference/` are excluded
   from every push manifest. Verify `.env` is absent before pushing.
5. Every GitHub push needs the owner's approval for that push.
   "先不推送" means keep building locally and batch.
6. Attention/crowding/options/liquidation data are evidence, never an
   opening recommendation. No ticket candidate → report
   "watchlist only, no forced trade". Never invent a target price;
   a ticket without target/trigger/invalidation must BLOCK.
7. Process samples (skipped/not_triggered/expired) never enter the R
   series. Only closed tickets with realized R count toward the
   30-closed validation threshold. Report the honest count.

## Setup

```bash
git clone git@github.com:fzheng/hyperliquid-lab.git   # SSH, not HTTPS
cd hyperliquid-lab
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env   # then fill local values; never commit .env
```

`.env` keys that matter (all optional except SEC):

- `EVENT_RADAR_SEC_USER_AGENT` — required for SEC EDGAR, format
  `Name email@example.org` (SEC fair-access). Without it sec-filings
  fails cleanly.
- `X_CLIENT_ID` / `X_CLIENT_SECRET` — X OAuth (see `X_SOURCE.md`).
- `X_BEARER_TOKEN` — alternative for watchlist-only fetch.
- `ALPACA_API_KEY_ID`/`ALPACA_API_SECRET_KEY`, `POLYGON_API_KEY` —
  optional equity minute bars; Yahoo is the keyless default.
- `EVENT_RADAR_WEBHOOK_TOKEN` — required to run the webhook receiver.

## Run it

```bash
./scripts/run_aoying.sh            # quick: ingest + derivatives + daily report
./scripts/run_aoying.sh full       # + SEC, exchange, earnings/macro/FOMC calendars
./scripts/run_aoying.sh full --open
./scripts/run_aoying.sh watch      # 5-min watch loop, alerts deduped, daily refresh
./scripts/run_aoying.sh test       # unit tests
./scripts/daily_aoying.sh --dry-run
./scripts/daily_aoying.sh full     # scheduled-run entry (see AUTOMATION.md)
```

`full` takes minutes; Nasdaq calendar endpoints are the slow part
(several seconds per trading day, unofficial/keyless). A single step
failing prints WARN and continues — check the log, don't assume the
whole run failed.

Daily automation on macOS: launchd template
`scripts/com.fzheng.aoying-daily.plist`, weekdays 08:00 + 17:30.
Install steps in `AUTOMATION.md`.

## Core commands

```bash
.venv/bin/python -m event_radar universe
.venv/bin/python -m event_radar ingest
.venv/bin/python -m event_radar attention --hours 24 --baseline-hours 72 --limit 15
.venv/bin/python -m event_radar aoying-score --hours 24 --limit 20
.venv/bin/python -m event_radar transmission NVDA --direction 1
.venv/bin/python -m event_radar regime
.venv/bin/python -m event_radar crowded --limit 15
.venv/bin/python -m event_radar derivatives BTC,ETH,SOL,HYPE,XRP,DOGE
.venv/bin/python -m event_radar aoying-daily --out data/reports/aoying-daily.md
.venv/bin/python -m event_radar risk-budget --equity 100000
.venv/bin/python -m event_radar x-status
.venv/bin/python -m event_radar x-fetch --mode watchlist --max-accounts 20 --max-results 20
.venv/bin/python -m event_radar samples --pending-only
.venv/bin/python -m unittest tests.test_event_radar -q
```

Ticket lifecycle (all human-gated):

```bash
.venv/bin/python -m event_radar draft-ticket <event_id> --preview
.venv/bin/python -m event_radar ticket <event_id> --symbol NVDA --side long \
  --trigger 100 --invalidation 97.5 --target 106 --equity 100000
.venv/bin/python -m event_radar preflight <ticket_id> --equity 100000
.venv/bin/python -m event_radar approve <ticket_id> --note "levels checked"
.venv/bin/python -m event_radar outcome <ticket_id> --status not_triggered \
  --reason "..." --lesson "..."
.venv/bin/python -m event_radar samples --out data/sample_library.md \
  --export-jsonl data/samples.jsonl --export-csv data/samples.csv
```

Auto-drafts are forced `draft_research` with mechanical placeholder
levels; a human must replace/confirm levels before approval. Drafts
refuse `ignore`-bucket events unless `--force` (research scaffolding).

## State and data

- SQLite DB: `data/event_radar.db` (point-in-time: first `observed_at`
  is preserved; duplicates keep the first copy; scores are not
  rewritten after the fact).
- Reports: `data/reports/YYYY-MM-DD-aoying.md`, `data/sample_library.md`.
- Risk budget: repo-root `risk_budget.json` (v1, owner-approved);
  local override `data/risk_budget.json` or `AOYING_RISK_BUDGET` path.
- X watchlist: 18 default accounts in `event_radar/xsource.py`
  (`DEFAULT_WATCH_ACCOUNTS`); override via `data/x_accounts.json`
  (`x-accounts --add/--remove`) or `X_WATCH_ACCOUNTS`. Credibility
  priors in `event_radar/newsflow.py`.
- **Code syncs via git; data does not.** Each machine has its own DB,
  samples, experiment registry, and X tokens. Sample counts differ
  per machine — say which DB you read.

## Known source limits (don't claim otherwise)

- BLS RSS returns 403; Coinbase blog RSS is Cloudflare-blocked;
  Binance/Bybit derivatives are region-blocked. None are connected.
- Nasdaq earnings/macro calendars and Yahoo minute bars are unofficial
  endpoints: fine for research, verify before trading use.
- Options volume/OI and premium proxy do not identify buyer/seller or
  open/close intent. FINRA short volume includes market-making.
- OKX liquidations are one venue's capped recent window: forced flow
  already executed, not remaining liquidation levels.
- X fetch blocks explicitly without a token; the watchlist existing
  does not mean X is connected. Verify with a real `x-fetch` read.

## Making changes

1. Build exactly the step the owner picks; offer 2 concrete next
   directions when a step completes.
2. Add/extend tests in `tests/test_event_radar.py`; run the full suite
   (33 tests as of 2026-12-15) before reporting done.
3. Update docs in the same change: `DESIGN.md` completed/unfinished,
   plus `README.md` / `EVENT_RADAR.md` / `AOYING_SYSTEM.md` /
   `X_SOURCE.md` / `AUTOMATION.md` as relevant. No orphan appendices.
4. Verify with a live read when the change touches data paths, and
   timestamp any market numbers you report.
5. Push only after owner approval; manifest excludes `.env`, `data/`,
   `.venv/`, caches, `reference/`, sync metadata. Verify remote head
   before and after.

## Doc map

- `DESIGN.md` — origin, purpose, design, completed/unfinished, roadmap
- `AOYING_SYSTEM.md` — principles, scoring, universe, roadmap order
- `EVENT_RADAR.md` — module/command detail
- `X_SOURCE.md` — X routes, OAuth setup, watchlist v1
- `AUTOMATION.md` — daily scheduled runs (launchd/cron)
- `README.md` — entry point and command overview
