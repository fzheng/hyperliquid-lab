from __future__ import annotations

import math
import statistics
from datetime import timedelta
from typing import Any

from .models import clamp, iso, utcnow
from .universe import CRYPTO_MAJORS

EQUITY_REGIME_SYMBOLS = ["QQQ", "SPY", "SMH", "TLT", "GLD"]


def _median(values: list[float], default: float = 0.0) -> float:
    return statistics.median(values) if values else default


def classify_regime(
    crypto_rows: list[dict],
    equity_moves: dict[str, float] | None = None,
) -> dict[str, Any]:
    equity_moves = equity_moves or {}
    majors = [row for row in crypto_rows if row["symbol"] in CRYPTO_MAJORS]
    major_change = (
        statistics.fmean(row["price_change_24h"] for row in majors) if majors else 0.0
    )
    breadth = (
        sum(row["price_change_24h"] > 0 for row in crypto_rows) / len(crypto_rows)
        if crypto_rows
        else 0.5
    )
    median_turnover = _median([row["turnover"] for row in crypto_rows])
    total_volume = sum(row["day_volume"] for row in crypto_rows)
    total_oi = sum(row["open_interest_notional"] for row in crypto_rows)
    aggregate_turnover = total_volume / total_oi if total_oi else 0.0
    funding_median = _median([row["funding_annualized"] for row in crypto_rows])
    extreme_funding_share = (
        sum(abs(row["funding_annualized"]) >= 0.5 for row in crypto_rows) / len(crypto_rows)
        if crypto_rows
        else 0.0
    )
    dispersion = (
        statistics.pstdev([row["price_change_24h"] for row in crypto_rows])
        if len(crypto_rows) > 1
        else 0.0
    )

    equity_risk = statistics.fmean(
        [equity_moves[symbol] for symbol in ("QQQ", "SPY", "SMH") if symbol in equity_moves]
    ) if any(symbol in equity_moves for symbol in ("QQQ", "SPY", "SMH")) else 0.0
    rates_pressure = -equity_moves.get("TLT", 0.0)  # TLT down = yields up

    risk_score = 0.0
    risk_score += 35 * clamp(major_change / 0.05, -1, 1)
    risk_score += 25 * clamp((breadth - 0.5) * 2, -1, 1)
    risk_score += 25 * clamp(equity_risk / 0.02, -1, 1)
    risk_score -= 15 * clamp(rates_pressure / 0.01, -1, 1)
    risk_score = max(-100.0, min(100.0, risk_score))

    liquidity_score = 100 * clamp(
        0.45 * clamp(math.log10(total_volume / 1e8) / 2 if total_volume > 0 else 0)
        + 0.35 * clamp(aggregate_turnover / 1.5)
        + 0.20 * clamp(median_turnover / 1.0)
    )
    trend_strength = clamp(
        0.6 * clamp(abs(major_change) / 0.06) + 0.4 * clamp(abs(breadth - 0.5) * 2)
    )
    crowding = clamp(extreme_funding_share / 0.25)

    if liquidity_score < 25:
        label = "liquidity_stress"
    elif risk_score >= 35 and crowding >= 0.7 and funding_median > 0.2:
        label = "euphoric_crowded"
    elif risk_score >= 30 and trend_strength >= 0.55:
        label = "risk_on_trend"
    elif risk_score >= 15:
        label = "risk_on_range"
    elif risk_score <= -30:
        label = "risk_off"
    elif risk_score <= -15:
        label = "defensive_range"
    else:
        label = "neutral_range"

    # Event trades need liquidity and follow-through, but extreme crowding
    # turns follow-through into trap risk.
    fit = clamp(
        0.15
        + 0.35 * (liquidity_score / 100)
        + 0.30 * trend_strength
        + 0.20 * clamp((risk_score + 50) / 100)
        - 0.25 * crowding
    )
    if label == "liquidity_stress":
        fit = min(fit, 0.2)
    if label == "risk_off":
        fit = min(fit, 0.45)

    if fit >= 0.7:
        size_multiplier = 1.0
        playbooks = ["event follow-through", "second-order discovery", "breakout reclaim"]
    elif fit >= 0.5:
        size_multiplier = 0.7
        playbooks = ["selective event tickets", "pullback reclaim", "fade crowded extremes"]
    elif fit >= 0.35:
        size_multiplier = 0.4
        playbooks = ["watchlist only", "small convex probes", "fade extremes at key levels"]
    else:
        size_multiplier = 0.0
        playbooks = ["no new event risk", "protect capital", "wait for liquidity/regime repair"]

    reasons = []
    reasons.append(f"crypto majors 24h {major_change:+.2%}, breadth {breadth:.0%} positive")
    reasons.append(
        f"aggregate turnover {aggregate_turnover:.2f}x OI, median turnover {median_turnover:.2f}x"
    )
    reasons.append(
        f"funding median {funding_median:+.1%} ann., extreme-funding share {extreme_funding_share:.0%}"
    )
    if equity_moves:
        reasons.append(
            "equity session "
            + ", ".join(f"{symbol} {move:+.2%}" for symbol, move in sorted(equity_moves.items()))
        )

    return {
        "label": label,
        "fit": round(fit, 4),
        "event_friendliness": round(fit * 100, 2),
        "risk_score": round(risk_score, 2),
        "liquidity_score": round(liquidity_score, 2),
        "trend_strength": round(trend_strength, 4),
        "crowding": round(crowding, 4),
        "size_multiplier": size_multiplier,
        "playbooks": playbooks,
        "metrics": {
            "crypto_majors_change_24h": round(major_change, 6),
            "crypto_breadth_positive": round(breadth, 4),
            "total_day_volume_usd": round(total_volume, 2),
            "total_oi_notional_usd": round(total_oi, 2),
            "aggregate_turnover": round(aggregate_turnover, 4),
            "median_turnover": round(median_turnover, 4),
            "funding_median_annualized": round(funding_median, 6),
            "extreme_funding_share": round(extreme_funding_share, 4),
            "return_dispersion": round(dispersion, 6),
            "equity_moves": {key: round(value, 6) for key, value in equity_moves.items()},
        },
        "reasons": reasons,
        "observed_at": iso(utcnow()),
        "caveat": (
            "Regime is a sizing/playbook filter, not a direction forecast. "
            "A hostile regime can still contain a valid short/fade ticket; "
            "a friendly regime does not make a bad ticket good."
        ),
    }


def fetch_equity_moves(symbols: list[str] | None = None, days: int = 7) -> dict[str, float]:
    from .prices import fetch_equity_bars

    moves: dict[str, float] = {}
    end = utcnow()
    for symbol in symbols or EQUITY_REGIME_SYMBOLS:
        bars, _provider = fetch_equity_bars(symbol, end - timedelta(days=days), end)
        if not bars:
            continue
        sessions: dict[str, list] = {}
        for bar in bars:
            sessions.setdefault(bar.timestamp[:10], []).append(bar)
        last_day = sorted(sessions)[-1]
        session = sessions[last_day]
        if session[0].close:
            moves[symbol] = session[-1].close / session[0].close - 1
    return moves


def render_regime(regime: dict[str, Any]) -> str:
    lines = [
        f"# Regime / liquidity: {regime['label']}",
        "",
        f"Event friendliness {regime['event_friendliness']:.1f}/100 · fit {regime['fit']:.2f} · "
        f"size multiplier {regime['size_multiplier']}x",
        f"Risk score {regime['risk_score']:+.1f} · liquidity {regime['liquidity_score']:.1f}/100 · "
        f"trend strength {regime['trend_strength']:.2f} · crowding {regime['crowding']:.2f}",
        "",
        "Playbooks: " + "; ".join(regime["playbooks"]),
        "",
        "Evidence:",
    ]
    lines.extend(f"- {reason}" for reason in regime["reasons"])
    lines.extend(["", f"Caveat: {regime['caveat']}"])
    return "\n".join(lines) + "\n"
