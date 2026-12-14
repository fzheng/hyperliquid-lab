from __future__ import annotations

import argparse
import json
import os
import time
from datetime import date, timedelta
from pathlib import Path

from .alerts import alert_decision, build_alert, dispatch_alert, render_alert
from .attention import (
    build_attention,
    fetch_equity_contexts,
    fetch_hyperliquid_contexts,
    load_market_state,
    render_attention,
    save_market_state,
)
from .aoying import aoying_score, rank_aoying_events, render_aoying_scores
from .aoying_daily import build_aoying_daily, render_aoying_daily
from .crowded import analyze_crypto, analyze_equity, rank_crowded, render_crowded
from .draft import draft_ticket, render_draft
from .daily import render_daily_report
from .derivatives import (
    analyze_derivatives,
    derivatives_event,
    fetch_okx_derivatives,
    hyperliquid_basis_rows,
    render_derivatives,
)
from .earnings import fetch_earnings_calendar
from .entities import transmission_paths
from .exchanges import fetch_exchange_announcements, hyperliquid_universe_events
from .macro import fetch_fomc_calendar, fetch_macro_calendar
from .ingest import (
    hyperliquid_market_events,
    import_jsonl,
    ingest_sources,
    load_sources,
    normalize_event,
)
from .models import Event, iso, parse_dt, utcnow
from .newsflow import ingest_payload, run_webhook_server
from .outcomes import (
    OUTCOME_STATUSES,
    TERMINAL_STATUSES,
    build_outcome,
    render_outcome,
    render_review,
)
from .preflight import preflight_ticket, render_preflight
from .positioning import (
    diff_options_snapshots,
    fetch_finra_short_volume,
    fetch_options_snapshot,
    fetch_short_interest,
    positioning_event,
    render_positioning,
)
from .prices import CRYPTO_SYMBOLS, cache_bars_csv, fetch_equity_bars
from .regime import classify_regime, fetch_equity_moves, render_regime
from .risk_budget import load_risk_budget, render_risk_budget
from .samples import build_samples, export_csv, export_jsonl, render_samples
from .reactions import compute_reaction, fetch_hyperliquid_bars, load_bars_csv, render_reaction
from .sec import DEFAULT_WATCHLIST, SecConfigurationError, fetch_sec_events
from .store import EventStore
from .transmission import discover_second_order, event_transmission, render_transmission
from .universe import EQUITY_EVENT_NODES, universe_summary
from .validation import make_run, register_experiment, render_experiment
from .xsource import (
    XApiError,
    XClient,
    ingest_x_payload,
    load_accounts,
    load_state,
    newest_id,
    save_accounts,
    save_state,
    current_user_token,
    refresh_oauth_tokens,
    run_oauth_login,
    x_status,
)
from .tickets import create_ticket, render_report, render_ticket, validate_ticket

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "data" / "event_radar.db"


def _load_local_env() -> None:
    """Load PROJECT_ROOT/.env without overriding real environment variables."""
    env_path = PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _store(args: argparse.Namespace) -> EventStore:
    return EventStore(args.db)


def _print_event(event: Event, score) -> None:
    paths = transmission_paths(event.entities)
    exposure = ", ".join(f"{p['symbol']}({p['strength']:.2f})" for p in paths[:5]) or "unmapped"
    print(f"{score.total:5.1f} {score.grade:6} {event.id[:10]}  {event.title}")
    print(
        f"      {event.source} | published {event.published_at} | entities "
        f"{','.join(event.entities) or '-'} | exposure {exposure}"
    )
    print(f"      direction {score.direction:+d} | {score.forced_flow}")


def _parse_r_series(text: str) -> list[float]:
    return [float(item) for item in text.replace(";", ",").split(",") if item.strip()]


def cmd_experiment_register(args) -> int:
    store = _store(args)
    try:
        experiment = register_experiment(
            family=args.family,
            name=args.name,
            hypothesis=args.hypothesis,
            strategy=args.strategy,
            params=json.loads(args.params) if args.params else {},
            universe=args.universe,
            timeframe=args.timeframe,
            data_source=args.data_source,
            point_in_time=args.point_in_time,
            costs_included=args.costs_included,
            train_window=args.train_window,
            test_window=args.test_window,
            kill_criteria=args.kill_criteria,
        )
        store.save_experiment(experiment)
        print(render_experiment(experiment, [], store.family_trial_count(args.family)))
    finally:
        store.close()
    return 0


def cmd_experiment_run(args) -> int:
    store = _store(args)
    try:
        experiment = store.get_experiment(args.experiment_id)
        if not experiment:
            print("experiment not found")
            return 1
        if args.from_outcomes:
            latest: dict[str, object] = {}
            for outcome in store.list_outcomes(limit=1000):
                latest.setdefault(outcome.ticket_id, outcome)
            series = [
                outcome.realized_r
                for outcome in latest.values()
                if outcome.realized_r is not None
            ]
        else:
            series = _parse_r_series(args.r_series)
        perturbation = json.loads(args.perturbation) if args.perturbation else None
        run = make_run(
            experiment,
            series,
            trial_count=store.family_trial_count(experiment["family"]),
            oos_series=_parse_r_series(args.oos_r_series) if args.oos_r_series else None,
            perturbation=perturbation,
            notes=args.notes,
        )
        store.save_experiment_run(run)
        experiment["status"] = "completed"
        store.save_experiment(experiment)
        print(
            render_experiment(
                experiment,
                store.list_experiment_runs(experiment["id"]),
                store.family_trial_count(experiment["family"]),
            )
        )
    finally:
        store.close()
    return 0


def cmd_experiments(args) -> int:
    store = _store(args)
    try:
        experiments = store.list_experiments(limit=args.limit)
        if not experiments:
            print("no experiments registered")
        for experiment in experiments:
            runs = store.list_experiment_runs(experiment["id"])
            print(
                render_experiment(
                    experiment, runs, store.family_trial_count(experiment["family"])
                )
            )
            print()
    finally:
        store.close()
    return 0


def cmd_experiment_promote(args) -> int:
    store = _store(args)
    try:
        experiment = store.get_experiment(args.experiment_id)
        if not experiment:
            print("experiment not found")
            return 1
        runs = store.list_experiment_runs(experiment["id"])
        if not runs or not runs[0]["gates"]["promotable"]:
            blockers = runs[0]["gates"]["blockers"] if runs else ["no runs"]
            print("promotion blocked: " + "; ".join(blockers))
            return 1
        experiment["status"] = "promoted"
        store.save_experiment(experiment)
        print(f"{experiment['id'][:10]} promoted. Gates passed; size still needs a risk budget.")
    finally:
        store.close()
    return 0


def cmd_validation_report(args) -> int:
    store = _store(args)
    try:
        lines = ["# Strategy validation registry", ""]
        experiments = store.list_experiments(limit=200)
        lines.append(f"Registered experiments: {len(experiments)}")
        families: dict[str, int] = {}
        for experiment in experiments:
            families[experiment["family"]] = families.get(experiment["family"], 0) + 1
        for family, count in sorted(families.items()):
            lines.append(f"- Family `{family}`: {count} trials (multiple-testing denominator)")
        lines.append("")
        for experiment in experiments:
            lines.append(
                render_experiment(
                    experiment,
                    store.list_experiment_runs(experiment["id"]),
                    store.family_trial_count(experiment["family"]),
                )
            )
            lines.append("")
        lines.append(
            "Note: expectancy from a handful of trades is not an edge estimate. "
            "Promotion gates require point-in-time data, costs, sample size, "
            "bootstrap CI, family-wise multiple-testing clearance, drawdown limit, "
            "and positive out-of-sample expectancy."
        )
        text = "\n".join(lines)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(f"wrote {args.out}")
        print(text)
    finally:
        store.close()
    return 0


def cmd_risk_budget(args) -> int:
    print(render_risk_budget(load_risk_budget(), equity=args.equity), end="")
    return 0


def cmd_universe(args) -> int:
    print("Aoying-system default universe (transmission nodes, not recommendations)")
    for name, symbols in universe_summary().items():
        print(f"{name}: {', '.join(symbols)}")
    print(
        "Crypto event beta is discovered dynamically from exchange announcements, "
        "Hyperliquid universe diffs, funding/OI anomalies, news, and X."
    )
    return 0


def _market_rows(no_market=False, no_equities=False):
    """Return (crypto_rows, combined_rows) for attention/regime use."""
    if no_market:
        return None, None
    crypto_rows = None
    combined = []
    try:
        crypto_rows = fetch_hyperliquid_contexts()
        combined.extend(crypto_rows)
    except Exception as exc:
        print(f"crypto market heat unavailable ({exc})")
    if not no_equities:
        equity_rows, errors = fetch_equity_contexts()
        combined.extend(equity_rows)
        for error in errors:
            print(f"equity heat unavailable: {error}")
    return crypto_rows, combined or None


def cmd_attention(args) -> int:
    store = _store(args)
    try:
        events = store.recent_events(limit=2000)
    finally:
        store.close()
    previous = {}
    state_path = Path(args.state) if args.state else PROJECT_ROOT / "data" / "attention_market_state.json"
    if not args.no_market:
        previous = load_market_state(state_path)
    crypto_rows, market_rows = _market_rows(args.no_market, args.no_equities)
    if crypto_rows is not None:
        save_market_state(state_path, crypto_rows)
    ranked = build_attention(
        events,
        market_rows=market_rows,
        previous_market=previous,
        recent_hours=args.hours,
        baseline_hours=args.baseline_hours,
        limit=args.limit,
    )
    text = render_attention(ranked, recent_hours=args.hours)
    print(text, end="")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    return 0


def cmd_aoying_score(args) -> int:
    store = _store(args)
    try:
        events = store.recent_events(limit=2000)
    finally:
        store.close()
    crypto_rows, market_rows = _market_rows(args.no_market, args.no_equities)
    attention_rows = build_attention(
        events,
        market_rows=market_rows,
        recent_hours=args.hours,
        baseline_hours=args.baseline_hours,
        limit=200,
    )
    if args.regime:
        regime = {"label": args.regime, "fit": args.regime_fit}
    elif crypto_rows:
        try:
            equity_moves = {} if args.no_equities else fetch_equity_moves()
        except Exception as exc:
            print(f"equity regime unavailable ({exc}); crypto-only regime")
            equity_moves = {}
        regime = classify_regime(crypto_rows, equity_moves)
        print(
            f"regime {regime['label']} fit {regime['fit']:.2f} "
            f"size x{regime['size_multiplier']}"
        )
    else:
        regime = None
    scored = rank_aoying_events(events, attention_rows, regime=regime, limit=args.limit)
    text = render_aoying_scores(scored)
    print(text, end="")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    return 0


def _attention_rows(store, hours=24, baseline_hours=72, no_market=False, no_equities=False):
    events = store.recent_events(limit=2000)
    _, market_rows = _market_rows(no_market, no_equities)
    return events, build_attention(
        events,
        market_rows=market_rows,
        recent_hours=hours,
        baseline_hours=baseline_hours,
        limit=200,
    )


def cmd_transmission(args) -> int:
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    store = _store(args)
    try:
        _, attention_rows = _attention_rows(store, no_market=args.no_market, no_equities=args.no_equities)
    finally:
        store.close()
    rows = discover_second_order(
        symbols,
        direction=args.direction,
        attention_rows=attention_rows,
        max_depth=args.depth,
        limit=args.limit,
    )
    text = render_transmission(rows, title=f"Transmission discovery from {','.join(symbols)}")
    print(text, end="")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    return 0


def cmd_transmission_event(args) -> int:
    store = _store(args)
    try:
        found = store.get_event(args.event_id)
        event = found[0] if found else None
        if not event:
            print("event not found")
            return 1
        _, attention_rows = _attention_rows(store, no_market=args.no_market, no_equities=args.no_equities)
    finally:
        store.close()
    rows = event_transmission(event, attention_rows=attention_rows, limit=args.limit)
    text = render_transmission(rows, title=f"Transmission for event {event.id[:10]}: {event.title}")
    print(text, end="")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    return 0


def cmd_crowded(args) -> int:
    requested = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    crypto_rows, combined = _market_rows(args.no_market, args.no_equities)
    market = {row["symbol"]: row for row in combined or []}
    store = _store(args)
    try:
        snapshots_by_symbol: dict[str, dict[str, dict]] = {}
        for snapshot in store.list_positioning_snapshots(limit=300):
            symbol = snapshot.get("symbol")
            kind = snapshot.get("kind")
            if symbol and kind:
                snapshots_by_symbol.setdefault(symbol, {}).setdefault(kind, snapshot)
    finally:
        store.close()

    rows = []
    if requested:
        for symbol in requested:
            row = market.get(symbol)
            if row and row.get("asset_type") == "crypto":
                rows.append(analyze_crypto(row))
            else:
                rows.append(analyze_equity(symbol, row, snapshots_by_symbol.get(symbol, {})))
    else:
        rows.extend(analyze_crypto(row) for row in crypto_rows or [])
        for symbol in EQUITY_EVENT_NODES:
            rows.append(
                analyze_equity(symbol, market.get(symbol), snapshots_by_symbol.get(symbol, {}))
            )
    ranked = rank_crowded(rows, limit=args.limit)
    text = render_crowded(ranked)
    print(text, end="")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    return 0


def cmd_derivatives(args) -> int:
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    hl = {row["symbol"]: row for row in hyperliquid_basis_rows()}
    if not symbols:
        symbols = [
            row["symbol"]
            for row in sorted(hl.values(), key=lambda item: abs(item["basis_bps"]), reverse=True)[: args.limit]
        ]
    results = []
    errors = []
    for symbol in symbols:
        okx = None
        try:
            okx = fetch_okx_derivatives(symbol, liquidation_limit=args.liquidation_limit)
        except Exception as exc:
            errors.append(f"{symbol}: OKX unavailable ({exc})")
        results.append(analyze_derivatives(symbol, hl.get(symbol), okx))
    results.sort(key=lambda item: item["cascade_score"], reverse=True)
    text = render_derivatives(results)
    print(text, end="")
    for error in errors:
        print(error)
    store = _store(args)
    try:
        for result in results:
            store.save_positioning_snapshot(
                {
                    "id": f"derivatives:{result['symbol']}:{iso(utcnow())}",
                    "symbol": result["symbol"],
                    "kind": "derivatives",
                    "observed_at": iso(utcnow()),
                    **result,
                }
            )
            if args.emit_event:
                event = derivatives_event(result)
                if event:
                    inserted, _ = store.insert_event(event)
                    print(f"event {result['symbol']}: {'inserted' if inserted else 'duplicate'}")
    finally:
        store.close()
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    return 0


def cmd_regime(args) -> int:
    market_rows = fetch_hyperliquid_contexts()
    equity_moves = {}
    if not args.no_equities:
        try:
            equity_moves = fetch_equity_moves()
        except Exception as exc:
            print(f"equity regime unavailable ({exc}); crypto-only regime")
    regime = classify_regime(market_rows, equity_moves)
    text = render_regime(regime)
    print(text, end="")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}")
    return 0


def cmd_sources(args) -> int:
    for source in load_sources(args.source_file):
        state = "enabled" if source.enabled else "disabled"
        print(f"{state:8} {source.name:24} credibility={source.credibility:.2f} {source.url}")
        if source.note:
            print(f"         note: {source.note}")
    return 0


def cmd_ingest(args) -> int:
    store = _store(args)
    try:
        for result in ingest_sources(store, load_sources(args.source_file), args.limit):
            extra = (
                f" near_duplicates={result['near_duplicates']}"
                if result.get("near_duplicates")
                else ""
            )
            print(
                f"{result['source']}: {result['status']}; "
                f"new={result['new']} seen={result['seen']}{extra}"
            )
    finally:
        store.close()
    return 0


def cmd_add_event(args) -> int:
    store = _store(args)
    try:
        event = normalize_event(
            Event(
                source=args.source,
                source_type=args.source_type,
                title=args.title,
                body=args.body,
                url=args.url,
                published_at=args.published_at or iso(utcnow()),
                entities=[x.strip().upper() for x in args.entities.split(",") if x.strip()],
                tags=[x.strip() for x in args.tags.split(",") if x.strip()],
                credibility=args.credibility,
                surprise=args.surprise,
                priced_in=args.priced_in,
                positioning=args.positioning,
                liquidity=args.liquidity,
                direction=args.direction,
            )
        )
        inserted, score = store.upsert_event(event)
        print("inserted" if inserted else "duplicate; first observed copy kept")
        _print_event(event, score)
    finally:
        store.close()
    return 0


def cmd_import_payloads(args) -> int:
    store = _store(args)
    try:
        seen = inserted = near_duplicates = 0
        for line in Path(args.path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            payloads = payload if isinstance(payload, list) else [payload]
            for item in payloads:
                event, was_inserted, status = ingest_payload(store, item)
                seen += 1
                inserted += int(was_inserted)
                near_duplicates += int(status == "near_duplicate")
                print(status, event.id[:10], event.title)
        print(f"payloads seen={seen} inserted={inserted} near_duplicates={near_duplicates}")
    finally:
        store.close()
    return 0


def cmd_x_status(args) -> int:
    print(json.dumps(x_status(), indent=2, ensure_ascii=False))
    print("See X_SOURCE.md for the three routes: home timeline OAuth, watchlist API, webhook.")
    return 0


def cmd_x_accounts(args) -> int:
    accounts = load_accounts()
    if args.add:
        accounts = save_accounts(accounts + [item.strip() for item in args.add.split(",") if item.strip()]) and load_accounts()
    if args.remove:
        remove = {item.strip().lstrip("@").lower() for item in args.remove.split(",") if item.strip()}
        save_accounts([item for item in accounts if item.lower() not in remove])
        accounts = load_accounts()
    print("X watch accounts:")
    for account in accounts:
        print(f"- @{account}")
    if not accounts:
        print("(none; add with x-accounts --add handle1,handle2 or X_WATCH_ACCOUNTS in .env)")
    return 0


def cmd_x_auth_login(args) -> int:
    try:
        result = run_oauth_login(redirect_uri=args.redirect_uri, timeout_seconds=args.timeout)
    except XApiError as exc:
        print(str(exc))
        return 2
    print(
        "X OAuth saved locally: "
        f"scope={result.get('scope')} expires_in={result.get('expires_in')} "
        f"refresh_token={'yes' if result.get('has_refresh_token') else 'no'}"
    )
    print("Tokens are in data/x_oauth.json (chmod 600), not printed.")
    return 0


def cmd_x_refresh(args) -> int:
    try:
        tokens = refresh_oauth_tokens()
    except XApiError as exc:
        print(str(exc))
        return 2
    print(
        "X OAuth refreshed: "
        f"scope={tokens.get('scope')} expires_in={tokens.get('expires_in')} "
        f"refresh_token={'rotated and saved' if tokens.get('refresh_token') else 'not returned'}"
    )
    return 0


def cmd_x_fetch(args) -> int:
    mode = args.mode
    token = current_user_token() if mode == "home" else (
        os.environ.get("X_BEARER_TOKEN", "") or current_user_token()
    )
    if not token:
        needed = "X OAuth login (x-auth-login) or X_USER_ACCESS_TOKEN" if mode == "home" else "X_BEARER_TOKEN or X OAuth login"
        print(f"X fetch blocked: set {needed} in local .env. See X_SOURCE.md.")
        return 2
    client = XClient(token)
    state = load_state()
    store = _store(args)
    try:
        if mode == "home":
            user_id = os.environ.get("X_USER_ID", "")
            if not user_id:
                me = client.me()
                user_id = str(me.get("id") or "")
                if user_id:
                    state["user_id"] = user_id
            if not user_id:
                print("X fetch blocked: could not resolve authenticated user id")
                return 2
            payload = client.home_timeline(
                user_id,
                max_results=args.max_results,
                since_id="" if args.no_state else state.get("home_since_id", ""),
            )
            result = ingest_x_payload(store, payload, source="X home timeline")
            latest = newest_id(payload)
            if latest and not args.no_state:
                state["home_since_id"] = latest
            print(f"home timeline seen={result['seen']} inserted={result['inserted']} duplicates={result['duplicates']}")
        else:
            accounts = [item.strip().lstrip("@") for item in args.accounts.split(",") if item.strip()] or load_accounts()
            if not accounts:
                print("X fetch blocked: no watch accounts. Use x-accounts --add handle1,handle2")
                return 2
            total_seen = total_inserted = 0
            user_ids = state.setdefault("user_ids", {})
            since_ids = state.setdefault("account_since_ids", {})
            for account in accounts[: args.max_accounts]:
                user_id = user_ids.get(account.lower(), "")
                if not user_id:
                    user = client.user_by_username(account)
                    user_id = str(user.get("id") or "")
                    if user_id:
                        user_ids[account.lower()] = user_id
                if not user_id:
                    print(f"@{account}: user not found")
                    continue
                payload = client.user_tweets(
                    user_id,
                    max_results=args.max_results,
                    since_id="" if args.no_state else since_ids.get(account.lower(), ""),
                )
                result = ingest_x_payload(store, payload, source=f"X watchlist @{account}")
                total_seen += result["seen"]
                total_inserted += result["inserted"]
                latest = newest_id(payload)
                if latest and not args.no_state:
                    since_ids[account.lower()] = latest
                print(f"@{account}: seen={result['seen']} inserted={result['inserted']}")
            print(f"watchlist total seen={total_seen} inserted={total_inserted}")
    except XApiError as exc:
        print(str(exc))
        return 1
    finally:
        store.close()
        if not args.no_state:
            save_state(state)
    return 0


def cmd_webhook(args) -> int:
    store = _store(args)
    try:
        run_webhook_server(store, host=args.host, port=args.port, token=args.token or None)
    finally:
        store.close()
    return 0


def cmd_import_jsonl(args) -> int:
    store = _store(args)
    try:
        seen, inserted = import_jsonl(store, args.path)
        print(f"seen={seen} inserted={inserted} duplicates={seen - inserted}")
    finally:
        store.close()
    return 0


def cmd_market_snapshot(args) -> int:
    store = _store(args)
    try:
        coins = [x.strip().upper() for x in args.coins.split(",") if x.strip()]
        try:
            events = hyperliquid_market_events(coins, args.min_funding)
        except Exception as exc:
            print(f"market snapshot error: {exc}")
            return 1
        if not events:
            print("No crowded-funding events above threshold.")
        for event in events:
            inserted, score = store.upsert_event(event)
            print("inserted" if inserted else "duplicate this hour")
            _print_event(event, score)
    finally:
        store.close()
    return 0


def _parse_csv(value: str) -> list[str]:
    return [item.strip().upper() for item in value.split(",") if item.strip()]


def cmd_sec_filings(args) -> int:
    tickers = _parse_csv(args.tickers) if args.tickers else None
    forms = set(_parse_csv(args.forms))
    try:
        events, results = fetch_sec_events(
            tickers=tickers,
            forms=forms,
            days=args.days,
            limit_per_ticker=args.limit_per_ticker,
            refresh_tickers=args.refresh_tickers,
        )
    except SecConfigurationError as exc:
        print(str(exc))
        return 2
    store = _store(args)
    try:
        for result in results:
            cik = f" CIK={result['cik']}" if result.get("cik") else ""
            print(f"{result['ticker']}: {result['status']}; filings={result['events']}{cik}")
        inserted = 0
        for event in events:
            was_inserted, score = store.upsert_event(event)
            inserted += int(was_inserted)
            print("inserted" if was_inserted else "duplicate; first observed copy kept")
            _print_event(event, score)
        print(f"SEC filings seen={len(events)} inserted={inserted}")
    finally:
        store.close()
    return 0


def cmd_earnings_calendar(args) -> int:
    start = date.fromisoformat(args.start) if args.start else date.today()
    tickers = _parse_csv(args.tickers) if args.tickers else None
    print(
        "Nasdaq earnings calendar is slow; each trading day can take several seconds.",
        flush=True,
    )
    events, results = fetch_earnings_calendar(
        start=start,
        days=args.days,
        tickers=tickers,
        include_all=args.all,
        progress=lambda message: print(message, flush=True),
    )
    store = _store(args)
    try:
        inserted = 0
        for event in events:
            inserted += int(store.upsert_calendar_event(event))
            print(
                f"{event.event_date} {event.timing:13} {event.symbol:8} "
                f"{event.company_name} | {event.fiscal_quarter_ending} | "
                f"EPS forecast {event.eps_forecast or 'n/a'} ({event.estimates_count or '0'} est.)"
            )
        print(f"Earnings calendar kept={len(events)} inserted={inserted} refreshed={len(events)-inserted}")
        if not args.all and not tickers:
            print(f"Watchlist: {', '.join(DEFAULT_WATCHLIST)}")
    finally:
        store.close()
    return 0


def cmd_macro_calendar(args) -> int:
    start = date.fromisoformat(args.start) if args.start else date.today()
    print("Nasdaq economic calendar is slow; each trading day can take several seconds.", flush=True)
    events, _results = fetch_macro_calendar(
        start=start,
        days=args.days,
        min_importance=1 if args.all else args.min_importance,
        progress=lambda message: print(message, flush=True),
    )
    store = _store(args)
    try:
        inserted = 0
        for event in events:
            inserted += int(store.upsert_calendar_event(event))
            consensus = event.metadata.get("consensus") or "n/a"
            previous = event.metadata.get("previous") or "n/a"
            print(
                f"{event.event_date} {event.timing:>5} ET {event.symbol:12} "
                f"importance={event.metadata.get('importance')} {event.title} "
                f"| consensus {consensus} previous {previous}"
            )
        print(f"Macro calendar kept={len(events)} inserted={inserted} refreshed={len(events)-inserted}")
    finally:
        store.close()
    return 0


def cmd_fomc_calendar(args) -> int:
    events = fetch_fomc_calendar()
    store = _store(args)
    try:
        inserted = 0
        for event in events:
            inserted += int(store.upsert_calendar_event(event))
            print(f"{event.event_date} {event.timing} ET {event.title}")
        print(f"FOMC calendar kept={len(events)} inserted={inserted} refreshed={len(events)-inserted}")
    finally:
        store.close()
    return 0


def cmd_exchange_announcements(args) -> int:
    exchanges = {item.strip().lower() for item in args.exchanges.split(",") if item.strip()}
    events, results = fetch_exchange_announcements(
        limit=args.limit, days=args.days, exchanges=exchanges
    )
    store = _store(args)
    try:
        for result in results:
            print(
                f"{result['exchange']}: {result['status']}; seen={result['seen']} kept={result['kept']}"
            )
        inserted = 0
        for event in events:
            was_inserted, score = store.upsert_event(event)
            inserted += int(was_inserted)
            print("inserted" if was_inserted else "duplicate; first observed copy kept")
            _print_event(event, score)
        print(f"Exchange announcements kept={len(events)} inserted={inserted}")
    finally:
        store.close()
    return 0


def cmd_hyperliquid_universe(args) -> int:
    events, summary = hyperliquid_universe_events()
    store = _store(args)
    try:
        inserted = 0
        for event in events:
            was_inserted, score = store.upsert_event(event)
            inserted += int(was_inserted)
            _print_event(event, score)
        print(
            f"Hyperliquid universe assets={summary['assets']} "
            f"baseline_created={summary['baseline_created']} changes={summary['changes']} inserted={inserted}"
        )
        if summary["baseline_created"]:
            print("Baseline saved; future runs will emit listing/delisting diffs.")
    finally:
        store.close()
    return 0


def cmd_calendar(args) -> int:
    store = _store(args)
    try:
        start = args.start or date.today().isoformat()
        end = (date.fromisoformat(start) + timedelta(days=args.days)).isoformat()
        events = store.list_calendar_events(start, end, args.limit)
        if not events:
            print("No calendar events stored in that range. Run earnings-calendar first.")
        for event in events:
            if event.metadata.get("kind") == "macro":
                detail = (
                    f"consensus {event.metadata.get('consensus') or 'n/a'} "
                    f"previous {event.metadata.get('previous') or 'n/a'}"
                )
            else:
                detail = f"EPS forecast {event.eps_forecast or 'n/a'}"
            print(
                f"{event.event_date} {event.timing:13} {event.symbol:12} "
                f"{event.title} | {detail} | {event.source}"
            )
    finally:
        store.close()
    return 0


def _run_positioning(store, symbols, max_expiries=6, emit_event=False, finra_date=None):
    snapshots = []
    for symbol in symbols:
        symbol = symbol.upper()
        fetchers = [
            ("options", lambda: fetch_options_snapshot(symbol, max_expiries=max_expiries)),
            ("short_interest", lambda: fetch_short_interest(symbol)),
            ("finra_short_volume", lambda: fetch_finra_short_volume(symbol, finra_date)),
        ]
        for kind, fetcher in fetchers:
            try:
                previous = store.latest_positioning_snapshot(symbol, kind)
                snapshot = fetcher()
                changes = (
                    diff_options_snapshots(snapshot, previous) if kind == "options" else []
                )
                snapshot["changes_vs_previous"] = changes
                store.save_positioning_snapshot(snapshot)
                snapshots.append(snapshot)
                print(render_positioning(snapshot, changes))
                print()
                if emit_event:
                    event = positioning_event(snapshot, changes)
                    if event:
                        inserted, score = store.upsert_event(event)
                        print("positioning event inserted" if inserted else "positioning event duplicate")
                        _print_event(event, score)
            except Exception as exc:
                print(f"{symbol} {kind} error: {exc}")
    return snapshots


def cmd_positioning(args) -> int:
    symbols = [item.strip().upper() for item in args.symbols.split(",") if item.strip()]
    finra_date = date.fromisoformat(args.finra_date) if args.finra_date else None
    store = _store(args)
    try:
        _run_positioning(
            store,
            symbols,
            max_expiries=args.max_expiries,
            emit_event=args.emit_event,
            finra_date=finra_date,
        )
    finally:
        store.close()
    return 0


def cmd_prices(args) -> int:
    symbol = args.symbol.upper()
    end = parse_dt(args.end) if args.end else utcnow()
    start = parse_dt(args.start) if args.start else end - timedelta(days=args.days)
    if symbol in CRYPTO_SYMBOLS and args.provider in {"auto", "hyperliquid"}:
        bars = fetch_hyperliquid_bars(symbol, start, end, interval="1m")
        source = "Hyperliquid 1m candles"
    else:
        provider = "auto" if args.provider in {"auto", "equity"} else args.provider
        bars, source = fetch_equity_bars(symbol, start, end, provider=provider, feed=args.feed)
    path = cache_bars_csv(symbol, bars, args.out or None)
    if bars:
        print(
            f"{symbol}: {len(bars)} bars from {source}; "
            f"{bars[0].timestamp} -> {bars[-1].timestamp}; last close {bars[-1].close:g}"
        )
    else:
        print(f"{symbol}: no bars returned from {source}")
    print(f"Cached merged CSV: {path}")
    return 0


def cmd_reaction(args) -> int:
    store = _store(args)
    try:
        found = store.get_event(args.event_id)
        if not found:
            print(f"Event not found: {args.event_id}")
            return 1
        event, _score = found
        symbol = (args.symbol or (event.entities[0] if event.entities else "")).upper()
        if not symbol:
            print("Pass --symbol; event has no entity to infer it from.")
            return 2
        if args.csv:
            bars = load_bars_csv(args.csv)
            source = f"CSV {args.csv}"
        else:
            event_dt = parse_dt(event.published_at)
            start = event_dt - timedelta(hours=args.lookback_hours)
            end = min(utcnow(), event_dt + timedelta(hours=args.forward_hours))
            if end <= start:
                end = start + timedelta(hours=1)
            provider = args.provider
            if provider == "auto":
                provider = "hyperliquid" if symbol in CRYPTO_SYMBOLS else "equity"
            if provider == "hyperliquid":
                bars = fetch_hyperliquid_bars(symbol, start, end, interval=args.interval)
                source = f"Hyperliquid {args.interval} candles"
            else:
                equity_provider = "auto" if provider == "equity" else provider
                bars, source = fetch_equity_bars(
                    symbol, start, end, provider=equity_provider, feed=args.feed
                )
                cache_bars_csv(symbol, bars)
        reaction = compute_reaction(event, symbol, bars, source)
        store.save_reaction(reaction)
        print(render_reaction(reaction))
        print(
            "Stored as a separate reaction record; the original event and its "
            "first-observed priced-in estimate were not rewritten."
        )
    finally:
        store.close()
    return 0


def cmd_reactions(args) -> int:
    store = _store(args)
    try:
        reactions = store.list_reactions(args.event_id, args.limit)
        if not reactions:
            print("No reactions stored yet.")
        for reaction in reactions:
            print(render_reaction(reaction))
            print()
    finally:
        store.close()
    return 0


def cmd_list(args) -> int:
    store = _store(args)
    try:
        events = store.list_events(args.min_score, args.limit)
        if not events:
            print("No events at or above the score threshold.")
        for event, score in events:
            _print_event(event, score)
    finally:
        store.close()
    return 0


def cmd_show(args) -> int:
    store = _store(args)
    try:
        found = store.get_event(args.event_id)
        if not found:
            print("Event not found")
            return 1
        event, score = found
        print(json.dumps({"event": event.to_dict(), "score": score.to_dict()}, indent=2, ensure_ascii=False))
        print("\nTransmission paths:")
        for path in transmission_paths(event.entities):
            print(
                f"- {path['source']} -> {path['symbol']} strength={path['strength']:.2f} "
                f"sign={path['sign']:+d} channel={path['channel']}"
            )
    finally:
        store.close()
    return 0


def cmd_draft_ticket(args) -> int:
    store = _store(args)
    try:
        found = store.get_event(args.event_id)
        if not found:
            print("Event not found")
            return 1
        event, score = found
        events = store.recent_events(limit=2000)
        snapshots_by_symbol: dict[str, dict[str, dict]] = {}
        for snapshot in store.list_positioning_snapshots(limit=300):
            if snapshot.get("symbol") and snapshot.get("kind"):
                snapshots_by_symbol.setdefault(snapshot["symbol"], {}).setdefault(
                    snapshot["kind"], snapshot
                )
    finally:
        store.close()

    crypto_rows, combined = _market_rows(args.no_market, args.no_equities)
    market = {row["symbol"]: row for row in combined or []}
    attention_rows = build_attention(
        events, market_rows=combined, recent_hours=24, baseline_hours=72, limit=200
    )
    regime = None
    if crypto_rows:
        try:
            equity_moves = {} if args.no_equities else fetch_equity_moves()
        except Exception:
            equity_moves = {}
        regime = classify_regime(crypto_rows, equity_moves)
    attention_by_symbol = {row["symbol"]: row for row in attention_rows}
    scored = aoying_score(
        event,
        attention_row=attention_by_symbol.get(event.entities[0]) if event.entities else None,
        regime=regime,
    )
    if scored["bucket"] == "ignore" and not args.force:
        print(
            f"draft blocked: aoying bucket ignore ({scored['total']:.1f}); "
            "use --force only for research scaffolding"
        )
        print(f"blockers: {scored.get('blockers') or 'none'}")
        return 2

    transmission = event_transmission(event, attention_rows=attention_rows, limit=10)
    symbol = (args.symbol or (transmission[0]["symbol"] if transmission else "")).upper()
    if not symbol:
        print("draft blocked: no transmission symbol; pass --symbol")
        return 2
    chosen = next((row for row in transmission if row["symbol"] == symbol), None)
    direction = chosen["implied_direction"] if chosen else event.direction
    side = args.side or ("long" if direction > 0 else "short" if direction < 0 else "")
    if side not in {"long", "short"}:
        print("draft blocked: direction unresolved; pass --side long|short after human judgment")
        return 2

    end = utcnow()
    if symbol in CRYPTO_SYMBOLS or (market.get(symbol) or {}).get("asset_type") == "crypto":
        bars = fetch_hyperliquid_bars(symbol, end - timedelta(days=2), end, interval="1m")
        crowded = analyze_crypto(market[symbol]) if symbol in market else None
    else:
        bars, _provider = fetch_equity_bars(symbol, end - timedelta(days=10), end)
        crowded = analyze_equity(symbol, market.get(symbol), snapshots_by_symbol.get(symbol, {}))

    ticket, meta = draft_ticket(
        event,
        score,
        symbol=symbol,
        side=side,
        bars=bars,
        aoying=scored,
        transmission=[chosen] if chosen else transmission[:1],
        crowded=crowded,
        regime=regime,
        equity=args.equity,
        risk_pct=args.risk_pct,
        time_stop_hours=args.time_stop_hours,
    )
    print(render_draft(ticket, meta), end="")
    if args.preview:
        print("preview only; ticket not saved")
        return 0
    store = _store(args)
    try:
        store.save_ticket(ticket)
        store.add_journal(
            ticket.id, "auto_draft", "auto-draft created; mechanical levels; no order placed"
        )
    finally:
        store.close()
    print(f"saved draft ticket {ticket.id[:10]} status {ticket.status}")
    return 0


def cmd_ticket(args) -> int:
    store = _store(args)
    try:
        found = store.get_event(args.event_id)
        if not found:
            print("Event not found")
            return 1
        event, score = found
        ticket = create_ticket(
            event,
            score,
            symbol=args.symbol,
            side=args.side,
            trigger=args.trigger,
            invalidation=args.invalidation,
            target=args.target,
            equity=args.equity,
            risk_pct=args.risk_pct,
            max_notional_pct=args.max_notional_pct,
            time_stop_hours=args.time_stop_hours,
        )
        store.save_ticket(ticket)
        store.add_journal(ticket.id, "created", "draft ticket created; no order placed")
        print(render_ticket(ticket))
    finally:
        store.close()
    return 0


def cmd_tickets(args) -> int:
    store = _store(args)
    try:
        tickets = store.list_tickets(args.status, args.limit)
        if not tickets:
            print("No tickets.")
        for ticket in tickets:
            print(
                f"{ticket.id[:10]} {ticket.status:15} {ticket.symbol:8} {ticket.side:5} "
                f"trigger={ticket.trigger} invalidation={ticket.invalidation} target={ticket.target}"
            )
    finally:
        store.close()
    return 0


def cmd_preflight(args) -> int:
    store = _store(args)
    try:
        ticket = store.get_ticket(args.ticket_id)
        if not ticket:
            print("Ticket not found")
            return 1
        found = store.get_event(ticket.event_id)
        event = found[0] if found else None
        events = store.recent_events(limit=2000)
        open_tickets = store.list_tickets(limit=200)
        snapshots: dict[str, dict] = {}
        for snapshot in store.list_positioning_snapshots(limit=300):
            if snapshot.get("symbol") == ticket.symbol and snapshot.get("kind"):
                snapshots.setdefault(snapshot["kind"], snapshot)
        from datetime import datetime
        from zoneinfo import ZoneInfo

        today = datetime.now(ZoneInfo("America/New_York")).date()
        calendar = store.list_calendar_events(
            today.isoformat(), (today + timedelta(days=1)).isoformat(), 50
        )
        calendar_soon = [
            f"{item.event_date} {item.timing} {item.symbol} {item.title}"
            for item in calendar
            if item.symbol in {ticket.symbol, "FED", "CPI", "PPI", "PCE", "NFP", "FED_SPEAKER"}
        ]
    finally:
        store.close()

    crypto_rows, combined = _market_rows(args.no_market, args.no_equities)
    market = {row["symbol"]: row for row in combined or []}
    row = market.get(ticket.symbol)
    current_price = args.price or (row or {}).get("mark_px")
    regime = None
    if crypto_rows:
        try:
            equity_moves = {} if args.no_equities else fetch_equity_moves()
        except Exception:
            equity_moves = {}
        regime = classify_regime(crypto_rows, equity_moves)
    attention_rows = build_attention(
        events, market_rows=combined, recent_hours=24, baseline_hours=72, limit=200
    )
    attention_by_symbol = {item["symbol"]: item for item in attention_rows}
    aoying = (
        aoying_score(
            event,
            attention_row=attention_by_symbol.get(ticket.symbol),
            regime=regime,
        )
        if event
        else None
    )
    crowded = None
    if row and row.get("asset_type") == "crypto":
        crowded = analyze_crypto(row)
    elif row or snapshots:
        crowded = analyze_equity(ticket.symbol, row, snapshots)
    derivatives = snapshots.get("derivatives")
    if args.refresh_derivatives and row and row.get("asset_type") == "crypto":
        try:
            hl_rows = {item["symbol"]: item for item in hyperliquid_basis_rows()}
            okx = fetch_okx_derivatives(ticket.symbol)
            derivatives = analyze_derivatives(ticket.symbol, hl_rows.get(ticket.symbol), okx)
        except Exception as exc:
            print(f"derivatives refresh unavailable ({exc}); using stored snapshot if any")
    result = preflight_ticket(
        ticket,
        current_price=current_price,
        regime=regime,
        crowded=crowded,
        derivatives=derivatives,
        aoying=aoying,
        open_tickets=open_tickets,
        calendar_soon=calendar_soon,
        equity=args.equity,
        daily_loss_pct=args.daily_loss_pct,
        weekly_loss_pct=args.weekly_loss_pct,
        consecutive_losses=args.consecutive_losses,
        max_daily_loss_pct=args.max_daily_loss_pct,
        max_cluster_risk_pct=args.max_cluster_risk_pct,
    )
    print(render_preflight(result), end="")
    return 2 if result["verdict"] == "BLOCK" else 0


def cmd_approve(args) -> int:
    store = _store(args)
    try:
        ticket = store.get_ticket(args.ticket_id)
        if not ticket:
            print("Ticket not found")
            return 1
        errors = validate_ticket(ticket)
        if errors:
            print("Approval blocked:")
            for error in errors:
                print(f"- {error}")
            return 2
        store.set_ticket_status(ticket, "approved", args.note)
        print(f"Approved for manual execution review: {ticket.id}")
        print("No order was placed by this system.")
    finally:
        store.close()
    return 0


def cmd_reject(args) -> int:
    store = _store(args)
    try:
        ticket = store.get_ticket(args.ticket_id)
        if not ticket:
            print("Ticket not found")
            return 1
        store.set_ticket_status(ticket, "rejected", args.note)
        print(f"Rejected: {ticket.id}")
    finally:
        store.close()
    return 0


def cmd_outcome(args) -> int:
    store = _store(args)
    try:
        ticket = store.get_ticket(args.ticket_id)
        if not ticket:
            print(f"Ticket not found: {args.ticket_id}")
            return 1
        outcome = build_outcome(
            ticket,
            status=args.status,
            triggered_at=args.triggered_at,
            entry_time=args.entry_time,
            entry_price=args.entry_price,
            quantity=args.quantity,
            exit_time=args.exit_time,
            exit_price=args.exit_price,
            fees=args.fees,
            mfe_r=args.mfe_r,
            mae_r=args.mae_r,
            exit_reason=args.exit_reason,
            reason=args.reason,
            mistake_tags=[tag.strip() for tag in args.mistakes.split(",") if tag.strip()],
            lesson=args.lesson,
            notes=args.notes,
        )
        store.save_outcome(outcome)
        if outcome.status in TERMINAL_STATUSES:
            store.set_ticket_status(ticket, outcome.status, args.reason or args.exit_reason)
        print(render_outcome(outcome))
    finally:
        store.close()
    return 0


def cmd_outcomes(args) -> int:
    store = _store(args)
    try:
        outcomes = store.list_outcomes(args.ticket_id, args.limit)
        if not outcomes:
            print("No ticket outcomes recorded yet.")
        for outcome in outcomes:
            print(render_outcome(outcome))
    finally:
        store.close()
    return 0


def cmd_review(args) -> int:
    store = _store(args)
    try:
        review = render_review(store.list_outcomes(limit=args.limit))
    finally:
        store.close()
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(review, encoding="utf-8")
        print(f"Wrote {out}")
    else:
        print(review)
    return 0


def cmd_samples(args) -> int:
    store = _store(args)
    try:
        tickets = store.list_tickets(limit=args.limit)
        outcomes = store.list_outcomes(limit=2000)
        events = {}
        for ticket in tickets:
            found = store.get_event(ticket.event_id)
            if found:
                events[ticket.event_id] = found[0]
        samples = build_samples(tickets, outcomes, events)
    finally:
        store.close()
    if args.pending_only:
        samples = [s for s in samples if s["pending_reason"]]
    if args.export_jsonl:
        out = Path(args.export_jsonl); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(export_jsonl(samples), encoding="utf-8"); print(f"Wrote {out} ({len(samples)} samples)")
    if args.export_csv:
        out = Path(args.export_csv); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(export_csv(samples), encoding="utf-8"); print(f"Wrote {out} ({len(samples)} samples)")
    report = render_samples(samples)
    if args.out:
        out = Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8"); print(f"Wrote {out}")
    else:
        print(report)
    return 0


def cmd_journal(args) -> int:
    store = _store(args)
    try:
        for row in store.list_journal(args.limit):
            print(
                f"{row['created_at']} ticket={row['ticket_id']} action={row['action']} note={row['note']}"
            )
    finally:
        store.close()
    return 0


def cmd_report(args) -> int:
    store = _store(args)
    try:
        today = date.today()
        report = render_report(
            store.list_events(args.min_score, args.limit),
            store.list_tickets(limit=args.limit),
            calendar_events=store.list_calendar_events(
                today.isoformat(), (today + timedelta(days=60)).isoformat(), 200
            ),
            reactions=store.list_reactions(limit=args.limit),
            outcomes=store.list_outcomes(limit=200),
        )
    finally:
        store.close()
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")
        print(f"Wrote {out}")
    else:
        print(report)
    return 0


def cmd_seed_demo(args) -> int:
    store = _store(args)
    try:
        now = utcnow()
        demo_events = [
            Event(
                source="DEMO synthetic",
                source_type="demo",
                title="DEMO: NVIDIA raises guidance after unexpected AI accelerator demand",
                body="Synthetic example only. Check memory and networking read-throughs before acting.",
                url="demo://nvda-guidance",
                published_at=iso(now - timedelta(minutes=12)),
                entities=["NVDA"],
                tags=["earnings"],
                credibility=0.9,
                surprise=0.82,
                priced_in=0.35,
                positioning=-0.35,
                direction=1,
            ),
            Event(
                source="DEMO synthetic",
                source_type="demo",
                title="DEMO: Elon Musk post revives Dogecoin speculation while Tesla falls",
                body="Synthetic example only. Separate Musk sentiment from Tesla fundamentals.",
                url="demo://musk-doge",
                published_at=iso(now - timedelta(minutes=35)),
                entities=["TSLA", "DOGE"],
                credibility=0.55,
                surprise=0.7,
                priced_in=0.55,
                positioning=0.45,
                direction=1,
            ),
        ]
        created = []
        for event in demo_events:
            inserted, score = store.upsert_event(normalize_event(event))
            print("inserted" if inserted else "duplicate")
            _print_event(event, score)
            created.append((event, score))
        event, score = created[0]
        ticket = create_ticket(
            event,
            score,
            symbol="MU",
            side="long",
            trigger=100.0,
            invalidation=97.5,
            target=106.0,
            equity=100000.0,
            risk_pct=0.25,
        )
        store.save_ticket(ticket)
        print("\nDemo ticket (synthetic levels, not a recommendation):")
        print(render_ticket(ticket))
    finally:
        store.close()
    return 0


def _aoying_daily_text(store, no_market=False, no_equities=False, limit=10, report_date=None):
    crypto_rows, combined = _market_rows(no_market, no_equities)
    equity_moves = {}
    if crypto_rows and not no_equities:
        try:
            equity_moves = fetch_equity_moves()
        except Exception as exc:
            print(f"equity regime unavailable ({exc})")
    data = build_aoying_daily(
        store,
        crypto_rows=crypto_rows,
        market_rows=combined,
        equity_moves=equity_moves,
        report_date=report_date,
        limit=limit,
    )
    return render_aoying_daily(data)


def cmd_aoying_daily(args) -> int:
    store = _store(args)
    try:
        report = _aoying_daily_text(
            store,
            no_market=args.no_market,
            no_equities=args.no_equities,
            limit=args.limit,
        )
    finally:
        store.close()
    print(report, end="")
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")
        print(f"Wrote {path}")
    return 0


def cmd_daily_report(args) -> int:
    report_date = date.fromisoformat(args.date) if args.date else None
    store = _store(args)
    try:
        report = render_daily_report(
            store,
            report_date=report_date,
            tz_name=args.tz,
            min_score=args.min_score,
            calendar_days=args.calendar_days,
            limit=args.limit,
        )
        if args.aoying:
            report += "\n" + _aoying_daily_text(
                store,
                no_market=args.no_market,
                no_equities=args.no_equities,
                limit=10,
                report_date=report_date,
            )
    finally:
        store.close()
    out = args.out
    if not out:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        day = report_date or datetime.now(ZoneInfo(args.tz)).date()
        out = str(PROJECT_ROOT / "data" / "reports" / f"{day.isoformat()}.md")
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report, encoding="utf-8")
    print(report)
    print(f"Wrote {path}")
    return 0


def cmd_alerts(args) -> int:
    store = _store(args)
    try:
        alerts = store.list_alerts_between(
            iso(utcnow() - timedelta(days=args.days)), iso(utcnow() + timedelta(minutes=1)), args.limit
        )
        if not alerts:
            print("No alerts in window.")
        for alert in alerts:
            print(render_alert(alert))
    finally:
        store.close()
    return 0


def cmd_watch(args) -> int:
    print("Watching feeds and Hyperliquid funding. Ctrl+C to stop. No orders will be placed.")
    print(
        f"Alert dedupe is persistent: min_score={args.alert_min_score} "
        f"cooldown={args.cooldown_hours}h max_age={args.max_age_hours}h"
    )
    try:
        while True:
            store = _store(args)
            try:
                ingest_sources(store, load_sources(args.source_file), args.limit)
                try:
                    for event in hyperliquid_market_events(min_abs_funding_annualized=args.min_funding):
                        store.upsert_event(event)
                except Exception as exc:
                    print(f"market snapshot error: {exc}")
                if args.sec:
                    try:
                        sec_events, _ = fetch_sec_events(days=args.sec_days, limit_per_ticker=5)
                        for event in sec_events:
                            store.upsert_event(event)
                    except Exception as exc:
                        print(f"SEC filings error: {exc}")
                if args.earnings_days > 0:
                    try:
                        calendar_events, _ = fetch_earnings_calendar(days=args.earnings_days)
                        for item in calendar_events:
                            store.upsert_calendar_event(item)
                    except Exception as exc:
                        print(f"earnings calendar error: {exc}")
                if args.macro_days > 0:
                    try:
                        macro_events, _ = fetch_macro_calendar(days=args.macro_days)
                        for item in macro_events:
                            store.upsert_calendar_event(item)
                        for item in fetch_fomc_calendar():
                            store.upsert_calendar_event(item)
                    except Exception as exc:
                        print(f"macro calendar error: {exc}")
                if args.exchange:
                    try:
                        announcements, _ = fetch_exchange_announcements(days=3)
                        for event in announcements:
                            store.upsert_event(event)
                        universe_events, _summary = hyperliquid_universe_events()
                        for event in universe_events:
                            store.upsert_event(event)
                    except Exception as exc:
                        print(f"exchange announcements error: {exc}")
                if args.positioning:
                    symbols = [
                        item.strip().upper()
                        for item in args.positioning.split(",")
                        if item.strip()
                    ]
                    _run_positioning(store, symbols, emit_event=True)
                sent = 0
                suppressed = 0
                for event, score in store.list_events(args.min_score, 100):
                    should, reason, cluster_key = alert_decision(
                        event,
                        score,
                        store,
                        min_score=args.alert_min_score,
                        cooldown_hours=args.cooldown_hours,
                        max_age_hours=args.max_age_hours,
                    )
                    if not should:
                        suppressed += 1
                        if args.verbose:
                            print(f"suppressed {event.id[:10]}: {reason}")
                        continue
                    alert = build_alert(event, score, cluster_key)
                    channels = dispatch_alert(
                        alert,
                        store,
                        alert_log=args.alert_log or None,
                        webhook_url=args.alert_webhook_url or None,
                    )
                    sent += 1
                    print(render_alert(alert))
                    print(f"  channels: {', '.join(channels)} · {reason}")
                print(f"Watch cycle complete: alerts_sent={sent} suppressed={suppressed}")
                if args.daily_report:
                    report = render_daily_report(store, min_score=args.min_score)
                    from datetime import datetime
                    from zoneinfo import ZoneInfo

                    day = datetime.now(ZoneInfo("America/New_York")).date()
                    path = PROJECT_ROOT / "data" / "reports" / f"{day.isoformat()}.md"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(report, encoding="utf-8")
                    print(f"Daily report updated: {path}")
                if args.aoying_daily:
                    report = _aoying_daily_text(store, limit=10)
                    from datetime import datetime
                    from zoneinfo import ZoneInfo

                    day = datetime.now(ZoneInfo("America/New_York")).date()
                    path = PROJECT_ROOT / "data" / "reports" / f"{day.isoformat()}-aoying.md"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(report, encoding="utf-8")
                    print(f"Aoying daily updated: {path}")
            finally:
                store.close()
            if args.once:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Stopped.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="event-radar",
        description="Point-in-time event radar + human-approved trade tickets (no order placement).",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("experiment-register", help="register a hypothesis before running it")
    p.add_argument("--family", required=True, help="trial family for multiple-testing count")
    p.add_argument("--name", required=True)
    p.add_argument("--hypothesis", required=True)
    p.add_argument("--strategy", required=True)
    p.add_argument("--params", default="", help="JSON object")
    p.add_argument("--universe", default="")
    p.add_argument("--timeframe", default="")
    p.add_argument("--data-source", default="")
    p.add_argument("--point-in-time", action="store_true")
    p.add_argument("--costs-included", action="store_true")
    p.add_argument("--train-window", default="")
    p.add_argument("--test-window", default="")
    p.add_argument("--kill-criteria", required=True)
    p.set_defaults(func=cmd_experiment_register)

    p = sub.add_parser("experiment-run", help="record a validation run from an R series")
    p.add_argument("experiment_id")
    p.add_argument("--r-series", default="", help="comma-separated realized R values")
    p.add_argument("--oos-r-series", default="")
    p.add_argument("--from-outcomes", action="store_true", help="use latest ticket outcome R values")
    p.add_argument("--perturbation", default="", help='JSON map, e.g. {"fast=10":0.12}')
    p.add_argument("--notes", default="")
    p.set_defaults(func=cmd_experiment_run)

    p = sub.add_parser("experiments", help="list registered experiments and gates")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_experiments)

    p = sub.add_parser("experiment-promote", help="promote only if latest run passes gates")
    p.add_argument("experiment_id")
    p.set_defaults(func=cmd_experiment_promote)

    p = sub.add_parser("validation-report", help="write strategy validation registry report")
    p.add_argument("--out", default="data/validation_report.md")
    p.set_defaults(func=cmd_validation_report)

    p = sub.add_parser("risk-budget", help="show Aoying risk budget")
    p.add_argument("--equity", type=float)
    p.set_defaults(func=cmd_risk_budget)

    p = sub.add_parser("universe", help="show Aoying-system default universe")
    p.set_defaults(func=cmd_universe)

    p = sub.add_parser(
        "attention",
        help="Aoying hot-event radar: event velocity/breadth + live market heat",
    )
    p.add_argument("--hours", type=float, default=6.0, help="recent event window")
    p.add_argument("--baseline-hours", type=float, default=42.0)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--no-market", action="store_true", help="skip market heat")
    p.add_argument("--no-equities", action="store_true", help="skip equity volume heat")
    p.add_argument("--state", default="", help="market snapshot state path for OI deltas")
    p.add_argument("--out", default="", help="also write the report to this markdown path")
    p.set_defaults(func=cmd_attention)

    p = sub.add_parser(
        "aoying-score", help="rank events with the Aoying scoring model"
    )
    p.add_argument("--hours", type=float, default=24.0)
    p.add_argument("--baseline-hours", type=float, default=72.0)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--regime", default="", help="manual regime label, e.g. risk_on")
    p.add_argument("--regime-fit", type=float, default=0.5, help="0 hostile to 1 supportive")
    p.add_argument("--no-equities", action="store_true", help="skip equity index regime inputs")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_aoying_score)

    p = sub.add_parser("derivatives", help="liquidation and basis forced-flow data")
    p.add_argument("symbols", nargs="?", default="BTC,ETH,SOL,HYPE,XRP,DOGE")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--liquidation-limit", type=int, default=100)
    p.add_argument("--emit-event", action="store_true")
    p.add_argument("--out")
    p.set_defaults(func=cmd_derivatives)

    p = sub.add_parser("regime", help="classify regime/liquidity for event trading")
    p.add_argument("--no-equities", action="store_true")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_regime)

    p = sub.add_parser("crowded", help="crowded positioning / forced-flow radar")
    p.add_argument("symbols", nargs="?", default="", help="optional comma-separated symbols")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--no-equities", action="store_true")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_crowded)

    p = sub.add_parser(
        "transmission", help="discover first/second-order assets from source symbols"
    )
    p.add_argument("symbols", help="comma-separated source symbols, e.g. NVDA or BTC")
    p.add_argument("--direction", type=int, default=0, choices=[-1, 0, 1])
    p.add_argument("--depth", type=int, default=2)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--no-equities", action="store_true")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_transmission)

    p = sub.add_parser(
        "transmission-event", help="discover transmission assets for a stored event"
    )
    p.add_argument("event_id")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--no-equities", action="store_true")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_transmission_event)

    p = sub.add_parser("sources", help="list configured feeds")
    p.add_argument("--source-file")
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser("ingest", help="ingest RSS/Atom feeds")
    p.add_argument("--source-file")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("add-event", help="add a manual/X/news event")
    p.add_argument("--title", required=True)
    p.add_argument("--body", default="")
    p.add_argument("--source", default="manual")
    p.add_argument("--source-type", default="manual")
    p.add_argument("--url", default="")
    p.add_argument("--published-at", default="")
    p.add_argument("--entities", default="", help="comma-separated symbols; blank = auto-match")
    p.add_argument("--tags", default="")
    p.add_argument("--credibility", type=float, default=0.6)
    p.add_argument("--surprise", type=float)
    p.add_argument("--priced-in", type=float, default=0.5)
    p.add_argument("--positioning", type=float, default=0.0)
    p.add_argument("--liquidity", type=float)
    p.add_argument("--direction", type=int, default=0, choices=[-1, 0, 1])
    p.set_defaults(func=cmd_add_event)

    p = sub.add_parser("import-jsonl", help="import events from JSONL")
    p.add_argument("path")
    p.set_defaults(func=cmd_import_jsonl)

    p = sub.add_parser(
        "import-payloads", help="import X/news webhook payloads from JSONL"
    )
    p.add_argument("path")
    p.set_defaults(func=cmd_import_payloads)

    p = sub.add_parser("x-status", help="show X source configuration without secrets")
    p.set_defaults(func=cmd_x_status)

    p = sub.add_parser("x-accounts", help="list/add/remove X watchlist accounts")
    p.add_argument("--add", default="")
    p.add_argument("--remove", default="")
    p.set_defaults(func=cmd_x_accounts)

    p = sub.add_parser("x-auth-login", help="OAuth PKCE login for X home timeline")
    p.add_argument("--redirect-uri", default="")
    p.add_argument("--timeout", type=int, default=300)
    p.set_defaults(func=cmd_x_auth_login)

    p = sub.add_parser("x-refresh", help="refresh stored X OAuth token")
    p.set_defaults(func=cmd_x_refresh)

    p = sub.add_parser("x-fetch", help="fetch X home timeline or watchlist into event radar")
    p.add_argument("--mode", choices=["home", "watchlist"], default="watchlist")
    p.add_argument("--accounts", default="")
    p.add_argument("--max-accounts", type=int, default=20)
    p.add_argument("--max-results", type=int, default=20)
    p.add_argument("--no-state", action="store_true")
    p.set_defaults(func=cmd_x_fetch)

    p = sub.add_parser("webhook", help="run local X/news webhook receiver")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument(
        "--token",
        default="",
        help="shared secret; default reads EVENT_RADAR_WEBHOOK_TOKEN from .env/environment",
    )
    p.set_defaults(func=cmd_webhook)

    p = sub.add_parser("market-snapshot", help="read Hyperliquid public funding/OI state")
    p.add_argument("--coins", default="BTC,ETH,SOL,HYPE,XRP,DOGE")
    p.add_argument("--min-funding", type=float, default=0.50, help="annualized absolute threshold")
    p.set_defaults(func=cmd_market_snapshot)

    p = sub.add_parser("sec-filings", help="ingest SEC EDGAR filings for watchlist tickers")
    p.add_argument("--tickers", default="", help="comma-separated; blank = default equity watchlist")
    p.add_argument("--forms", default="8-K", help="comma-separated forms, e.g. 8-K,10-Q,10-K")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--limit-per-ticker", type=int, default=10)
    p.add_argument("--refresh-tickers", action="store_true")
    p.set_defaults(func=cmd_sec_filings)

    p = sub.add_parser("earnings-calendar", help="fetch Nasdaq earnings calendar into calendar table")
    p.add_argument("--start", default="", help="YYYY-MM-DD; default today")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--tickers", default="", help="comma-separated; blank = default equity watchlist")
    p.add_argument("--all", action="store_true", help="keep every company, not just watchlist")
    p.set_defaults(func=cmd_earnings_calendar)

    p = sub.add_parser("macro-calendar", help="fetch Nasdaq US economic calendar")
    p.add_argument("--start", default="", help="YYYY-MM-DD; default today")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--min-importance", type=int, default=3)
    p.add_argument("--all", action="store_true", help="keep low-importance US events too")
    p.set_defaults(func=cmd_macro_calendar)

    p = sub.add_parser("fomc-calendar", help="fetch official Federal Reserve FOMC calendar")
    p.set_defaults(func=cmd_fomc_calendar)

    p = sub.add_parser(
        "exchange-announcements", help="ingest Binance/OKX listing and delisting announcements"
    )
    p.add_argument("--exchanges", default="binance,okx")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--days", type=int, default=14, help="0 keeps all returned announcements")
    p.set_defaults(func=cmd_exchange_announcements)

    p = sub.add_parser(
        "hyperliquid-universe", help="detect Hyperliquid perp listing/delisting by universe diff"
    )
    p.set_defaults(func=cmd_hyperliquid_universe)

    p = sub.add_parser("calendar", help="list stored upcoming calendar events")
    p.add_argument("--start", default="", help="YYYY-MM-DD; default today")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(func=cmd_calendar)

    p = sub.add_parser(
        "positioning", help="snapshot options chain, short interest, and FINRA short volume"
    )
    p.add_argument("symbols", help="comma-separated symbols, e.g. NVDA,COIN")
    p.add_argument("--max-expiries", type=int, default=6)
    p.add_argument("--finra-date", default="", help="YYYY-MM-DD; default latest available")
    p.add_argument("--emit-event", action="store_true", help="emit unusual positioning events")
    p.set_defaults(func=cmd_positioning)

    p = sub.add_parser("prices", help="fetch and cache 1-minute price bars")
    p.add_argument("symbol")
    p.add_argument("--days", type=float, default=5.0)
    p.add_argument("--start", default="", help="ISO timestamp; overrides --days")
    p.add_argument("--end", default="", help="ISO timestamp; default now")
    p.add_argument(
        "--provider",
        choices=["auto", "equity", "hyperliquid", "yahoo", "alpaca", "polygon"],
        default="auto",
    )
    p.add_argument("--feed", default="iex", help="Alpaca feed: iex or sip")
    p.add_argument("--out", default="", help="CSV path; default data/prices/<SYMBOL>_1m.csv")
    p.set_defaults(func=cmd_prices)

    p = sub.add_parser("reaction", help="measure post-event price reaction and priced-in estimate")
    p.add_argument("event_id")
    p.add_argument("--symbol", default="", help="default: first event entity")
    p.add_argument("--csv", default="", help="OHLCV CSV instead of fetched candles")
    p.add_argument(
        "--provider",
        choices=["auto", "equity", "hyperliquid", "yahoo", "alpaca", "polygon"],
        default="auto",
        help="auto: crypto -> Hyperliquid, equities -> Alpaca/Polygon if keyed else Yahoo",
    )
    p.add_argument("--feed", default="iex", help="Alpaca feed: iex or sip")
    p.add_argument("--interval", default="1m", help="Hyperliquid candle interval")
    p.add_argument("--lookback-hours", type=float, default=4.0)
    p.add_argument("--forward-hours", type=float, default=25.0)
    p.set_defaults(func=cmd_reaction)

    p = sub.add_parser("reactions", help="list stored price reactions")
    p.add_argument("event_id", nargs="?", default="")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_reactions)

    p = sub.add_parser("list", help="list scored events")
    p.add_argument("--min-score", type=float, default=0.0)
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="show one event and transmission paths")
    p.add_argument("event_id")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser(
        "draft-ticket", help="auto-draft a ticket from Aoying/transmission/crowded/regime"
    )
    p.add_argument("event_id")
    p.add_argument("--symbol", default="")
    p.add_argument("--side", choices=["long", "short"], default="")
    p.add_argument("--equity", type=float)
    p.add_argument("--risk-pct", type=float, default=None, help="default: risk_budget.json base ticket risk")
    p.add_argument("--time-stop-hours", type=float, default=48.0)
    p.add_argument("--force", action="store_true", help="draft even if Aoying bucket is ignore")
    p.add_argument("--preview", action="store_true", help="do not save the draft")
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--no-equities", action="store_true")
    p.set_defaults(func=cmd_draft_ticket)

    p = sub.add_parser("ticket", help="create a draft trade ticket from an event")
    p.add_argument("event_id")
    p.add_argument("--symbol")
    p.add_argument("--side", choices=["long", "short", "watch"])
    p.add_argument("--trigger", type=float)
    p.add_argument("--invalidation", type=float)
    p.add_argument("--target", type=float)
    p.add_argument("--equity", type=float)
    p.add_argument("--risk-pct", type=float, default=None, help="default: risk_budget.json base ticket risk")
    p.add_argument("--max-notional-pct", type=float, default=None, help="default: risk_budget.json max notional")
    p.add_argument("--time-stop-hours", type=float, default=48.0)
    p.set_defaults(func=cmd_ticket)

    p = sub.add_parser("tickets", help="list tickets")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_tickets)

    p = sub.add_parser("preflight", help="execution preflight risk checklist for a ticket")
    p.add_argument("ticket_id")
    p.add_argument("--price", type=float, default=0.0)
    p.add_argument("--equity", type=float)
    p.add_argument("--daily-loss-pct", type=float, default=0.0)
    p.add_argument("--weekly-loss-pct", type=float, default=0.0)
    p.add_argument("--consecutive-losses", type=int, default=0)
    p.add_argument("--max-daily-loss-pct", type=float, default=None, help="default: risk_budget.json daily loss stop")
    p.add_argument("--max-cluster-risk-pct", type=float, default=None, help="default: risk_budget.json cluster cap")
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--no-equities", action="store_true")
    p.add_argument("--refresh-derivatives", action="store_true")
    p.set_defaults(func=cmd_preflight)

    p = sub.add_parser("approve", help="approve a validated ticket for manual execution review")
    p.add_argument("ticket_id")
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("reject", help="reject a ticket")
    p.add_argument("ticket_id")
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_reject)

    p = sub.add_parser("outcome", help="record ticket outcome for review")
    p.add_argument("ticket_id")
    p.add_argument("--status", required=True, choices=sorted(OUTCOME_STATUSES))
    p.add_argument("--triggered-at", default="")
    p.add_argument("--entry-time", default="")
    p.add_argument("--entry-price", type=float)
    p.add_argument("--quantity", type=float)
    p.add_argument("--exit-time", default="")
    p.add_argument("--exit-price", type=float)
    p.add_argument("--fees", type=float, default=0.0)
    p.add_argument("--mfe-r", type=float, help="max favorable excursion in R")
    p.add_argument("--mae-r", type=float, help="max adverse excursion in R, usually negative")
    p.add_argument("--exit-reason", default="", help="target/stop/time_stop/manual/invalidation...")
    p.add_argument("--reason", default="", help="skip/no-fill/expiry reason")
    p.add_argument("--mistakes", default="", help="comma-separated tags, e.g. chased,late,oversized")
    p.add_argument("--lesson", default="")
    p.add_argument("--notes", default="")
    p.set_defaults(func=cmd_outcome)

    p = sub.add_parser("outcomes", help="list ticket outcomes")
    p.add_argument("ticket_id", nargs="?", default="")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_outcomes)

    p = sub.add_parser("review", help="review ticket outcomes and process leaks")
    p.add_argument("--limit", type=int, default=500)
    p.add_argument("--out")
    p.set_defaults(func=cmd_review)

    p = sub.add_parser("samples", help="sample library: pending queue, completeness, export")
    p.add_argument("--limit", type=int, default=500)
    p.add_argument("--pending-only", action="store_true")
    p.add_argument("--out")
    p.add_argument("--export-jsonl")
    p.add_argument("--export-csv")
    p.set_defaults(func=cmd_samples)

    p = sub.add_parser("journal", help="show ticket journal")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_journal)

    p = sub.add_parser("report", help="render markdown report")
    p.add_argument("--min-score", type=float, default=45.0)
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--out")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("seed-demo", help="seed clearly labeled synthetic demo events")
    p.set_defaults(func=cmd_seed_demo)

    p = sub.add_parser("watch", help="poll feeds/market state and print new high-score events")
    p.add_argument("--source-file")
    p.add_argument("--interval", type=int, default=300)
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--min-score", type=float, default=60.0)
    p.add_argument("--min-funding", type=float, default=0.50)
    p.add_argument("--sec", action="store_true", help="also poll SEC EDGAR filings")
    p.add_argument("--sec-days", type=int, default=3)
    p.add_argument(
        "--earnings-days",
        type=int,
        default=0,
        help="also refresh Nasdaq earnings calendar for N days; 0 disables",
    )
    p.add_argument(
        "--macro-days",
        type=int,
        default=0,
        help="also refresh Nasdaq macro + FOMC calendars for N days; 0 disables",
    )
    p.add_argument(
        "--exchange",
        action="store_true",
        help="also poll Binance/OKX announcements and Hyperliquid universe diffs",
    )
    p.add_argument("--once", action="store_true", help="run one watch cycle and exit")
    p.add_argument("--alert-min-score", type=float, default=55.0)
    p.add_argument("--cooldown-hours", type=float, default=12.0, help="per-cluster alert cooldown")
    p.add_argument("--max-age-hours", type=float, default=48.0, help="do not alert stale events")
    p.add_argument("--alert-log", default="", help="append alerts as JSONL to this path")
    p.add_argument(
        "--alert-webhook-url",
        default="",
        help="POST alerts JSON here; or set EVENT_RADAR_ALERT_WEBHOOK_URL in .env",
    )
    p.add_argument(
        "--positioning",
        default="",
        help="comma-separated symbols for options/short snapshots each cycle, e.g. NVDA,COIN",
    )
    p.add_argument("--daily-report", action="store_true", help="refresh today's daily report each cycle")
    p.add_argument("--aoying-daily", action="store_true", help="refresh integrated Aoying daily each cycle")
    p.add_argument("--verbose", action="store_true", help="print suppressed alert reasons")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("alerts", help="list recently sent alerts")
    p.add_argument("--days", type=float, default=7.0)
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_alerts)

    p = sub.add_parser("daily-report", help="write a daily event-radar report")
    p.add_argument("--date", default="", help="YYYY-MM-DD; default today in --tz")
    p.add_argument("--tz", default="America/New_York")
    p.add_argument("--min-score", type=float, default=45.0)
    p.add_argument("--calendar-days", type=int, default=7)
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--out", default="", help="default data/reports/<date>.md")
    p.add_argument("--aoying", action="store_true", help="append integrated Aoying daily section")
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--no-equities", action="store_true")
    p.set_defaults(func=cmd_daily_report)

    p = sub.add_parser("aoying-daily", help="integrated Aoying daily report")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--no-market", action="store_true")
    p.add_argument("--no-equities", action="store_true")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_aoying_daily)
    return parser


def main(argv: list[str] | None = None) -> int:
    _load_local_env()
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
