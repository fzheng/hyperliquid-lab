from __future__ import annotations

import statistics
from typing import Any

from .models import Event, Score, Ticket
from .risk_budget import load_risk_budget
from .tickets import create_ticket, validate_ticket


def propose_levels(bars: list, side: str) -> dict[str, Any]:
    """Mechanical placeholder levels from recent structure/volatility.

    These are draft scaffolding only.  A human must replace/confirm them
    with real structure levels before approval; the ticket stays
    draft_research and approval still runs every discipline check.
    """
    if not bars or side not in {"long", "short"}:
        return {}
    recent = bars[-390:]  # roughly one equity session of 1m bars / 6.5h crypto
    close = recent[-1].close
    swing_high = max(bar.high for bar in recent)
    swing_low = min(bar.low for bar in recent)
    ranges = [bar.high - bar.low for bar in recent if bar.high >= bar.low]
    minute_range = statistics.median(ranges) if ranges else close * 0.001
    # Scale 1m noise to a decision horizon; floor at 0.8% so invalidation
    # is not inside ordinary spread/noise for liquid names.
    atr_proxy = max(minute_range * 12, close * 0.008)
    if side == "long":
        trigger = close
        invalidation = max(swing_low, close - atr_proxy)
        if invalidation >= trigger:
            invalidation = trigger - atr_proxy
        risk = trigger - invalidation
        target = trigger + 2.0 * risk
        entry_zone = f"pullback/reclaim near {trigger:.4g}; pass if gap > {trigger + 0.5 * risk:.4g}"
    else:
        trigger = close
        invalidation = min(swing_high, close + atr_proxy)
        if invalidation <= trigger:
            invalidation = trigger + atr_proxy
        risk = invalidation - trigger
        target = trigger - 2.0 * risk
        entry_zone = f"bounce/reject near {trigger:.4g}; pass if gap < {trigger - 0.5 * risk:.4g}"
    return {
        "trigger": round(trigger, 6),
        "invalidation": round(invalidation, 6),
        "target": round(target, 6),
        "entry_zone": entry_zone,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "atr_proxy": atr_proxy,
        "level_source": "mechanical placeholder from recent swing/volatility; human must confirm structure levels",
    }


def draft_ticket(
    event: Event,
    score: Score,
    *,
    symbol: str,
    side: str,
    bars: list,
    aoying: dict | None = None,
    transmission: list[dict] | None = None,
    crowded: dict | None = None,
    regime: dict | None = None,
    equity: float | None = None,
    risk_pct: float | None = None,
    time_stop_hours: float = 48.0,
) -> tuple[Ticket, dict[str, Any]]:
    levels = propose_levels(bars, side)
    if risk_pct is None:
        risk_pct = float(load_risk_budget()["base_ticket_risk_pct"])
    size_multiplier = float((regime or {}).get("size_multiplier", 1.0))
    effective_risk_pct = round(risk_pct * size_multiplier, 4)
    ticket = create_ticket(
        event,
        score,
        symbol=symbol,
        side=side,
        trigger=levels.get("trigger"),
        invalidation=levels.get("invalidation"),
        target=levels.get("target"),
        equity=equity,
        risk_pct=effective_risk_pct if effective_risk_pct > 0 else risk_pct,
        time_stop_hours=time_stop_hours,
    )
    if levels.get("entry_zone"):
        ticket.entry_zone = levels["entry_zone"]
    # Auto-drafts never become approval-ready on mechanical levels alone.
    ticket.status = "draft_research"
    ticket.thesis += (
        " AUTO-DRAFT: levels are mechanical placeholders, not human structure levels."
    )
    if aoying:
        ticket.evidence.append(
            f"aoying score {aoying['total']:.1f} bucket {aoying['bucket']}; "
            f"blockers {aoying.get('blockers') or 'none'}"
        )
    if transmission:
        top = transmission[0]
        ticket.evidence.append(
            f"transmission {top['path_text']} discovery {top['discovery_score']:.1f} "
            f"state {top['state']}"
        )
    if crowded:
        ticket.evidence.append(
            f"crowded {crowded['label']} score {crowded['crowded_score']:.1f}; "
            f"forced flow: {crowded['forced_flow']}"
        )
        ticket.forced_flow = crowded["forced_flow"]
    if regime:
        ticket.evidence.append(
            f"regime {regime['label']} fit {regime['fit']:.2f} "
            f"size x{regime['size_multiplier']}; effective risk {effective_risk_pct:.3f}%"
        )
    ticket.unknowns = [
        "Replace mechanical trigger/invalidation/target with human structure levels",
        "Confirm catalyst from primary source, not headline alone",
        "Confirm priced-in state and whether attention is forming or saturated",
        "Confirm crowded side is fuel for this side, not trap against it",
        "Confirm correlation with existing positions/live tickets",
        "Confirm exit liquidity and slippage assumption",
        *ticket.unknowns,
    ]
    meta = {
        "levels": levels,
        "effective_risk_pct": effective_risk_pct,
        "regime_size_multiplier": size_multiplier,
        "approval_blockers": validate_ticket(ticket),
        "human_blockers": [
            "mechanical levels require human confirmation",
            *(
                ["regime size multiplier is 0; no new event risk"]
                if size_multiplier == 0
                else []
            ),
        ],
    }
    return ticket, meta


def render_draft(ticket: Ticket, meta: dict[str, Any]) -> str:
    from .tickets import render_ticket

    lines = [render_ticket(ticket), "", "Auto-draft checks:"]
    lines.append(f"- level source: {meta['levels'].get('level_source', 'none')}")
    lines.append(f"- effective risk: {meta['effective_risk_pct']:.3f}% of equity")
    for blocker in meta["human_blockers"]:
        lines.append(f"- human blocker: {blocker}")
    lines.append("- no order placed; approve remains a separate human step")
    return "\n".join(lines) + "\n"
