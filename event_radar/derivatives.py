from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from .attention import fetch_hyperliquid_contexts
from .models import Event, iso, utcnow

OKX = "https://www.okx.com/api/v5"


def _f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _get_json(url: str, timeout: int = 20) -> dict:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 event-radar/0.1", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def hyperliquid_basis_rows() -> list[dict[str, Any]]:
    rows = []
    for row in fetch_hyperliquid_contexts():
        mark = _f(row.get("mark_px"))
        oracle = _f(row.get("oracle_px"))
        basis_bps = (mark / oracle - 1) * 10_000 if mark and oracle else 0.0
        rows.append(
            {
                **row,
                "basis_bps": round(basis_bps, 2),
                "premium_bps": round(_f(row.get("premium")) * 10_000, 2),
            }
        )
    return rows


def parse_okx_liquidations(payload: dict, ct_val: float, ct_mult: float = 1.0) -> dict[str, Any]:
    details = []
    for group in payload.get("data") or []:
        details.extend(group.get("details") or [])
    long_notional = short_notional = 0.0
    long_count = short_count = 0
    largest = 0.0
    times = []
    for item in details:
        notional = _f(item.get("sz")) * ct_val * ct_mult * _f(item.get("bkPx"))
        largest = max(largest, notional)
        if item.get("posSide") == "long":
            long_notional += notional
            long_count += 1
        elif item.get("posSide") == "short":
            short_notional += notional
            short_count += 1
        if item.get("ts"):
            times.append(int(item["ts"]))
    total = long_notional + short_notional
    return {
        "count": len(details),
        "long_count": long_count,
        "short_count": short_count,
        "long_notional": round(long_notional, 2),
        "short_notional": round(short_notional, 2),
        "total_notional": round(total, 2),
        "long_share": round(long_notional / total, 4) if total else 0.0,
        "imbalance": round((long_notional - short_notional) / total, 4) if total else 0.0,
        "largest_notional": round(largest, 2),
        "window_start": iso(datetime.fromtimestamp(min(times) / 1000, timezone.utc))
        if times
        else "",
        "window_end": iso(datetime.fromtimestamp(max(times) / 1000, timezone.utc))
        if times
        else "",
    }


def fetch_okx_derivatives(symbol: str, liquidation_limit: int = 100) -> dict[str, Any]:
    symbol = symbol.upper()
    inst_id = f"{symbol}-USDT-SWAP"
    instrument = _get_json(f"{OKX}/public/instruments?instType=SWAP&instId={inst_id}")
    rows = instrument.get("data") or []
    if not rows:
        raise ValueError(f"OKX instrument not found: {inst_id}")
    meta = rows[0]
    ct_val = _f(meta.get("ctVal"), 1.0)
    ct_mult = _f(meta.get("ctMult"), 1.0)

    mark = (_get_json(f"{OKX}/public/mark-price?instType=SWAP&instId={inst_id}").get("data") or [{}])[0]
    index = (_get_json(f"{OKX}/market/index-tickers?instId={symbol}-USDT").get("data") or [{}])[0]
    funding = (_get_json(f"{OKX}/public/funding-rate?instId={inst_id}").get("data") or [{}])[0]
    oi = (
        _get_json(f"{OKX}/public/open-interest?instType=SWAP&instId={inst_id}").get("data")
        or [{}]
    )[0]
    params = urllib.parse.urlencode(
        {
            "instType": "SWAP",
            "state": "filled",
            "uly": f"{symbol}-USDT",
            "limit": str(max(1, min(liquidation_limit, 100))),
        }
    )
    liquidations = parse_okx_liquidations(
        _get_json(f"{OKX}/public/liquidation-orders?{params}"), ct_val, ct_mult
    )
    mark_px = _f(mark.get("markPx"))
    index_px = _f(index.get("idxPx"))
    funding_rate = _f(funding.get("fundingRate"))
    return {
        "symbol": symbol,
        "venue": "okx",
        "mark_px": mark_px,
        "index_px": index_px,
        "basis_bps": round((mark_px / index_px - 1) * 10_000, 2)
        if mark_px and index_px
        else 0.0,
        "funding_rate_8h": funding_rate,
        "funding_annualized": round(funding_rate * 3 * 365, 6),
        "premium_bps": round(_f(funding.get("premium")) * 10_000, 2),
        "open_interest_usd": _f(oi.get("oiUsd")),
        "liquidations": liquidations,
        "observed_at": iso(utcnow()),
    }


def analyze_derivatives(
    symbol: str,
    hyperliquid_row: dict | None = None,
    okx: dict | None = None,
) -> dict[str, Any]:
    basis_values = []
    if hyperliquid_row:
        basis_values.append(_f(hyperliquid_row.get("basis_bps")))
    if okx:
        basis_values.append(_f(okx.get("basis_bps")))
    basis_bps = sum(basis_values) / len(basis_values) if basis_values else 0.0
    liq = (okx or {}).get("liquidations") or {}
    total_liq = _f(liq.get("total_notional"))
    oi_usd = _f((okx or {}).get("open_interest_usd")) or _f(
        (hyperliquid_row or {}).get("open_interest_notional")
    )
    liq_oi_ratio = total_liq / oi_usd if oi_usd else 0.0
    imbalance = _f(liq.get("imbalance"))

    labels = []
    if basis_bps >= 30:
        labels.append("basis_premium_extreme")
    elif basis_bps <= -30:
        labels.append("basis_discount_extreme")
    elif abs(basis_bps) >= 10:
        labels.append("basis_stretched")
    if total_liq >= 1_000_000 and imbalance >= 0.5:
        labels.append("long_liquidation_cascade")
    elif total_liq >= 1_000_000 and imbalance <= -0.5:
        labels.append("short_liquidation_squeeze")
    elif total_liq >= 250_000:
        labels.append("liquidations_elevated")
    if not labels:
        labels.append("derivatives_calm")

    cascade_score = min(
        100.0,
        abs(basis_bps) * 1.2
        + min(50.0, total_liq / 100_000)
        + abs(imbalance) * 25
        + min(15.0, liq_oi_ratio * 1000),
    )
    return {
        "symbol": symbol.upper(),
        "labels": labels,
        "basis_bps": round(basis_bps, 2),
        "hyperliquid_basis_bps": (hyperliquid_row or {}).get("basis_bps"),
        "okx_basis_bps": (okx or {}).get("basis_bps"),
        "liquidation_total_notional": total_liq,
        "liquidation_imbalance": imbalance,
        "liquidation_oi_ratio": round(liq_oi_ratio, 6),
        "cascade_score": round(cascade_score, 1),
        "hyperliquid": hyperliquid_row,
        "okx": okx,
        "unknowns": [
            "OKX liquidation orders are one venue and a capped recent window, not market-wide liquidation clusters.",
            "Basis versus oracle/index can reflect venue dislocation, not spot-perp arbitrage alone.",
            "Liquidation notional shows forced flow already executed, not remaining liquidation levels.",
        ],
    }


def derivatives_event(result: dict[str, Any]) -> Event | None:
    if result["cascade_score"] < 45 and "derivatives_calm" in result["labels"]:
        return None
    direction = 0
    if "short_liquidation_squeeze" in result["labels"]:
        direction = 1
    elif "long_liquidation_cascade" in result["labels"]:
        direction = -1
    return Event(
        source="derivatives",
        source_type="derivatives",
        title=(
            f"{result['symbol']} derivatives {'/'.join(result['labels'])} "
            f"basis {result['basis_bps']:.1f}bp liq ${result['liquidation_total_notional']:,.0f}"
        ),
        url="https://www.okx.com/api/v5/public/liquidation-orders",
        published_at=iso(utcnow()),
        summary="Liquidation/basis forced-flow evidence; remaining liquidation levels unknown.",
        entities=[result["symbol"]],
        direction=direction,
        credibility=0.8,
        surprise=min(1.0, result["cascade_score"] / 100),
        priced_in=0.5,
        metadata=result,
    )


def render_derivatives(results: list[dict[str, Any]]) -> str:
    lines = ["# Liquidation / Basis", ""]
    for result in results:
        liq = ((result.get("okx") or {}).get("liquidations") or {})
        lines.extend(
            [
                f"## {result['symbol']} cascade {result['cascade_score']:.1f} "
                f"{', '.join(result['labels'])}",
                f"- basis avg {result['basis_bps']:.2f}bp "
                f"(HL {result['hyperliquid_basis_bps']}, OKX {result['okx_basis_bps']})",
                f"- OKX liquidations total ${result['liquidation_total_notional']:,.0f} "
                f"long ${liq.get('long_notional', 0):,.0f} / short ${liq.get('short_notional', 0):,.0f} "
                f"imbalance {result['liquidation_imbalance']:.2f} count {liq.get('count', 0)}",
                f"- liquidation/OI {result['liquidation_oi_ratio']:.4%}",
                "",
            ]
        )
    lines.append(
        "Note: one-venue recent liquidations and oracle/index basis are forced-flow evidence, "
        "not remaining liquidation levels or an opening recommendation."
    )
    return "\n".join(lines) + "\n"
