from __future__ import annotations

from datetime import timedelta

from .entities import transmission_paths
from .models import Event, Score, Ticket, iso, parse_dt, utcnow
from .risk_budget import load_risk_budget


def size_position(
    equity: float,
    risk_pct: float,
    entry: float,
    stop: float,
    max_notional_pct: float | None = None,
) -> dict[str, float]:
    """Size from invalidation distance; leverage is an output, never a target."""
    if equity <= 0 or entry <= 0 or stop <= 0 or entry == stop:
        return {}
    if max_notional_pct is None:
        max_notional_pct = float(load_risk_budget()["max_notional_pct"])
    risk_dollars = equity * risk_pct / 100.0
    per_unit_risk = abs(entry - stop)
    quantity = risk_dollars / per_unit_risk
    notional = quantity * entry
    max_notional = equity * max_notional_pct / 100.0
    capped = notional > max_notional
    if capped:
        quantity = max_notional / entry
        notional = max_notional
    effective_risk = quantity * per_unit_risk
    return {
        "equity": round(equity, 2),
        "risk_budget": round(risk_dollars, 2),
        "effective_risk": round(effective_risk, 2),
        "quantity": round(quantity, 8),
        "notional": round(notional, 2),
        "notional_pct_equity": round(notional / equity * 100.0, 4),
        "capped_by_notional": 1.0 if capped else 0.0,
    }


def reward_risk(ticket: Ticket) -> float | None:
    if ticket.trigger is None or ticket.invalidation is None or ticket.target is None:
        return None
    risk = abs(ticket.trigger - ticket.invalidation)
    reward = abs(ticket.target - ticket.trigger)
    return reward / risk if risk > 0 else None


def validate_ticket(ticket: Ticket, min_reward_risk: float | None = None) -> list[str]:
    budget = load_risk_budget()
    if min_reward_risk is None:
        min_reward_risk = float(budget["min_reward_risk"])
    errors: list[str] = []
    if ticket.side == "watch":
        errors.append("side is watch; resolve direction before approval")
    if ticket.trigger is None or ticket.invalidation is None or ticket.target is None:
        errors.append("trigger, invalidation, and target are all required")
    elif ticket.side == "long" and not (ticket.invalidation < ticket.trigger < ticket.target):
        errors.append("long requires invalidation < trigger < target")
    elif ticket.side == "short" and not (ticket.target < ticket.trigger < ticket.invalidation):
        errors.append("short requires target < trigger < invalidation")
    rr = reward_risk(ticket)
    if rr is not None and rr < min_reward_risk:
        errors.append(f"reward/risk {rr:.2f}R is below {min_reward_risk:.2f}R minimum")
    max_ticket = float(budget["max_ticket_risk_pct"])
    if ticket.max_risk_pct <= 0 or ticket.max_risk_pct > max_ticket:
        errors.append(f"max_risk_pct must be >0 and <={max_ticket:g} for the convex satellite")
    if ticket.expires_at and parse_dt(ticket.expires_at) <= utcnow():
        errors.append("ticket has expired")
    if not ticket.thesis.strip() or not ticket.forced_flow.strip():
        errors.append("thesis and forced-flow explanation are required")
    return errors


def create_ticket(
    event: Event,
    score: Score,
    symbol: str | None = None,
    side: str | None = None,
    trigger: float | None = None,
    invalidation: float | None = None,
    target: float | None = None,
    equity: float | None = None,
    risk_pct: float | None = None,
    max_notional_pct: float | None = None,
    time_stop_hours: float = 48.0,
) -> Ticket:
    if risk_pct is None:
        risk_pct = float(load_risk_budget()["base_ticket_risk_pct"])
    paths = transmission_paths(event.entities)
    chosen = None
    if symbol:
        symbol = symbol.upper()
        chosen = next((p for p in paths if p["symbol"] == symbol), None)
    elif paths:
        # Prefer a liquid second-order name only when it is nearly as strong as
        # the direct exposure; otherwise stay with the direct instrument.
        chosen = paths[0]
        symbol = chosen["symbol"]
    else:
        symbol = "WATCH"

    if side is None:
        direction = score.direction * (chosen["sign"] if chosen else 1)
        side = "long" if direction > 0 else "short" if direction < 0 else "watch"

    channel = chosen["channel"] if chosen else "unmapped"
    source_entity = chosen["source"] if chosen else "unknown"
    thesis = (
        f"{event.title} | Exposure: {symbol} via {source_entity} ({channel}). "
        f"Event score {score.total:.1f}/{score.grade}; priced-in estimate "
        f"{event.priced_in:.0%}; positioning {event.positioning:+.2f}."
    )
    evidence = [
        f"source={event.source}; credibility={event.credibility:.2f}",
        f"published_at={event.published_at}; observed_at={event.observed_at}",
        *[f"score: {reason}" for reason in score.reasons],
    ]
    if event.url:
        evidence.append(f"url={event.url}")
    unknowns = [
        "Has price already moved enough that the event is priced in?",
        "Is positioning confirming or contradicting the thesis?",
        "What exact print/close proves the thesis wrong?",
        "Is this correlated with an existing position or another live ticket?",
        "Can the position be exited at the assumed slippage in current liquidity?",
    ]
    sizing: dict[str, float] = {}
    if equity and trigger is not None and invalidation is not None:
        sizing = size_position(equity, risk_pct, trigger, invalidation, max_notional_pct)

    ticket = Ticket(
        event_id=event.id,
        symbol=symbol,
        side=side,
        thesis=thesis,
        forced_flow=score.forced_flow,
        trigger=trigger,
        invalidation=invalidation,
        target=target,
        entry_zone=(
            f"near {trigger:g}; do not chase beyond the prewritten zone"
            if trigger is not None
            else "not set; research only"
        ),
        time_stop_hours=time_stop_hours,
        max_risk_pct=risk_pct,
        cluster=source_entity,
        evidence=evidence,
        unknowns=unknowns,
        sizing=sizing,
        expires_at=iso(utcnow() + timedelta(hours=time_stop_hours)),
    )
    ticket.status = "draft" if not validate_ticket(ticket) else "draft_research"
    return ticket


def render_ticket(ticket: Ticket) -> str:
    rr = reward_risk(ticket)
    lines = [
        f"### Ticket {ticket.id[:10]} · {ticket.symbol} {ticket.side.upper()} · {ticket.status}",
        "",
        f"- Thesis: {ticket.thesis}",
        f"- Forced flow: {ticket.forced_flow}",
        f"- Trigger: {ticket.trigger if ticket.trigger is not None else 'not set'}",
        f"- Invalidation: {ticket.invalidation if ticket.invalidation is not None else 'not set'}",
        f"- Target: {ticket.target if ticket.target is not None else 'not set'}",
        f"- Reward/risk: {rr:.2f}R" if rr is not None else "- Reward/risk: not calculable yet",
        f"- Max risk: {ticket.max_risk_pct:.2f}% of equity",
        f"- Time stop: {ticket.time_stop_hours:g}h; expires {ticket.expires_at}",
        f"- Cluster: {ticket.cluster}",
    ]
    if ticket.sizing:
        lines.append(
            "- Sizing: "
            + ", ".join(f"{k}={v}" for k, v in ticket.sizing.items())
        )
    lines.extend(["", "Evidence:"])
    lines.extend(f"- {item}" for item in ticket.evidence)
    lines.extend(["", "Unknowns to resolve before approval:"])
    lines.extend(f"- {item}" for item in ticket.unknowns)
    errors = validate_ticket(ticket)
    if errors:
        lines.extend(["", "Approval blockers:"])
        lines.extend(f"- {error}" for error in errors)
    return "\n".join(lines)


def render_report(
    events: list[tuple[Event, Score]],
    tickets: list[Ticket],
    calendar_events=None,
    reactions=None,
    outcomes=None,
) -> str:
    lines = [
        "# Event Radar Report",
        "",
        f"Generated: {iso(utcnow())}",
        "",
        "## Highest-scored events",
        "",
    ]
    if not events:
        lines.append("No events in this report selection.")
    for event, score in events:
        paths = transmission_paths(event.entities)
        exposure = ", ".join(
            f"{p['symbol']}({p['strength']:.2f})" for p in paths[:5]
        ) or "unmapped"
        lines.extend(
            [
                f"### {score.total:.1f} {score.grade} · {event.title}",
                "",
                f"- Event ID: `{event.id}`",
                f"- Source: {event.source}; published {event.published_at}; observed {event.observed_at}",
                f"- Entities: {', '.join(event.entities) or 'none'}; exposures: {exposure}",
                f"- Direction: {score.direction:+d}; forced flow: {score.forced_flow}",
                f"- Reasons: {'; '.join(score.reasons) or 'none'}",
            ]
        )
        if event.url:
            lines.append(f"- URL: {event.url}")
        lines.append("")
    earnings_items = [
        item for item in calendar_events or [] if item.metadata.get("kind") != "macro"
    ]
    macro_items = [
        item for item in calendar_events or [] if item.metadata.get("kind") == "macro"
    ]
    lines.extend(["## Upcoming earnings calendar", ""])
    if not earnings_items:
        lines.append("No upcoming earnings calendar entries stored.")
    for item in earnings_items:
        lines.append(
            f"- {item.event_date} · {item.timing} · **{item.symbol}** · {item.title} · "
            f"EPS forecast {item.eps_forecast or 'n/a'} · {item.source}"
        )
    lines.extend(["", "## Upcoming macro calendar", ""])
    if not macro_items:
        lines.append("No upcoming macro calendar entries stored.")
    for item in macro_items:
        lines.append(
            f"- {item.event_date} · {item.timing} ET · **{item.symbol}** · {item.title} · "
            f"importance {item.metadata.get('importance', 'n/a')} · "
            f"consensus {item.metadata.get('consensus') or 'n/a'} · "
            f"previous {item.metadata.get('previous') or 'n/a'} · {item.source}"
        )
    lines.extend(["", "## Price reactions", ""])
    if not reactions:
        lines.append("No price reactions recorded yet.")
    for reaction in reactions or []:
        hour = reaction.horizons.get("60", {})
        hour_text = (
            f"+60m {hour['return_pct']:+.2f}%" if hour.get("available") else "+60m n/a"
        )
        priced = (
            f"{reaction.priced_in_estimate:.0%}"
            if reaction.priced_in_estimate is not None
            else "n/a"
        )
        lines.append(
            f"- {reaction.symbol} event {reaction.event_id[:10]} · {hour_text} · "
            f"24h runup {reaction.max_runup_pct}% · drawdown {reaction.max_drawdown_pct}% · "
            f"volume ratio {reaction.volume_ratio_60m} · priced-in {priced} · {reaction.source}"
        )
    lines.extend(["", "## Ticket outcome review", ""])
    if outcomes:
        from .outcomes import render_review

        review = render_review(outcomes)
        lines.extend(review.splitlines()[2:])
    else:
        lines.append("No ticket outcomes recorded yet.")
    lines.extend(["", "## Trade tickets", ""])
    if not tickets:
        lines.append("No tickets yet.")
    for ticket in tickets:
        lines.extend([render_ticket(ticket), ""])
    lines.extend(
        [
            "## Guardrail",
            "",
            "Tickets are research drafts. This system does not place orders; approval only marks a ticket as reviewed.",
        ]
    )
    return "\n".join(lines) + "\n"
