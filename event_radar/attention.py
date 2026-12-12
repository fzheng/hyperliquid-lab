from __future__ import annotations

"""Aoying-style hot-event / attention / turnover radar.

This is roadmap item 1 in AOYING_SYSTEM.md.  It answers "where is attention
forming?" from two independent kinds of evidence, kept separate on purpose:

* Event attention (0-60): how fast stored events mentioning an entity are
  arriving now versus their own baseline, how many distinct sources carry
  them, and how credible/surprising they are.  Email setups are just one
  possible event source here; nothing in the score knows or cares which
  inbox a headline came from.
* Market heat (0-40, crypto only for now): a cross-sectional snapshot of the
  whole Hyperliquid perp universe -- day volume, turnover versus open
  interest, 24h move, and funding crowding.  Dynamic discovery is the point:
  any listed coin can surface, not only the default majors.

A high score means "worth writing a ticket", never "open a position".
Missing market data is reported as unknown, not treated as zero heat.
"""

import json
import math
import urllib.request
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any

from .models import Event, clamp, iso, parse_dt, utcnow

HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"


def _f(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def parse_hyperliquid_contexts(meta: dict, contexts: list[dict]) -> list[dict]:
    """Normalize metaAndAssetCtxs into per-coin market-heat rows."""
    rows: list[dict] = []
    for asset, ctx in zip(meta.get("universe", []), contexts):
        coin = str(asset.get("name", "")).upper()
        if not coin or asset.get("isDelisted"):
            continue
        mark = _f(ctx.get("markPx"))
        prev = _f(ctx.get("prevDayPx")) or mark
        oi_notional = _f(ctx.get("openInterest")) * mark
        day_volume = _f(ctx.get("dayNtlVlm"))
        rows.append(
            {
                "symbol": coin,
                "mark_px": mark,
                "price_change_24h": (mark / prev - 1.0) if prev else 0.0,
                "day_volume": day_volume,
                "open_interest_notional": oi_notional,
                # Turnover > 1 means the whole OI changed hands today:
                # attention is arriving faster than leverage is parked.
                "turnover": day_volume / oi_notional if oi_notional > 0 else 0.0,
                "funding_annualized": _f(ctx.get("funding")) * 24 * 365,
            }
        )
    return rows


def fetch_hyperliquid_contexts(timeout: float = 15.0) -> list[dict]:
    """Read the public Hyperliquid perp universe.  No account or key."""
    try:
        from hyperliquid.info import Info
        from hyperliquid.utils import constants

        meta, contexts = Info(constants.MAINNET_API_URL, skip_ws=True).meta_and_asset_ctxs()
        return parse_hyperliquid_contexts(meta, contexts)
    except ImportError:
        pass
    except Exception:
        pass
    payload = json.dumps({"type": "metaAndAssetCtxs"}).encode("utf-8")
    last_error: Exception | None = None
    for _ in range(3):
        request = urllib.request.Request(
            HYPERLIQUID_INFO_URL,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "event-radar/0.1",
                "Accept-Encoding": "identity",
                "Connection": "close",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                chunks = []
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
            meta, contexts = json.loads(b"".join(chunks).decode("utf-8"))
            return parse_hyperliquid_contexts(meta, contexts)
        except Exception as exc:  # transient incomplete reads on large payloads
            last_error = exc
    raise RuntimeError(f"Hyperliquid public info request failed: {last_error}")


def market_heat(row: dict) -> dict:
    """Score one market row 0-40 with explainable components."""
    volume = row["day_volume"]
    # $1m/day -> 0, $1bn/day -> full marks, log scale in between.
    volume_pts = 12.0 * clamp((math.log10(volume) - 6.0) / 3.0) if volume > 0 else 0.0
    turnover_pts = 12.0 * clamp(row["turnover"] / 3.0)
    move_pts = 8.0 * clamp(abs(row["price_change_24h"]) / 0.15)
    funding_pts = 8.0 * clamp(abs(row["funding_annualized"]) / 1.0)
    components = {
        "volume": round(volume_pts, 2),
        "turnover": round(turnover_pts, 2),
        "move_24h": round(move_pts, 2),
        "funding_crowding": round(funding_pts, 2),
    }
    return {"total": round(sum(components.values()), 2), "components": components}


def event_attention(
    events: list[Event],
    now=None,
    recent_hours: float = 6.0,
    baseline_hours: float = 42.0,
) -> dict[str, dict]:
    """Per-entity event-attention scores (0-60) from stored events.

    Velocity compares the recent mention rate with the entity's own prior
    baseline rate, so a normally-quiet name suddenly mentioned by three
    sources outranks a mega-cap that is mentioned every hour.
    """
    now = parse_dt(now) if now is not None else utcnow()
    recent_start = now - timedelta(hours=recent_hours)
    baseline_start = recent_start - timedelta(hours=baseline_hours)
    recent: dict[str, list[Event]] = defaultdict(list)
    baseline_counts: dict[str, int] = defaultdict(int)
    for event in events:
        # Self-generated positioning/attention/market-state events must not
        # feed back into attention and manufacture a hot name.
        if event.source_type in {"positioning", "attention", "market_state"}:
            continue
        published = parse_dt(event.published_at)
        if published > now:
            continue
        for entity in event.entities:
            if published >= recent_start:
                recent[entity].append(event)
            elif published >= baseline_start:
                baseline_counts[entity] += 1

    out: dict[str, dict] = {}
    for entity, evs in recent.items():
        recent_rate = len(evs) / max(recent_hours, 0.01)
        baseline_rate = baseline_counts.get(entity, 0) / max(baseline_hours, 0.01)
        # +0.5/h smoothing: a first-ever mention is interesting, not infinite.
        velocity_ratio = (recent_rate + 0.5) / (baseline_rate + 0.5)
        velocity_pts = 25.0 * clamp(math.log2(max(velocity_ratio, 1.0)) / 3.0)
        sources = {e.source for e in evs}
        breadth_pts = 15.0 * clamp((len(sources) - 1) / 4.0)
        quality = sum(e.credibility * (e.surprise if e.surprise is not None else 0.4) for e in evs) / len(evs)
        quality_pts = 10.0 * clamp(quality / 0.6)
        newest_age_h = max(0.0, (now - max(parse_dt(e.published_at) for e in evs)).total_seconds() / 3600.0)
        recency_pts = 10.0 * math.exp(-math.log(2) * newest_age_h / max(recent_hours, 0.01))
        components = {
            "velocity": round(velocity_pts, 2),
            "source_breadth": round(breadth_pts, 2),
            "quality": round(quality_pts, 2),
            "recency": round(recency_pts, 2),
        }
        out[entity] = {
            "symbol": entity,
            "total": round(sum(components.values()), 2),
            "components": components,
            "recent_events": len(evs),
            "baseline_events": baseline_counts.get(entity, 0),
            "velocity_ratio": round(velocity_ratio, 2),
            "distinct_sources": len(sources),
            "newest_age_hours": round(newest_age_h, 2),
            "top_title": max(evs, key=lambda e: parse_dt(e.published_at)).title,
        }
    return out


def build_attention(
    events: list[Event],
    market_rows: list[dict] | None = None,
    previous_market: dict[str, dict] | None = None,
    now=None,
    recent_hours: float = 6.0,
    baseline_hours: float = 42.0,
    limit: int = 20,
) -> list[dict]:
    """Merge event attention with market heat into one ranked list.

    Entities with only market heat (no stored events) still surface -- that
    is dynamic discovery.  Entities with only events keep their raw 0-60
    event score (not rescaled, which would inflate a single mention) and
    are flagged market_unknown instead of being buried.
    """
    attention = event_attention(events, now=now, recent_hours=recent_hours, baseline_hours=baseline_hours)
    market = {row["symbol"]: row for row in (market_rows or [])}
    previous_market = previous_market or {}
    symbols = set(attention) | set(market)
    ranked: list[dict] = []
    for symbol in symbols:
        ev = attention.get(symbol)
        row = market.get(symbol)
        heat = market_heat(row) if row else None
        event_total = ev["total"] if ev else 0.0
        if heat is not None:
            combined = event_total + heat["total"]
        elif ev is not None:
            combined = event_total
        else:
            continue
        entry: dict[str, Any] = {
            "symbol": symbol,
            "combined": round(combined, 2),
            "event_attention": ev,
            "market_heat": heat,
            "market": row,
            "unknowns": [],
        }
        if row is None:
            entry["unknowns"].append("no live market-heat row (equity/macro or market fetch off)")
        if ev is None:
            entry["unknowns"].append("market heat without a stored event: find the catalyst before ticketing")
        prev = previous_market.get(symbol)
        if row is not None and prev and prev.get("open_interest_notional"):
            entry["oi_change_pct"] = round(
                row["open_interest_notional"] / prev["open_interest_notional"] - 1.0, 4
            )
        ranked.append(entry)
    ranked.sort(key=lambda e: e["combined"], reverse=True)
    return ranked[:limit]


def load_market_state(path: str | Path) -> dict[str, dict]:
    path = Path(path)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {row["symbol"]: row for row in data.get("rows", []) if "symbol" in row}


def save_market_state(path: str | Path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"saved_at": iso(utcnow()), "rows": rows}, indent=2),
        encoding="utf-8",
    )


def render_attention(ranked: list[dict], recent_hours: float = 6.0) -> str:
    lines = [
        f"# Attention radar (last {recent_hours:g}h events + live market heat)",
        "",
        "High score = worth writing a ticket. It is not a trade recommendation.",
        "",
    ]
    if not ranked:
        lines.append("Nothing above zero. No hot event is forming in stored data.")
        return "\n".join(lines) + "\n"
    for i, entry in enumerate(ranked, 1):
        ev = entry["event_attention"]
        heat = entry["market_heat"]
        row = entry["market"]
        lines.append(f"{i}. **{entry['symbol']}** combined {entry['combined']:.1f}")
        if ev:
            lines.append(
                f"   events {ev['total']:.1f}/60: {ev['recent_events']} in window "
                f"(baseline {ev['baseline_events']}), velocity x{ev['velocity_ratio']}, "
                f"{ev['distinct_sources']} sources, newest {ev['newest_age_hours']}h ago"
            )
            lines.append(f"   latest: {ev['top_title']}")
        if heat and row:
            oi_delta = (
                f", OI {entry['oi_change_pct']:+.1%} since last snapshot"
                if "oi_change_pct" in entry
                else ""
            )
            lines.append(
                f"   market {heat['total']:.1f}/40: volume ${row['day_volume']:,.0f}, "
                f"turnover {row['turnover']:.2f}x OI, 24h {row['price_change_24h']:+.2%}, "
                f"funding {row['funding_annualized']:+.0%} ann.{oi_delta}"
            )
        for unknown in entry["unknowns"]:
            lines.append(f"   unknown: {unknown}")
    return "\n".join(lines) + "\n"
