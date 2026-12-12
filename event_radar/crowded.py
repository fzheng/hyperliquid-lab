from __future__ import annotations

import math
from typing import Any

from .models import clamp


def _label(score: float, side: str) -> str:
    if score >= 70:
        return f"crowded_{side}"
    if score >= 45:
        return f"{side}_leaning"
    return "not_crowded"


def analyze_crypto(row: dict) -> dict[str, Any]:
    funding = row["funding_annualized"]
    turnover = row["turnover"]
    move = row["price_change_24h"]
    funding_pressure = clamp(abs(funding) / 1.0)
    turnover_pressure = clamp(turnover / 3.0)
    move_pressure = clamp(abs(move) / 0.20)
    score = 100 * clamp(
        0.50 * funding_pressure + 0.30 * turnover_pressure + 0.20 * move_pressure
    )
    if funding > 0.11:
        side = "long"
    elif funding < -0.11:
        side = "short"
    else:
        side = "neutral"
    fuel = score if side != "neutral" else score * 0.4
    trap = score if (
        (side == "long" and move > 0.10) or (side == "short" and move < -0.10)
    ) else score * 0.55
    playbook = {
        "long": "longs pay funding; fade only at key level with invalidation, or wait for flush",
        "short": "shorts pay funding; squeeze fuel if price reclaims, do not chase downside late",
        "neutral": "no funding crowding; forced flow must come from event/liquidation levels",
    }[side]
    return {
        "symbol": row["symbol"],
        "asset_type": "crypto",
        "crowded_score": round(score, 2),
        "side": side,
        "label": _label(score, side) if side != "neutral" else "not_crowded",
        "fuel_score": round(fuel, 2),
        "trap_score": round(trap, 2),
        "forced_flow": playbook,
        "evidence": [
            f"funding {funding:+.0%} ann.",
            f"turnover {turnover:.2f}x OI",
            f"24h {move:+.2%}",
            f"day volume ${row['day_volume']:,.0f}",
        ],
        "unknowns": ["liquidation clusters and spot/perp basis not connected yet"],
    }


def analyze_equity(
    symbol: str,
    market_row: dict | None,
    snapshots: dict[str, dict],
) -> dict[str, Any]:
    options = (snapshots.get("options") or {}).get("summary") or {}
    short_interest = (snapshots.get("short_interest") or {}).get("summary") or {}
    finra = (snapshots.get("finra_short_volume") or {}).get("summary") or {}

    pc_volume = options.get("put_call_volume_ratio")
    pc_oi = options.get("put_call_oi_ratio")
    call_premium = options.get("call_premium_proxy") or 0.0
    put_premium = options.get("put_premium_proxy") or 0.0
    premium_skew = (
        (call_premium - put_premium) / (call_premium + put_premium)
        if call_premium + put_premium
        else 0.0
    )
    days_to_cover = short_interest.get("days_to_cover_computed") or 0.0
    short_change_pct = short_interest.get("change_pct") or 0.0
    finra_ratio = finra.get("short_volume_ratio") or 0.0
    volume_ratio = (market_row or {}).get("volume_ratio") or 0.0
    move = (market_row or {}).get("price_change_24h") or 0.0

    options_pressure = clamp(abs(premium_skew) / 0.8)
    short_pressure = clamp(days_to_cover / 5.0)
    volume_pressure = clamp(
        math.log2(volume_ratio) / 2.0 if volume_ratio > 1 else 0.0
    )
    move_pressure = clamp(abs(move) / 0.10)
    score = 100 * clamp(
        0.35 * options_pressure
        + 0.25 * short_pressure
        + 0.20 * volume_pressure
        + 0.20 * move_pressure
    )

    # Premium skew alone cannot prove buyer intent; label it as pressure,
    # not positioning fact.  Short interest is the cleaner forced-cover fuel.
    if days_to_cover >= 3 and move > 0:
        side = "short"
        label = "short_squeeze_fuel"
        forced = "shorts may be forced to cover into strength; fuel, not proof of squeeze"
    elif premium_skew >= 0.5 and move > 0.05:
        side = "long"
        label = "call_pressure_trap_watch"
        forced = "call premium pressure after a move; dealer hedge direction unknown"
    elif premium_skew <= -0.5 and move < -0.05:
        side = "short"
        label = "put_pressure_trap_watch"
        forced = "put premium pressure after a drop; hedge vs directional intent unknown"
    elif days_to_cover >= 3:
        side = "short"
        label = "crowded_short"
        forced = "high days-to-cover; upside catalyst can force covering"
    else:
        side = "long" if premium_skew > 0.2 else "short" if premium_skew < -0.2 else "neutral"
        label = _label(score, side) if side != "neutral" else "not_crowded"
        forced = "no clear forced-flow fuel from available snapshots"

    evidence = []
    if pc_volume is not None:
        evidence.append(f"P/C volume {pc_volume:.2f}, P/C OI {pc_oi:.2f}" if pc_oi else f"P/C volume {pc_volume:.2f}")
    if call_premium or put_premium:
        evidence.append(
            f"premium proxy call ${call_premium:,.0f} vs put ${put_premium:,.0f} (skew {premium_skew:+.2f})"
        )
    if days_to_cover:
        evidence.append(f"short days-to-cover {days_to_cover:.2f}, SI change {short_change_pct:+.2f}%")
    if finra_ratio:
        evidence.append(f"FINRA short-volume ratio {finra_ratio:.1%}")
    if market_row:
        evidence.append(
            f"session move {move:+.2%}, volume ratio {volume_ratio:.2f}x"
        )
    unknowns = [
        "option buyer/seller and open/close intent unknown",
        "FINRA short volume includes market-making/hedging",
    ]
    if not snapshots:
        unknowns.append("no positioning snapshot; run positioning <symbol> first")
    return {
        "symbol": symbol,
        "asset_type": "equity",
        "crowded_score": round(score, 2),
        "side": side,
        "label": label,
        "fuel_score": round(score if "fuel" in label or "crowded" in label else score * 0.6, 2),
        "trap_score": round(score if "trap" in label else score * 0.5, 2),
        "forced_flow": forced,
        "evidence": evidence or ["no positioning evidence"],
        "unknowns": unknowns,
    }


def rank_crowded(rows: list[dict], limit: int = 20) -> list[dict]:
    return sorted(rows, key=lambda row: row["crowded_score"], reverse=True)[:limit]


def render_crowded(rows: list[dict]) -> str:
    lines = [
        "# Crowded / forced-flow radar",
        "",
        "Crowding is fuel or trap depending on trigger and price location. "
        "It is not a direction forecast.",
        "",
    ]
    if not rows:
        lines.append("No crowded names found in available data.")
        return "\n".join(lines) + "\n"
    for index, row in enumerate(rows, 1):
        lines.append(
            f"{index}. **{row['symbol']}** {row['label']} · crowded {row['crowded_score']:.1f} · "
            f"fuel {row['fuel_score']:.1f} · trap {row['trap_score']:.1f}"
        )
        lines.append(f"   forced flow: {row['forced_flow']}")
        lines.append("   evidence: " + "; ".join(row["evidence"]))
        lines.append("   unknowns: " + "; ".join(row["unknowns"]))
    return "\n".join(lines) + "\n"
