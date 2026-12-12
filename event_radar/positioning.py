from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .earnings import NASDAQ_HEADERS
from .ingest import normalize_event
from .models import Event, iso, utcnow

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _num(value) -> float:
    if value in (None, "", "--", "-"):
        return 0.0
    try:
        return float(str(value).replace(",", "").replace("$", "").replace("%", ""))
    except ValueError:
        return 0.0


def _get_json(url: str, timeout: float = 30.0):
    headers = dict(NASDAQ_HEADERS)
    headers["Referer"] = "https://www.nasdaq.com/market-activity/stocks"
    try:
        import requests

        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except ImportError:
        import json
        import urllib.request

        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))


def parse_nasdaq_option_chain(payload: dict, symbol: str, max_expiries: int = 6) -> dict[str, Any]:
    data = payload.get("data") or {}
    rows = ((data.get("table") or {}).get("rows")) or []
    contracts: list[dict[str, Any]] = []
    current_expiry = ""
    expiries: list[str] = []
    for row in rows:
        if row.get("expirygroup"):
            current_expiry = str(row["expirygroup"])
            if current_expiry not in expiries:
                expiries.append(current_expiry)
            continue
        if not row.get("strike") or not current_expiry:
            continue
        if expiries.index(current_expiry) >= max_expiries:
            continue
        strike = _num(row.get("strike"))
        for side, prefix in (("call", "c"), ("put", "p")):
            volume = int(_num(row.get(f"{prefix}_Volume")))
            open_interest = int(_num(row.get(f"{prefix}_Openinterest")))
            bid = _num(row.get(f"{prefix}_Bid"))
            ask = _num(row.get(f"{prefix}_Ask"))
            last = _num(row.get(f"{prefix}_Last"))
            mid = (bid + ask) / 2 if bid > 0 and ask > 0 else last
            contracts.append(
                {
                    "expiry": current_expiry,
                    "strike": strike,
                    "side": side,
                    "volume": volume,
                    "open_interest": open_interest,
                    "bid": bid,
                    "ask": ask,
                    "last": last,
                    "mid": round(mid, 4),
                    "premium_proxy": round(volume * mid * 100, 2),
                    "volume_oi_ratio": round(volume / open_interest, 4)
                    if open_interest
                    else None,
                }
            )

    calls = [item for item in contracts if item["side"] == "call"]
    puts = [item for item in contracts if item["side"] == "put"]

    def total(items, key):
        return sum(item[key] for item in items)

    call_volume, put_volume = total(calls, "volume"), total(puts, "volume")
    call_oi, put_oi = total(calls, "open_interest"), total(puts, "open_interest")
    by_expiry = []
    for expiry in expiries[:max_expiries]:
        items = [item for item in contracts if item["expiry"] == expiry]
        expiry_calls = [item for item in items if item["side"] == "call"]
        expiry_puts = [item for item in items if item["side"] == "put"]
        by_expiry.append(
            {
                "expiry": expiry,
                "call_volume": total(expiry_calls, "volume"),
                "put_volume": total(expiry_puts, "volume"),
                "call_open_interest": total(expiry_calls, "open_interest"),
                "put_open_interest": total(expiry_puts, "open_interest"),
                "call_premium_proxy": round(total(expiry_calls, "premium_proxy"), 2),
                "put_premium_proxy": round(total(expiry_puts, "premium_proxy"), 2),
            }
        )

    observed = iso(utcnow())
    return {
        "id": hashlib.sha256(f"{symbol}|options|{observed}".encode()).hexdigest()[:20],
        "symbol": symbol.upper(),
        "kind": "options",
        "observed_at": observed,
        "source": "Nasdaq option chain (unofficial)",
        "last_trade": data.get("lastTrade"),
        "expiries": expiries[:max_expiries],
        "contracts": contracts,
        "summary": {
            "call_volume": call_volume,
            "put_volume": put_volume,
            "put_call_volume_ratio": round(put_volume / call_volume, 4) if call_volume else None,
            "call_open_interest": call_oi,
            "put_open_interest": put_oi,
            "put_call_oi_ratio": round(put_oi / call_oi, 4) if call_oi else None,
            "call_premium_proxy": round(total(calls, "premium_proxy"), 2),
            "put_premium_proxy": round(total(puts, "premium_proxy"), 2),
            "by_expiry": by_expiry,
            "top_volume": sorted(contracts, key=lambda item: item["volume"], reverse=True)[:15],
            "top_open_interest": sorted(
                contracts, key=lambda item: item["open_interest"], reverse=True
            )[:15],
            "unusual_volume_oi": sorted(
                [
                    item
                    for item in contracts
                    if item["volume"] >= 500
                    and item["volume_oi_ratio"] is not None
                    and item["volume_oi_ratio"] >= 2
                ],
                key=lambda item: item["volume_oi_ratio"],
                reverse=True,
            )[:15],
        },
        "caveat": (
            "Chain volume/OI and premium proxy do not identify buyer/seller, "
            "opening/closing, or hedge intent. OI is prior-session positioning."
        ),
    }


def fetch_options_snapshot(symbol: str, max_expiries: int = 6) -> dict[str, Any]:
    payload = _get_json(
        f"https://api.nasdaq.com/api/quote/{symbol.upper()}/option-chain"
        "?assetclass=stocks&limit=9999"
    )
    return parse_nasdaq_option_chain(payload, symbol, max_expiries=max_expiries)


def diff_options_snapshots(current: dict, previous: dict | None) -> list[dict[str, Any]]:
    if not previous:
        return []
    old = {
        (item["expiry"], item["strike"], item["side"]): item
        for item in previous.get("contracts", [])
    }
    changes = []
    for item in current.get("contracts", []):
        key = (item["expiry"], item["strike"], item["side"])
        prior = old.get(key)
        if not prior:
            continue
        oi_change = item["open_interest"] - prior["open_interest"]
        volume_change = item["volume"] - prior["volume"]
        if oi_change or volume_change:
            changes.append(
                {
                    **item,
                    "open_interest_change": oi_change,
                    "volume_change": volume_change,
                }
            )
    return sorted(
        changes,
        key=lambda item: (abs(item["open_interest_change"]), abs(item["volume_change"])),
        reverse=True,
    )[:20]


def parse_nasdaq_short_interest(payload: dict, symbol: str) -> dict[str, Any]:
    rows = (((payload.get("data") or {}).get("shortInterestTable") or {}).get("rows")) or []
    parsed = []
    for row in rows:
        parsed.append(
            {
                "settlement_date": row.get("settlementDate"),
                "short_interest": int(_num(row.get("interest"))),
                "avg_daily_share_volume": int(_num(row.get("avgDailyShareVolume"))),
                "days_to_cover_reported": row.get("daysToCover"),
            }
        )
    latest = parsed[0] if parsed else {}
    prior = parsed[1] if len(parsed) > 1 else {}
    change = (
        latest.get("short_interest", 0) - prior.get("short_interest", 0)
        if latest and prior
        else None
    )
    observed = iso(utcnow())
    return {
        "id": hashlib.sha256(f"{symbol}|short_interest|{observed}".encode()).hexdigest()[:20],
        "symbol": symbol.upper(),
        "kind": "short_interest",
        "observed_at": observed,
        "source": "Nasdaq short interest (unofficial)",
        "rows": parsed,
        "summary": {
            "latest": latest,
            "change_vs_prior": change,
            "change_pct": round(change / prior["short_interest"] * 100, 4)
            if change is not None and prior.get("short_interest")
            else None,
            "days_to_cover_computed": round(
                latest["short_interest"] / latest["avg_daily_share_volume"], 4
            )
            if latest.get("avg_daily_share_volume")
            else None,
        },
        "caveat": "Short interest is biweekly settlement data, not real-time borrow or short flow.",
    }


def fetch_short_interest(symbol: str) -> dict[str, Any]:
    payload = _get_json(
        f"https://api.nasdaq.com/api/quote/{symbol.upper()}/short-interest?assetClass=stocks"
    )
    return parse_nasdaq_short_interest(payload, symbol)


def parse_finra_short_volume(text: str, symbol: str, trade_date: date) -> dict[str, Any] | None:
    for line in text.splitlines()[1:]:
        parts = line.strip().split("|")
        if len(parts) < 5 or parts[1].upper() != symbol.upper():
            continue
        short_volume = _num(parts[2])
        exempt = _num(parts[3])
        total_volume = _num(parts[4])
        observed = iso(utcnow())
        return {
            "id": hashlib.sha256(
                f"{symbol}|finra_short_volume|{trade_date}|{observed}".encode()
            ).hexdigest()[:20],
            "symbol": symbol.upper(),
            "kind": "finra_short_volume",
            "observed_at": observed,
            "source": "FINRA Reg SHO daily short volume",
            "trade_date": trade_date.isoformat(),
            "summary": {
                "short_volume": short_volume,
                "short_exempt_volume": exempt,
                "total_volume": total_volume,
                "short_volume_ratio": round(short_volume / total_volume, 4)
                if total_volume
                else None,
            },
            "caveat": (
                "Daily short volume includes market-making/hedging and is not "
                "short interest or directional bearish flow by itself."
            ),
        }
    return None


def fetch_finra_short_volume(
    symbol: str, trade_date: date | None = None, lookback_days: int = 7
) -> dict[str, Any]:
    headers = {"User-Agent": "Mozilla/5.0 event-radar/0.1"}
    start = trade_date or date.today()
    errors = []
    for offset in range(lookback_days + 1):
        day = start - timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        cache = PROJECT_ROOT / "data" / "finra" / f"CNMSshvol{day:%Y%m%d}.txt"
        if cache.exists():
            text = cache.read_text(encoding="utf-8", errors="replace")
        else:
            url = f"https://cdn.finra.org/equity/regsho/daily/CNMSshvol{day:%Y%m%d}.txt"
            try:
                import requests

                response = requests.get(url, headers=headers, timeout=30)
                response.raise_for_status()
                text = response.text
            except Exception as exc:
                errors.append(f"{day}: {exc}")
                continue
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(text, encoding="utf-8")
        parsed = parse_finra_short_volume(text, symbol, day)
        if parsed:
            return parsed
        errors.append(f"{day}: symbol not found")
    raise ValueError(f"FINRA short volume unavailable for {symbol}: {'; '.join(errors)}")


def positioning_event(snapshot: dict, changes: list[dict] | None = None) -> Event | None:
    symbol = snapshot["symbol"]
    summary = snapshot.get("summary") or {}
    if snapshot["kind"] == "options":
        unusual = [
            item
            for item in summary.get("unusual_volume_oi") or []
            if item["open_interest"] >= 100 and item["premium_proxy"] >= 100_000
        ]
        if not unusual:
            return None
        top = max(unusual, key=lambda item: item["premium_proxy"])
        title = (
            f"{symbol} unusual options volume/OI: {top['expiry']} "
            f"{top['strike']:g}{top['side'][0].upper()} volume {top['volume']} "
            f"vs OI {top['open_interest']}"
        )
        direction = 1 if top["side"] == "call" else -1
        surprise = min(0.85, 0.45 + min(top["volume_oi_ratio"], 10) / 25)
    elif snapshot["kind"] == "finra_short_volume":
        ratio = summary.get("short_volume_ratio")
        if ratio is None or ratio < 0.65:
            return None
        title = f"{symbol} FINRA short-volume ratio {ratio:.1%} on {snapshot['trade_date']}"
        direction = -1
        surprise = min(0.75, 0.35 + ratio / 2)
    else:
        return None
    event = Event(
        source=snapshot["source"],
        source_type="positioning",
        title=title,
        body=snapshot.get("caveat", ""),
        published_at=snapshot["observed_at"],
        entities=[symbol],
        tags=["positioning", snapshot["kind"]],
        credibility=0.8,
        surprise=surprise,
        priced_in=0.45,
        positioning=0.7,
        direction=direction,
        metadata={"snapshot_id": snapshot["id"], "summary": summary, "changes": changes or []},
    )
    return normalize_event(event)


def render_positioning(snapshot: dict, changes: list[dict] | None = None) -> str:
    symbol = snapshot["symbol"]
    summary = snapshot.get("summary") or {}
    lines = [f"{symbol} {snapshot['kind']} · {snapshot['source']} · {snapshot['observed_at']}"]
    if snapshot["kind"] == "options":
        lines.append(f"Last trade: {snapshot.get('last_trade')}")
        lines.append(
            f"Call volume {summary['call_volume']} · Put volume {summary['put_volume']} · "
            f"P/C volume {summary['put_call_volume_ratio']}"
        )
        lines.append(
            f"Call OI {summary['call_open_interest']} · Put OI {summary['put_open_interest']} · "
            f"P/C OI {summary['put_call_oi_ratio']}"
        )
        lines.append(
            f"Premium proxy call ${summary['call_premium_proxy']:,.0f} · "
            f"put ${summary['put_premium_proxy']:,.0f} (not buyer/seller flow)"
        )
        lines.append("By expiry:")
        for item in summary["by_expiry"]:
            lines.append(
                f"  {item['expiry']}: C vol {item['call_volume']} OI {item['call_open_interest']} · "
                f"P vol {item['put_volume']} OI {item['put_open_interest']}"
            )
        lines.append("Top volume contracts:")
        for item in summary["top_volume"][:10]:
            lines.append(
                f"  {item['expiry']} {item['strike']:g}{item['side'][0].upper()} "
                f"vol {item['volume']} OI {item['open_interest']} "
                f"vol/OI {item['volume_oi_ratio']} premium proxy ${item['premium_proxy']:,.0f}"
            )
        if changes:
            lines.append("Largest changes vs previous snapshot:")
            for item in changes[:10]:
                lines.append(
                    f"  {item['expiry']} {item['strike']:g}{item['side'][0].upper()} "
                    f"OI {item['open_interest_change']:+d} volume {item['volume_change']:+d}"
                )
    elif snapshot["kind"] == "short_interest":
        latest = summary.get("latest") or {}
        lines.append(
            f"Latest {latest.get('settlement_date')}: short interest "
            f"{latest.get('short_interest')} · avg daily volume "
            f"{latest.get('avg_daily_share_volume')} · days to cover "
            f"{summary.get('days_to_cover_computed')}"
        )
        lines.append(
            f"Change vs prior {summary.get('change_vs_prior')} "
            f"({summary.get('change_pct')}%)"
        )
    elif snapshot["kind"] == "finra_short_volume":
        lines.append(
            f"Trade date {snapshot['trade_date']}: short volume "
            f"{summary['short_volume']:,.0f} / total {summary['total_volume']:,.0f} "
            f"= {summary['short_volume_ratio']:.2%}"
        )
    lines.append(f"Caveat: {snapshot.get('caveat', '')}")
    return "\n".join(lines)
