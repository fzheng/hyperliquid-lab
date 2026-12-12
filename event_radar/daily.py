from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .models import iso, parse_dt
from .outcomes import latest_outcomes, review_outcomes


def _day_window(report_date: date, tz_name: str) -> tuple[datetime, datetime, ZoneInfo]:
    tz = ZoneInfo(tz_name)
    start_local = datetime.combine(report_date, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc), tz


def render_daily_report(
    store,
    report_date: date | None = None,
    tz_name: str = "America/New_York",
    min_score: float = 45.0,
    calendar_days: int = 7,
    limit: int = 30,
) -> str:
    tz = ZoneInfo(tz_name)
    report_date = report_date or datetime.now(tz).date()
    start_utc, end_utc, _ = _day_window(report_date, tz_name)
    events = store.list_events_observed_between(iso(start_utc), iso(end_utc), limit=500)
    alerts = store.list_alerts_between(iso(start_utc), iso(end_utc), limit=200)
    calendar = store.list_calendar_events(
        report_date.isoformat(),
        (report_date + timedelta(days=calendar_days)).isoformat(),
        200,
    )
    tickets = store.list_tickets(limit=200)
    open_tickets = [
        ticket
        for ticket in tickets
        if ticket.status in {"draft_research", "approved", "watch", "open"}
    ]
    outcomes = latest_outcomes(store.list_outcomes(limit=500))
    review = review_outcomes(outcomes)
    reactions = [
        reaction
        for reaction in store.list_reactions(limit=100)
        if start_utc <= parse_dt(reaction.observed_at) < end_utc
    ]

    lines = [
        f"# Event Radar Daily Report — {report_date.isoformat()} ({tz_name})",
        "",
        "No orders are placed by this system. Alerts and tickets require human review.",
        "",
        "## Summary",
        "",
        f"- Events first observed: {len(events)}",
        f"- Events at/above {min_score:.0f}: {sum(1 for _e, s in events if s.total >= min_score)}",
        f"- Alerts sent: {len(alerts)}",
        f"- Open/draft tickets: {len(open_tickets)}",
        f"- Reactions recorded: {len(reactions)}",
        f"- Tickets with outcomes: {review['tickets_with_outcomes']}",
        "",
    ]

    by_source = Counter(event.source for event, _score in events)
    if by_source:
        lines.extend(["## Events by source", ""])
        for source, count in by_source.most_common(15):
            lines.append(f"- {source}: {count}")
        lines.append("")

    lines.extend([f"## Top events observed today (score >= {min_score:.0f})", ""])
    top = [(event, score) for event, score in events if score.total >= min_score][:limit]
    if not top:
        lines.append("No qualifying events observed today.")
    for event, score in top:
        entities = ",".join(event.entities) or "-"
        lines.append(
            f"- **{score.total:.1f}/{score.grade}** `{event.id[:10]}` [{entities}] "
            f"{event.title} · {event.source} · published {event.published_at}"
        )
    lines.append("")

    lines.extend(["## Alerts sent", ""])
    if not alerts:
        lines.append("No alerts sent today.")
    for alert in alerts[:limit]:
        lines.append(
            f"- {alert['sent_at']} · **{alert['score']:.1f}/{alert['grade']}** "
            f"`{alert['event_id'][:10]}` {alert['title']}"
        )
    lines.append("")

    lines.extend([f"## Calendar next {calendar_days} days", ""])
    if not calendar:
        lines.append("No calendar entries stored for this window.")
    for item in calendar[:80]:
        if item.metadata.get("kind") == "macro":
            detail = (
                f"importance {item.metadata.get('importance', 'n/a')} · "
                f"consensus {item.metadata.get('consensus') or 'n/a'} · "
                f"previous {item.metadata.get('previous') or 'n/a'}"
            )
        else:
            detail = f"EPS forecast {item.eps_forecast or 'n/a'}"
        lines.append(
            f"- {item.event_date} · {item.timing} · **{item.symbol}** · {item.title} · {detail}"
        )
    lines.append("")

    lines.extend(["## Open tickets", ""])
    if not open_tickets:
        lines.append("No open or draft tickets.")
    for ticket in open_tickets[:limit]:
        lines.append(
            f"- `{ticket.id[:10]}` {ticket.symbol} {ticket.side} · {ticket.status} · "
            f"trigger {ticket.trigger} · invalidation {ticket.invalidation} · "
            f"target {ticket.target} · max risk {ticket.max_risk_pct}% · expires {ticket.expires_at}"
        )
    lines.append("")

    lines.extend(["## Reactions recorded today", ""])
    if not reactions:
        lines.append("No reactions recorded today.")
    for reaction in reactions[:limit]:
        ret60 = reaction.horizons.get("60", {}).get("return_pct")
        lines.append(
            f"- {reaction.symbol} event `{reaction.event_id[:10]}` · +60m {ret60}% · "
            f"24h runup {reaction.max_runup_pct}% · drawdown {reaction.max_drawdown_pct}% · "
            f"priced-in {reaction.priced_in_estimate:.0%}"
            if reaction.priced_in_estimate is not None
            else f"- {reaction.symbol} event `{reaction.event_id[:10]}`"
        )
    lines.append("")

    lines.extend(
        [
            "## Outcome review snapshot",
            "",
            f"- Closed: {review['closed']} · win rate {review['win_rate']}",
            f"- Expectancy: {review['expectancy_r']}R · total {review['total_r']}R · PnL {review['total_pnl']}",
            f"- Mistake tags: {review['mistake_tags'] or 'none'}",
            "",
            "Expectancy from a handful of tickets is not an edge estimate; use it first to find process leaks.",
            "",
        ]
    )
    return "\n".join(lines)
