from __future__ import annotations

import math
from typing import Any

from .entities import liquidity_for, transmission_paths
from .models import Event, clamp, parse_dt, utcnow
from .scoring import infer_direction, infer_surprise, infer_tags

SUSTAINABLE_KEYWORDS = {
    "listing", "list", "approval", "approved", "guidance", "raises", "partnership",
    "acquisition", "merger", "buyback", "index", "inclusion", "launch", "record",
    "revenue", "contract", "upgrade", "settlement",
}
ONE_OFF_KEYWORDS = {
    "hack", "exploit", "outage", "resign", "lawsuit", "investigation", "recall",
    "delay", "warning", "liquidation", "halt", "breach",
}


def persistence_class(event: Event) -> str:
    text = f"{event.title} {event.body}".lower()
    sustainable = sum(word in text for word in SUSTAINABLE_KEYWORDS)
    one_off = sum(word in text for word in ONE_OFF_KEYWORDS)
    if event.source_type in {"exchange_announcement", "sec_filing", "macro_calendar"}:
        sustainable += 1
    if sustainable > one_off:
        return "sustainable"
    if one_off > sustainable:
        return "one_off_or_negative_shock"
    return "unknown"


def aoying_score(
    event: Event,
    *,
    attention_row: dict | None = None,
    regime: dict | None = None,
    now=None,
) -> dict[str, Any]:
    """Aoying-style event score.

    This is deliberately separate from the legacy event score.  It ranks
    whether an event deserves a ticket draft under the Aoying method:
    hot event + attention forming + transmission + forced flow + regime fit,
    penalized for priced-in and staleness.  It never recommends an order.
    """
    now = parse_dt(now) if now is not None else utcnow()
    published = parse_dt(event.published_at)
    age_hours = max(0.0, (now - published).total_seconds() / 3600.0)
    tags = infer_tags(event)
    direction = infer_direction(event)
    surprise = infer_surprise(event)
    paths = transmission_paths(event.entities)
    transmission = paths[0]["strength"] if paths else 0.25
    liquidity = event.liquidity if event.liquidity is not None else liquidity_for(event.entities)

    attention_total = 0.0
    market_heat = 0.0
    if attention_row:
        attention_total = float(attention_row.get("combined") or 0.0)
        heat = attention_row.get("market_heat") or {}
        market_heat = float(heat.get("total") or 0.0)
    attention_component = clamp(attention_total / 100.0)

    regime_fit = 0.5
    regime_label = "unknown"
    if regime:
        regime_label = str(regime.get("label") or "unknown")
        regime_fit = clamp(float(regime.get("fit") if regime.get("fit") is not None else 0.5))

    persistence = persistence_class(event)
    persistence_bonus = {"sustainable": 5.0, "unknown": 0.0, "one_off_or_negative_shock": -3.0}[
        persistence
    ]

    half_life = 18.0
    if "macro" in tags:
        half_life = 10.0
    elif "earnings" in tags:
        half_life = 48.0
    elif "security" in tags or "positioning" in tags:
        half_life = 6.0
    freshness = math.exp(-math.log(2) * age_hours / half_life)

    components = {
        "credibility": 15.0 * event.credibility,
        "surprise": 15.0 * surprise,
        "attention": 20.0 * attention_component,
        "transmission": 15.0 * transmission,
        "liquidity": 10.0 * liquidity,
        "crowded_forced_flow": 10.0 * abs(event.positioning),
        "regime_fit": 10.0 * regime_fit,
        "persistence": persistence_bonus,
        "priced_in_penalty": -20.0 * event.priced_in,
    }
    raw = sum(components.values())
    total = max(0.0, min(100.0, raw * (0.55 + 0.45 * freshness)))

    blockers: list[str] = []
    if direction == 0:
        blockers.append("direction unresolved")
    if event.priced_in >= 0.7:
        blockers.append("likely priced in; chasing has poor payoff")
    if liquidity < 0.35:
        blockers.append("liquidity too thin for planned size")
    if attention_total < 20:
        blockers.append("attention not confirmed yet")
    if regime_fit < 0.35:
        blockers.append(f"regime hostile ({regime_label})")
    if age_hours > half_life * 2:
        blockers.append("stale relative to event half-life")

    if total >= 70 and not blockers:
        bucket = "ticket_candidate"
    elif total >= 55 and event.priced_in >= 0.7 and abs(event.positioning) >= 0.5:
        bucket = "fade_or_trap_watch"
    elif total >= 50:
        bucket = "watch"
    else:
        bucket = "ignore"

    reasons: list[str] = []
    if attention_total >= 50:
        reasons.append("attention is forming")
    if market_heat >= 20:
        reasons.append("market heat confirms event attention")
    if paths:
        reasons.append(f"transmission via {paths[0]['symbol']} ({paths[0]['channel']})")
    if abs(event.positioning) >= 0.5:
        reasons.append("crowded positioning can become forced flow")
    if persistence == "sustainable":
        reasons.append("event looks persistent, not one headline")
    if surprise >= 0.65:
        reasons.append("high surprise")

    return {
        "event_id": event.id,
        "title": event.title,
        "entities": event.entities,
        "direction": direction,
        "total": round(total, 2),
        "bucket": bucket,
        "components": {key: round(value, 2) for key, value in components.items()},
        "attention_total": round(attention_total, 2),
        "market_heat": round(market_heat, 2),
        "persistence": persistence,
        "regime": regime_label,
        "age_hours": round(age_hours, 2),
        "freshness": round(freshness, 4),
        "blockers": blockers,
        "reasons": reasons,
        "transmission": paths[:5],
    }


def rank_aoying_events(
    events: list[Event],
    attention_rows: list[dict] | None = None,
    *,
    regime: dict | None = None,
    limit: int = 20,
    now=None,
) -> list[dict[str, Any]]:
    attention_by_symbol = {row["symbol"]: row for row in attention_rows or []}
    scored = []
    for event in events:
        if event.source_type in {"positioning", "attention", "market_state"}:
            continue
        row = None
        for entity in event.entities:
            if entity in attention_by_symbol:
                row = attention_by_symbol[entity]
                break
        scored.append(aoying_score(event, attention_row=row, regime=regime, now=now))
    scored.sort(key=lambda item: item["total"], reverse=True)
    return scored[:limit]


def render_aoying_scores(scored: list[dict[str, Any]]) -> str:
    lines = [
        "# Aoying event scores",
        "",
        "ticket_candidate = worth drafting a ticket with trigger/invalidation/target/risk. Not an order.",
        "",
    ]
    if not scored:
        lines.append("No scored events.")
        return "\n".join(lines) + "\n"
    for index, item in enumerate(scored, 1):
        direction = {1: "long bias", -1: "short bias", 0: "direction unresolved"}[item["direction"]]
        lines.append(
            f"{index}. **{item['total']:.1f} {item['bucket']}** · {','.join(item['entities']) or '-'} · "
            f"{direction} · {item['title']}"
        )
        lines.append(
            f"   attention {item['attention_total']:.1f} · market heat {item['market_heat']:.1f} · "
            f"persistence {item['persistence']} · age {item['age_hours']}h"
        )
        lines.append(
            "   components: "
            + ", ".join(f"{key}={value}" for key, value in item["components"].items())
        )
        if item["reasons"]:
            lines.append(f"   reasons: {'; '.join(item['reasons'])}")
        if item["blockers"]:
            lines.append(f"   blockers: {'; '.join(item['blockers'])}")
    return "\n".join(lines) + "\n"
