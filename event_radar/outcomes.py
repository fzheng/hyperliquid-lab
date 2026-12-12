from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import asdict, dataclass, field
from statistics import mean
from typing import Any

from .models import Ticket, iso, utcnow

OUTCOME_STATUSES = {
    "skipped",
    "not_triggered",
    "triggered_not_filled",
    "filled_open",
    "closed",
    "expired",
    "invalidated",
}
TERMINAL_STATUSES = {"skipped", "not_triggered", "closed", "expired", "invalidated"}


@dataclass
class TicketOutcome:
    ticket_id: str
    status: str
    symbol: str = ""
    side: str = ""
    triggered_at: str = ""
    entry_time: str = ""
    entry_price: float | None = None
    quantity: float | None = None
    exit_time: str = ""
    exit_price: float | None = None
    fees: float = 0.0
    slippage_bps: float | None = None
    realized_pnl: float | None = None
    planned_risk_dollars: float | None = None
    realized_r: float | None = None
    mfe_r: float | None = None
    mae_r: float | None = None
    exit_reason: str = ""
    reason: str = ""  # skip / no-fill / expiry reason
    mistake_tags: list[str] = field(default_factory=list)
    lesson: str = ""
    notes: str = ""
    recorded_at: str = field(default_factory=lambda: iso(utcnow()))
    id: str = ""

    def __post_init__(self) -> None:
        self.status = self.status.lower()
        if self.status not in OUTCOME_STATUSES:
            raise ValueError(f"status must be one of {sorted(OUTCOME_STATUSES)}")
        self.symbol = self.symbol.upper()
        self.side = self.side.lower()
        self.mistake_tags = [tag.strip().lower() for tag in self.mistake_tags if tag.strip()]
        if not self.id:
            seed = "|".join([self.ticket_id, self.status, self.recorded_at])
            self.id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TicketOutcome":
        return cls(**data)


def build_outcome(
    ticket: Ticket,
    status: str,
    triggered_at: str = "",
    entry_time: str = "",
    entry_price: float | None = None,
    quantity: float | None = None,
    exit_time: str = "",
    exit_price: float | None = None,
    fees: float = 0.0,
    mfe_r: float | None = None,
    mae_r: float | None = None,
    exit_reason: str = "",
    reason: str = "",
    mistake_tags: list[str] | None = None,
    lesson: str = "",
    notes: str = "",
) -> TicketOutcome:
    if quantity is None and ticket.sizing.get("quantity"):
        quantity = float(ticket.sizing["quantity"])

    slippage_bps = None
    if entry_price is not None and ticket.trigger:
        raw_bps = (entry_price / ticket.trigger - 1) * 10_000
        # Positive means adverse: paid up on a long, sold lower on a short.
        slippage_bps = round(raw_bps if ticket.side == "long" else -raw_bps, 2)

    planned_risk = None
    if ticket.sizing.get("effective_risk"):
        planned_risk = float(ticket.sizing["effective_risk"])
    elif entry_price is not None and quantity and ticket.invalidation is not None:
        planned_risk = abs(entry_price - ticket.invalidation) * quantity
    elif ticket.trigger is not None and quantity and ticket.invalidation is not None:
        planned_risk = abs(ticket.trigger - ticket.invalidation) * quantity

    realized_pnl = None
    realized_r = None
    if entry_price is not None and exit_price is not None and quantity:
        direction = 1 if ticket.side == "long" else -1 if ticket.side == "short" else 0
        realized_pnl = round(direction * (exit_price - entry_price) * quantity - fees, 4)
        if planned_risk:
            realized_r = round(realized_pnl / planned_risk, 4)

    return TicketOutcome(
        ticket_id=ticket.id,
        status=status,
        symbol=ticket.symbol,
        side=ticket.side,
        triggered_at=triggered_at,
        entry_time=entry_time,
        entry_price=entry_price,
        quantity=quantity,
        exit_time=exit_time,
        exit_price=exit_price,
        fees=fees,
        slippage_bps=slippage_bps,
        realized_pnl=realized_pnl,
        planned_risk_dollars=round(planned_risk, 4) if planned_risk else None,
        realized_r=realized_r,
        mfe_r=mfe_r,
        mae_r=mae_r,
        exit_reason=exit_reason,
        reason=reason,
        mistake_tags=mistake_tags or [],
        lesson=lesson,
        notes=notes,
    )


def latest_outcomes(outcomes: list[TicketOutcome]) -> list[TicketOutcome]:
    """One outcome per ticket: the most recently recorded revision."""
    latest: dict[str, TicketOutcome] = {}
    for outcome in sorted(outcomes, key=lambda item: item.recorded_at):
        latest[outcome.ticket_id] = outcome
    return sorted(latest.values(), key=lambda item: item.recorded_at, reverse=True)


def review_outcomes(outcomes: list[TicketOutcome]) -> dict[str, Any]:
    latest = latest_outcomes(outcomes)
    closed = [item for item in latest if item.status == "closed" and item.realized_r is not None]
    filled = [
        item
        for item in latest
        if item.status in {"filled_open", "closed"} or item.entry_price is not None
    ]
    triggered = [
        item
        for item in latest
        if item.status in {"triggered_not_filled", "filled_open", "closed", "invalidated"}
        or item.triggered_at
    ]
    wins = [item for item in closed if (item.realized_r or 0) > 0]
    losses = [item for item in closed if (item.realized_r or 0) < 0]
    slippages = [item.slippage_bps for item in latest if item.slippage_bps is not None]
    mfes = [item.mfe_r for item in closed if item.mfe_r is not None]
    maes = [item.mae_r for item in closed if item.mae_r is not None]
    captures = [
        item.realized_r / item.mfe_r
        for item in closed
        if item.realized_r is not None and item.mfe_r and item.mfe_r > 0
    ]
    mistakes = Counter(tag for item in latest for tag in item.mistake_tags)
    statuses = Counter(item.status for item in latest)
    exit_reasons = Counter(item.exit_reason for item in closed if item.exit_reason)
    skip_reasons = [
        item.reason for item in latest if item.status in {"skipped", "not_triggered"} and item.reason
    ]
    return {
        "tickets_with_outcomes": len(latest),
        "status_counts": dict(statuses),
        "triggered": len(triggered),
        "filled": len(filled),
        "closed": len(closed),
        "fill_rate_of_triggered": round(len(filled) / len(triggered), 4) if triggered else None,
        "win_rate": round(len(wins) / len(closed), 4) if closed else None,
        "expectancy_r": round(mean(item.realized_r for item in closed), 4) if closed else None,
        "total_r": round(sum(item.realized_r for item in closed), 4) if closed else None,
        "total_pnl": round(sum(item.realized_pnl or 0 for item in closed), 2) if closed else None,
        "avg_win_r": round(mean(item.realized_r for item in wins), 4) if wins else None,
        "avg_loss_r": round(mean(item.realized_r for item in losses), 4) if losses else None,
        "avg_slippage_bps": round(mean(slippages), 2) if slippages else None,
        "avg_mfe_r": round(mean(mfes), 4) if mfes else None,
        "avg_mae_r": round(mean(maes), 4) if maes else None,
        "avg_capture_ratio": round(mean(captures), 4) if captures else None,
        "mistake_tags": dict(mistakes.most_common()),
        "exit_reasons": dict(exit_reasons.most_common()),
        "skip_reasons": skip_reasons,
    }


def render_outcome(outcome: TicketOutcome) -> str:
    parts = [
        f"{outcome.symbol} {outcome.side.upper()} ticket {outcome.ticket_id[:10]} · {outcome.status}"
    ]
    if outcome.entry_price is not None:
        parts.append(f"entry {outcome.entry_price:g}")
    if outcome.exit_price is not None:
        parts.append(f"exit {outcome.exit_price:g}")
    if outcome.quantity:
        parts.append(f"qty {outcome.quantity:g}")
    if outcome.realized_pnl is not None:
        parts.append(f"PnL {outcome.realized_pnl:+.2f}")
    if outcome.realized_r is not None:
        parts.append(f"{outcome.realized_r:+.2f}R")
    if outcome.slippage_bps is not None:
        parts.append(f"slippage {outcome.slippage_bps:+.1f}bp")
    if outcome.mfe_r is not None or outcome.mae_r is not None:
        parts.append(f"MFE {outcome.mfe_r}R / MAE {outcome.mae_r}R")
    line = " · ".join(parts)
    details = []
    if outcome.reason:
        details.append(f"reason: {outcome.reason}")
    if outcome.exit_reason:
        details.append(f"exit: {outcome.exit_reason}")
    if outcome.mistake_tags:
        details.append(f"mistakes: {', '.join(outcome.mistake_tags)}")
    if outcome.lesson:
        details.append(f"lesson: {outcome.lesson}")
    if outcome.notes:
        details.append(f"notes: {outcome.notes}")
    return line + (("\n  " + "; ".join(details)) if details else "")


def render_review(outcomes: list[TicketOutcome]) -> str:
    review = review_outcomes(outcomes)
    lines = ["# Ticket Outcome Review", ""]
    if not review["tickets_with_outcomes"]:
        lines.append("No ticket outcomes recorded yet.")
        return "\n".join(lines) + "\n"

    def fmt(value, suffix=""):
        return "n/a" if value is None else f"{value}{suffix}"

    lines.extend(
        [
            f"- Tickets with outcomes: {review['tickets_with_outcomes']}",
            f"- Status counts: {review['status_counts']}",
            f"- Triggered: {review['triggered']}; filled: {review['filled']}; "
            f"fill rate of triggered: {fmt(review['fill_rate_of_triggered'])}",
            f"- Closed: {review['closed']}; win rate: {fmt(review['win_rate'])}",
            f"- Expectancy: {fmt(review['expectancy_r'], 'R')}; total: "
            f"{fmt(review['total_r'], 'R')} / PnL {fmt(review['total_pnl'])}",
            f"- Avg win: {fmt(review['avg_win_r'], 'R')}; avg loss: {fmt(review['avg_loss_r'], 'R')}",
            f"- Avg entry slippage vs trigger: {fmt(review['avg_slippage_bps'], 'bp')}",
            f"- Avg MFE: {fmt(review['avg_mfe_r'], 'R')}; avg MAE: {fmt(review['avg_mae_r'], 'R')}; "
            f"avg capture of MFE: {fmt(review['avg_capture_ratio'])}",
            f"- Mistake tags: {review['mistake_tags'] or 'none'}",
            f"- Exit reasons: {review['exit_reasons'] or 'none'}",
        ]
    )
    if review["skip_reasons"]:
        lines.append("- Skip/no-trigger reasons:")
        lines.extend(f"  - {reason}" for reason in review["skip_reasons"])
    lines.extend(["", "## Latest outcome per ticket", ""])
    for outcome in latest_outcomes(outcomes):
        lines.append(f"- {render_outcome(outcome)}")
    lines.extend(
        [
            "",
            "Interpretation guardrail: expectancy from a handful of tickets is not an edge estimate. "
            "Use this review to find process leaks first: chasing, late entries, oversizing, "
            "moving invalidation, and skipping valid triggers.",
        ]
    )
    return "\n".join(lines) + "\n"
