from __future__ import annotations

from collections import deque
from typing import Any

from .entities import ENTITIES
from .models import Event, clamp

LAG_BY_DEPTH = {0: "immediate", 1: "same session", 2: "same/next session", 3: "next sessions"}


def transmission_graph(
    sources: list[str],
    *,
    direction: int = 0,
    max_depth: int = 2,
    decay: float = 0.82,
) -> list[dict[str, Any]]:
    """Multi-hop transmission paths from source entities.

    Strength decays by hop.  Sign multiplies through the path, so a hot
    inflation print can be negative for QQQ/BTC/TLT through rates channels.
    """
    best: dict[str, dict[str, Any]] = {}
    queue: deque[dict[str, Any]] = deque()
    for source in sources:
        symbol = source.upper()
        entity = ENTITIES.get(symbol)
        queue.append(
            {
                "symbol": symbol,
                "source": symbol,
                "path": [symbol],
                "channels": ["direct"],
                "depth": 0,
                "strength": 1.0,
                "sign": 1,
                "liquidity": entity.liquidity if entity else 0.45,
                "asset_type": entity.asset_type if entity else "unknown",
            }
        )
    while queue:
        node = queue.popleft()
        current = best.get(node["symbol"])
        if current is None or node["strength"] > current["strength"]:
            best[node["symbol"]] = node
        if node["depth"] >= max_depth:
            continue
        entity = ENTITIES.get(node["symbol"])
        if entity is None:
            continue
        for relation in entity.relations:
            if relation.symbol in node["path"]:
                continue
            target = ENTITIES.get(relation.symbol)
            strength = node["strength"] * relation.strength * (decay if node["depth"] else 1.0)
            queue.append(
                {
                    "symbol": relation.symbol,
                    "source": node["source"],
                    "path": [*node["path"], relation.symbol],
                    "channels": [*node["channels"], relation.channel],
                    "depth": node["depth"] + 1,
                    "strength": round(strength, 6),
                    "sign": node["sign"] * relation.sign,
                    "liquidity": target.liquidity if target else 0.5,
                    "asset_type": target.asset_type if target else "unknown",
                }
            )
    rows = []
    for node in best.values():
        implied_direction = direction * node["sign"] if direction else 0
        rows.append(
            {
                **node,
                "order": {0: "direct", 1: "first_order", 2: "second_order"}.get(
                    node["depth"], "third_order_plus"
                ),
                "lag_prior": LAG_BY_DEPTH.get(node["depth"], "next sessions"),
                "implied_direction": implied_direction,
                "path_text": " -> ".join(node["path"]),
                "channel_text": " / ".join(node["channels"][1:]) or "direct",
            }
        )
    return sorted(rows, key=lambda row: (row["strength"], row["liquidity"]), reverse=True)


def discover_second_order(
    sources: list[str],
    *,
    direction: int = 0,
    attention_rows: list[dict] | None = None,
    max_depth: int = 2,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Rank transmission candidates, favoring strong-but-not-yet-hot names.

    Aoying's edge is often the second asset that has not moved yet.  So the
    discovery score rewards transmission strength and liquidity, gives a
    bonus when attention is present but not saturated, and penalizes names
    that are already extremely hot / likely priced in.
    """
    attention = {row["symbol"]: row for row in attention_rows or []}
    rows = transmission_graph(sources, direction=direction, max_depth=max_depth)
    discovered = []
    for row in rows:
        att = attention.get(row["symbol"], {})
        attention_total = float(att.get("combined") or 0.0)
        market = att.get("market") or {}
        move = abs(float(market.get("price_change_24h") or 0.0))
        attention_factor = 0.55 + 0.45 * clamp(attention_total / 60.0)
        saturation_penalty = clamp((attention_total - 70.0) / 30.0) * 0.35
        move_penalty = clamp(move / 0.20) * 0.25
        quiet_bonus = 0.15 if row["depth"] >= 1 and attention_total < 25 else 0.0
        score = 100 * clamp(
            row["strength"] * row["liquidity"] * attention_factor
            + quiet_bonus
            - saturation_penalty
            - move_penalty
        )
        discovered.append(
            {
                **row,
                "attention_total": round(attention_total, 2),
                "price_change_24h": market.get("price_change_24h"),
                "discovery_score": round(score, 2),
                "state": (
                    "already_hot"
                    if attention_total >= 70 or move >= 0.15
                    else "attention_forming"
                    if attention_total >= 25
                    else "quiet_not_hot"
                    if row["depth"] >= 1
                    else "direct"
                ),
            }
        )
    discovered.sort(key=lambda row: row["discovery_score"], reverse=True)
    return discovered[:limit]


def event_transmission(
    event: Event,
    *,
    attention_rows: list[dict] | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    return discover_second_order(
        event.entities,
        direction=event.direction,
        attention_rows=attention_rows,
        limit=limit,
    )


def render_transmission(rows: list[dict[str, Any]], title: str = "Transmission discovery") -> str:
    lines = [
        f"# {title}",
        "",
        "Discovery score favors strong transmission + liquidity + forming attention; "
        "already-hot names are penalized. Not a trade recommendation.",
        "",
    ]
    if not rows:
        lines.append("No transmission paths. Add the entity to the graph or check the symbol.")
        return "\n".join(lines) + "\n"
    for index, row in enumerate(rows, 1):
        direction = {1: "long bias", -1: "short bias", 0: "direction unresolved"}[
            row["implied_direction"]
        ]
        lines.append(
            f"{index}. **{row['symbol']}** discovery {row['discovery_score']:.1f} · "
            f"{row['order']} · {row['state']} · {direction}"
        )
        lines.append(
            f"   path {row['path_text']} · strength {row['strength']:.2f} · "
            f"liquidity {row['liquidity']:.2f} · lag {row['lag_prior']}"
        )
        lines.append(
            f"   channel {row['channel_text']} · attention {row['attention_total']:.1f}"
            + (
                f" · 24h {row['price_change_24h']:+.2%}"
                if row.get("price_change_24h") is not None
                else ""
            )
        )
    return "\n".join(lines) + "\n"
