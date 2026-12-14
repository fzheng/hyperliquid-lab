from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .aoying import rank_aoying_events
from .attention import build_attention
from .crowded import analyze_crypto, analyze_equity, rank_crowded
from .regime import classify_regime
from .samples import build_samples, summarize_samples
from .transmission import discover_second_order
from .universe import EQUITY_EVENT_NODES


def build_aoying_daily(
    store,
    *,
    crypto_rows: list[dict] | None = None,
    market_rows: list[dict] | None = None,
    equity_moves: dict[str, float] | None = None,
    report_date: date | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    events = store.recent_events(limit=2000)
    attention = build_attention(
        events, market_rows=market_rows, recent_hours=24, baseline_hours=72, limit=50
    )
    regime = classify_regime(crypto_rows or [], equity_moves or {}) if crypto_rows else None
    aoying = rank_aoying_events(events, attention, regime=regime, limit=30)

    snapshots_by_symbol: dict[str, dict[str, dict]] = {}
    for snapshot in store.list_positioning_snapshots(limit=300):
        if snapshot.get("symbol") and snapshot.get("kind"):
            snapshots_by_symbol.setdefault(snapshot["symbol"], {}).setdefault(
                snapshot["kind"], snapshot
            )
    market = {row["symbol"]: row for row in market_rows or []}
    crowded_rows = [analyze_crypto(row) for row in crypto_rows or []]
    crowded_rows.extend(
        analyze_equity(symbol, market.get(symbol), snapshots_by_symbol.get(symbol, {}))
        for symbol in EQUITY_EVENT_NODES
    )
    crowded = rank_crowded(crowded_rows, limit=limit)
    derivatives = sorted(
        [
            snapshot
            for by_kind in snapshots_by_symbol.values()
            for kind, snapshot in by_kind.items()
            if kind == "derivatives"
        ],
        key=lambda row: float(row.get("cascade_score") or 0),
        reverse=True,
    )[:limit]

    transmission_candidates: list[dict] = []
    seen: set[str] = set()
    for row in attention[:8]:
        direction = 0
        for candidate in discover_second_order(
            [row["symbol"]], direction=direction, attention_rows=attention, limit=8
        ):
            if candidate["depth"] == 0 or candidate["symbol"] in seen:
                continue
            if candidate["state"] != "quiet_not_hot":
                continue
            seen.add(candidate["symbol"])
            transmission_candidates.append(candidate)
    transmission_candidates.sort(
        key=lambda row: row["discovery_score"], reverse=True
    )

    report_date = report_date or date.today()
    calendar = store.list_calendar_events(
        report_date.isoformat(), (report_date + timedelta(days=7)).isoformat(), 100
    )
    tickets = [
        ticket
        for ticket in store.list_tickets(limit=200)
        if ticket.status in {"draft_research", "approved", "watch", "open"}
    ]
    all_tickets = store.list_tickets(limit=500)
    sample_summary = summarize_samples(
        build_samples(all_tickets, store.list_outcomes(limit=2000))
    )
    action_queue = []
    for sample in sample_summary["pending"]:
        action_queue.append(
            f"backfill outcome for {sample['symbol']} ticket `{sample['sample_id'][:10]}` "
            f"({sample['pending_reason']}); run `samples --pending-only`"
        )
    for row in aoying:
        if row["bucket"] == "ticket_candidate":
            action_queue.append(
                f"draft ticket for `{row['event_id'][:10]}` ({','.join(row['entities'])}) after primary-source check"
            )
        elif row["bucket"] == "fade_or_trap_watch":
            action_queue.append(
                f"fade/trap watch `{row['event_id'][:10]}` ({','.join(row['entities'])}): do not chase"
            )
    if not action_queue:
        action_queue.append("no ticket candidate; watchlist only, no forced trade")
    if regime and regime["size_multiplier"] == 0:
        action_queue.insert(0, "regime blocks new event risk; protect capital")
    for row in derivatives:
        if float(row.get("cascade_score") or 0) >= 60:
            action_queue.append(
                f"derivatives cascade watch {row['symbol']}: {','.join(row.get('labels') or [])}; "
                "forced flow active, do not chase without trigger/invalidation"
            )

    return {
        "date": report_date.isoformat(),
        "regime": regime,
        "attention": attention[:limit],
        "aoying": aoying[:limit],
        "crowded": crowded,
        "derivatives": derivatives,
        "transmission": transmission_candidates[:limit],
        "calendar": calendar[:30],
        "tickets": tickets[:limit],
        "sample_summary": sample_summary,
        "action_queue": action_queue,
    }


def render_aoying_daily(data: dict[str, Any]) -> str:
    lines = [
        f"# Aoying Daily — {data['date']}",
        "",
        "Hot event -> attention -> transmission -> crowded fuel/trap -> regime size. "
        "No orders are placed.",
        "",
        "## Action queue",
        "",
    ]
    lines.extend(f"- {item}" for item in data["action_queue"])
    lines.append("")

    regime = data["regime"]
    lines.extend(["## Regime / liquidity", ""])
    if regime:
        lines.append(
            f"- **{regime['label']}** · event friendliness {regime['event_friendliness']:.1f}/100 · "
            f"fit {regime['fit']:.2f} · size x{regime['size_multiplier']}"
        )
        lines.append(
            f"- risk {regime['risk_score']:+.1f} · liquidity {regime['liquidity_score']:.1f} · "
            f"trend {regime['trend_strength']:.2f} · crowding {regime['crowding']:.2f}"
        )
        lines.append("- playbooks: " + "; ".join(regime["playbooks"]))
        lines.extend(f"- evidence: {reason}" for reason in regime["reasons"])
    else:
        lines.append("- regime unavailable (market fetch off or failed)")
    lines.append("")

    lines.extend(["## Attention radar", ""])
    if not data["attention"]:
        lines.append("- no attention rows")
    for row in data["attention"]:
        market = row.get("market") or {}
        heat = (row.get("market_heat") or {}).get("total", 0)
        lines.append(
            f"- **{row['symbol']}** combined {row['combined']:.1f} · market heat {heat:.1f}/40"
            + (
                f" · move {market['price_change_24h']:+.2%}"
                if market.get("price_change_24h") is not None
                else ""
            )
        )
    lines.append("")

    lines.extend(["## Aoying event scores", ""])
    if not data["aoying"]:
        lines.append("- no scored events")
    for row in data["aoying"]:
        lines.append(
            f"- **{row['total']:.1f} {row['bucket']}** `{row['event_id'][:10]}` "
            f"{','.join(row['entities'])} · {row['title']}"
        )
        if row.get("blockers"):
            lines.append(f"  blockers: {'; '.join(row['blockers'])}")
    lines.append("")

    lines.extend(["## Crowded / forced flow", ""])
    for row in data["crowded"]:
        lines.append(
            f"- **{row['symbol']}** {row['label']} · crowded {row['crowded_score']:.1f} · "
            f"fuel {row['fuel_score']:.1f} · trap {row['trap_score']:.1f}"
        )
        lines.append(f"  {row['forced_flow']}")
    lines.append("")

    lines.extend(["## Liquidation / basis", ""])
    if not data.get("derivatives"):
        lines.append("- no derivatives snapshot stored; run `derivatives BTC,ETH,SOL,HYPE,XRP,DOGE`")
    for row in data.get("derivatives") or []:
        lines.append(
            f"- **{row['symbol']}** cascade {float(row.get('cascade_score') or 0):.1f} · "
            f"{','.join(row.get('labels') or [])} · basis {float(row.get('basis_bps') or 0):.1f}bp · "
            f"liq ${float(row.get('liquidation_total_notional') or 0):,.0f} · "
            f"imbalance {float(row.get('liquidation_imbalance') or 0):+.2f}"
        )
    lines.append("")

    lines.extend(["## Quiet transmission candidates", ""])
    if not data["transmission"]:
        lines.append("- none quiet enough; candidates are already hot or unmapped")
    for row in data["transmission"]:
        lines.append(
            f"- **{row['symbol']}** discovery {row['discovery_score']:.1f} · "
            f"{row['order']} · path {row['path_text']} · lag {row['lag_prior']}"
        )
    lines.append("")

    lines.extend(["## Calendar next 7 days", ""])
    if not data["calendar"]:
        lines.append("- no calendar entries stored")
    for item in data["calendar"]:
        lines.append(f"- {item.event_date} · {item.timing} · **{item.symbol}** · {item.title}")
    lines.append("")

    lines.extend(["## Open/draft tickets", ""])
    if not data["tickets"]:
        lines.append("- none")
    for ticket in data["tickets"]:
        lines.append(
            f"- `{ticket.id[:10]}` {ticket.symbol} {ticket.side} · {ticket.status} · "
            f"trigger {ticket.trigger} · invalidation {ticket.invalidation} · target {ticket.target}"
        )
    summary = data.get("sample_summary") or {}
    lines.extend(["## Sample library", ""])
    lines.append(
        f"- samples {summary.get('total_samples', 0)} · kinds {summary.get('kind_counts') or {}} "
        f"· closed eligible {summary.get('closed_progress', '0/30')} "
        f"· pending {len(summary.get('pending') or [])} "
        f"· avg completeness {summary.get('avg_completeness')}"
    )
    lines.append("- process samples measure discipline only; only closed R enters validation")
    lines.append("")
    return "\n".join(lines)
