from __future__ import annotations

"""Sample library: one auditable sample per ticket.

A sample joins the originating event, the pre-registered ticket levels and
the latest outcome revision.  Process samples (skipped / not_triggered /
expired / invalidated without a fill) measure discipline; only closed
samples with a realized R may enter strategy validation.  Nothing here
places orders or rewrites history: missing fields are reported, not filled.
"""

import csv
import io
import json
from collections import Counter
from datetime import datetime, timezone
from statistics import mean
from typing import Any

from .models import Event, Ticket, parse_dt
from .outcomes import TERMINAL_STATUSES, TicketOutcome, latest_outcomes

PROCESS_STATUSES = {"skipped", "not_triggered", "expired", "invalidated", "triggered_not_filled"}
VALIDATION_TARGET_CLOSED = 30


def _missing(ticket: Ticket, outcome: TicketOutcome | None) -> list[str]:
    missing: list[str] = []
    if not ticket.thesis:
        missing.append("thesis")
    if not ticket.forced_flow:
        missing.append("forced_flow")
    if ticket.trigger is None:
        missing.append("trigger")
    if ticket.invalidation is None:
        missing.append("invalidation")
    if ticket.target is None:
        missing.append("target")
    if not ticket.evidence:
        missing.append("evidence")
    if not ticket.unknowns:
        missing.append("unknowns")
    if outcome is None:
        missing.append("outcome")
        return missing
    if outcome.status in PROCESS_STATUSES and not outcome.reason:
        missing.append("outcome_reason")
    if outcome.status in {"filled_open", "closed"}:
        if outcome.entry_price is None:
            missing.append("entry_price")
        if not outcome.entry_time:
            missing.append("entry_time")
        if not outcome.quantity:
            missing.append("quantity")
    if outcome.status == "closed":
        if outcome.exit_price is None:
            missing.append("exit_price")
        if not outcome.exit_time:
            missing.append("exit_time")
        if not outcome.exit_reason:
            missing.append("exit_reason")
        if outcome.realized_r is None:
            missing.append("realized_r")
        if outcome.mfe_r is None:
            missing.append("mfe_r")
        if outcome.mae_r is None:
            missing.append("mae_r")
    if outcome.status in TERMINAL_STATUSES and not outcome.lesson:
        missing.append("lesson")
    return missing


def build_samples(
    tickets: list[Ticket],
    outcomes: list[TicketOutcome],
    events: dict[str, Event] | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    events = events or {}
    latest = {o.ticket_id: o for o in latest_outcomes(outcomes)}
    revisions = Counter(o.ticket_id for o in outcomes)
    now = now or datetime.now(timezone.utc)
    samples: list[dict[str, Any]] = []
    for ticket in sorted(tickets, key=lambda t: t.created_at):
        outcome = latest.get(ticket.id)
        event = events.get(ticket.event_id)
        missing = _missing(ticket, outcome)
        # Completeness over the fields that apply to this sample's state.
        applicable = 7 + (1 if outcome is None else 0)
        if outcome is not None:
            applicable += 1 if outcome.status in PROCESS_STATUSES else 0
            applicable += 3 if outcome.status in {"filled_open", "closed"} else 0
            applicable += 6 if outcome.status == "closed" else 0
            applicable += 1 if outcome.status in TERMINAL_STATUSES else 0
        completeness = round(max(0.0, 1 - len(missing) / applicable), 4) if applicable else 0.0
        expired = bool(ticket.expires_at and parse_dt(ticket.expires_at) <= now)
        if outcome is None:
            kind = "pending"
            pending_reason = "expired_without_outcome" if expired else "awaiting_outcome"
        elif outcome.status == "closed":
            kind, pending_reason = "trade", ""
        elif outcome.status == "filled_open":
            kind, pending_reason = "open_trade", "awaiting_close"
        else:
            kind, pending_reason = "process", ""
        eligible = bool(
            outcome and outcome.status == "closed" and outcome.realized_r is not None
        )
        samples.append(
            {
                "sample_id": ticket.id,
                "kind": kind,
                "pending_reason": pending_reason,
                "symbol": ticket.symbol,
                "side": ticket.side,
                "cluster": ticket.cluster,
                "ticket_status": ticket.status,
                "created_at": ticket.created_at,
                "expires_at": ticket.expires_at,
                "event_id": ticket.event_id,
                "event_title": event.title if event else "",
                "event_source": event.source if event else "",
                "event_published_at": event.published_at if event else "",
                "event_observed_at": event.observed_at if event else "",
                "thesis": ticket.thesis,
                "forced_flow": ticket.forced_flow,
                "trigger": ticket.trigger,
                "invalidation": ticket.invalidation,
                "target": ticket.target,
                "entry_zone": ticket.entry_zone,
                "max_risk_pct": ticket.max_risk_pct,
                "evidence": ticket.evidence,
                "unknowns": ticket.unknowns,
                "outcome_status": outcome.status if outcome else "",
                "outcome_revisions": revisions.get(ticket.id, 0),
                "triggered_at": outcome.triggered_at if outcome else "",
                "entry_time": outcome.entry_time if outcome else "",
                "entry_price": outcome.entry_price if outcome else None,
                "exit_time": outcome.exit_time if outcome else "",
                "exit_price": outcome.exit_price if outcome else None,
                "quantity": outcome.quantity if outcome else None,
                "fees": outcome.fees if outcome else None,
                "slippage_bps": outcome.slippage_bps if outcome else None,
                "realized_pnl": outcome.realized_pnl if outcome else None,
                "realized_r": outcome.realized_r if outcome else None,
                "mfe_r": outcome.mfe_r if outcome else None,
                "mae_r": outcome.mae_r if outcome else None,
                "exit_reason": outcome.exit_reason if outcome else "",
                "reason": outcome.reason if outcome else "",
                "mistake_tags": outcome.mistake_tags if outcome else [],
                "lesson": outcome.lesson if outcome else "",
                "completeness": completeness,
                "missing_fields": missing,
                "eligible_for_validation": eligible,
                "costs_recorded": bool(outcome and outcome.fees),
            }
        )
    return samples


def summarize_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    kinds = Counter(s["kind"] for s in samples)
    statuses = Counter(s["outcome_status"] or "none" for s in samples)
    missing = Counter(f for s in samples for f in s["missing_fields"])
    eligible = [s for s in samples if s["eligible_for_validation"]]
    return {
        "total_samples": len(samples),
        "kind_counts": dict(kinds),
        "outcome_status_counts": dict(statuses),
        "pending": [s for s in samples if s["pending_reason"]],
        "incomplete": [s for s in samples if s["missing_fields"] and not s["pending_reason"]],
        "eligible_closed": len(eligible),
        "eligible_with_costs": sum(1 for s in eligible if s["costs_recorded"]),
        "validation_target_closed": VALIDATION_TARGET_CLOSED,
        "closed_progress": f"{len(eligible)}/{VALIDATION_TARGET_CLOSED}",
        "avg_completeness": round(mean(s["completeness"] for s in samples), 4) if samples else None,
        "missing_field_counts": dict(missing.most_common()),
        "symbols": dict(Counter(s["symbol"] for s in samples).most_common()),
    }


def export_jsonl(samples: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(s, ensure_ascii=False, sort_keys=True) + "\n" for s in samples)


CSV_FIELDS = [
    "sample_id", "kind", "symbol", "side", "cluster", "created_at", "event_source",
    "event_title", "trigger", "invalidation", "target", "max_risk_pct",
    "outcome_status", "entry_price", "exit_price", "quantity", "fees",
    "slippage_bps", "realized_pnl", "realized_r", "mfe_r", "mae_r",
    "exit_reason", "reason", "lesson", "completeness", "missing_fields",
    "eligible_for_validation", "costs_recorded",
]


def export_csv(samples: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for sample in samples:
        row = dict(sample)
        row["missing_fields"] = ";".join(sample["missing_fields"])
        writer.writerow(row)
    return buf.getvalue()


def render_samples(samples: list[dict[str, Any]]) -> str:
    summary = summarize_samples(samples)
    lines = ["# Sample Library", ""]
    lines.append(f"- Total samples (one per ticket): {summary['total_samples']}")
    lines.append(f"- Kinds: {summary['kind_counts'] or 'none'}")
    lines.append(f"- Outcome statuses: {summary['outcome_status_counts'] or 'none'}")
    lines.append(
        f"- Closed samples eligible for validation: {summary['closed_progress']} "
        f"({summary['eligible_with_costs']} with recorded fees/costs)"
    )
    lines.append(f"- Average completeness: {summary['avg_completeness']}")
    lines.append(f"- Missing fields: {summary['missing_field_counts'] or 'none'}")
    lines.append("")
    lines.append("## Pending queue")
    if summary["pending"]:
        for s in summary["pending"]:
            lines.append(
                f"- {s['symbol']} {s['side']} {s['sample_id'][:10]} · {s['pending_reason']} "
                f"· created {s['created_at']} · expires {s['expires_at'] or 'n/a'}"
            )
            lines.append(
                f"  backfill: .venv/bin/python -m event_radar outcome {s['sample_id'][:10]} "
                "--status <skipped|not_triggered|closed|...> --reason \"...\" --lesson \"...\""
            )
    else:
        lines.append("- none")
    lines.append("")
    lines.append("## Incomplete samples (recorded but missing fields)")
    if summary["incomplete"]:
        for s in summary["incomplete"]:
            lines.append(
                f"- {s['symbol']} {s['side']} {s['sample_id'][:10]} · {s['outcome_status']} "
                f"· completeness {s['completeness']} · missing {', '.join(s['missing_fields'])}"
            )
    else:
        lines.append("- none")
    lines.append("")
    lines.append("## Samples")
    for s in samples:
        r = f" {s['realized_r']:+.2f}R" if s["realized_r"] is not None else ""
        lines.append(
            f"- {s['symbol']} {s['side'].upper()} {s['sample_id'][:10]} · {s['kind']} · "
            f"{s['outcome_status'] or 'no outcome'}{r} · completeness {s['completeness']}"
            + (f" · lesson: {s['lesson']}" if s["lesson"] else "")
        )
    lines.extend(
        [
            "",
            "Guardrails: process samples (skipped/not_triggered/expired) measure discipline, "
            "not edge, and never enter the R series. Only closed samples with realized R are "
            "validation-eligible; fees must be recorded before costs_included can be claimed. "
            "Missing fields are reported, never backfilled by guesswork.",
        ]
    )
    return "\n".join(lines) + "\n"
