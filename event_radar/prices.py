from __future__ import annotations

import csv
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from .models import iso
from .reactions import PriceBar, load_bars_csv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CRYPTO_SYMBOLS = {
    "BTC", "ETH", "SOL", "HYPE", "DOGE", "XRP", "ADA", "AVAX", "LINK",
    "SUI", "NEAR", "ARB", "OP", "INJ", "TIA", "SEI", "WIF", "PEPE",
}


def _get_json(url: str, params: dict | None = None, headers: dict | None = None, timeout: float = 20.0):
    request_headers = {"User-Agent": "Mozilla/5.0 event-radar/0.1", "Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    try:
        import requests

        response = requests.get(url, params=params, headers=request_headers, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except ImportError:
        import json
        import urllib.parse
        import urllib.request

        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers=request_headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))


def parse_yahoo_chart(payload: dict) -> list[PriceBar]:
    result = ((payload.get("chart") or {}).get("result") or [None])[0]
    if not result:
        error = (payload.get("chart") or {}).get("error")
        raise ValueError(f"Yahoo chart returned no result: {error}")
    timestamps = result.get("timestamp") or []
    quote_data = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    bars: list[PriceBar] = []
    for index, stamp in enumerate(timestamps):
        def value(key):
            series = quote_data.get(key) or []
            return series[index] if index < len(series) else None

        close = value("close")
        if close is None:
            continue
        bars.append(
            PriceBar(
                timestamp=iso(datetime.fromtimestamp(float(stamp), tz=timezone.utc)),
                open=float(value("open") or close),
                high=float(value("high") or close),
                low=float(value("low") or close),
                close=float(close),
                volume=float(value("volume") or 0),
            )
        )
    unique = {bar.timestamp: bar for bar in bars}
    return [unique[key] for key in sorted(unique)]


def fetch_yahoo_bars(
    symbol: str,
    start: datetime,
    end: datetime,
    interval: str = "1m",
    prepost: bool = True,
    timeout: float = 20.0,
) -> list[PriceBar]:
    """Yahoo chart JSON. Unofficial/keyless; 1m history is limited.

    Requests are chunked to at most seven days because Yahoo commonly
    rejects or truncates longer 1-minute windows.
    """
    symbol = symbol.upper()
    bars: list[PriceBar] = []
    cursor = start
    while cursor < end:
        chunk_end = min(end, cursor + timedelta(days=7))
        payload = _get_json(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol)}",
            params={
                "interval": interval,
                "period1": int(cursor.timestamp()),
                "period2": int(chunk_end.timestamp()),
                "includePrePost": str(prepost).lower(),
                "events": "div,splits",
            },
            timeout=timeout,
        )
        bars.extend(parse_yahoo_chart(payload))
        cursor = chunk_end
    unique = {bar.timestamp: bar for bar in bars if start <= bar.dt <= end}
    return [unique[key] for key in sorted(unique)]


def parse_alpaca_bars(payload: dict, symbol: str) -> list[PriceBar]:
    rows = (payload.get("bars") or {}).get(symbol.upper()) or []
    return [
        PriceBar(
            timestamp=iso(datetime.fromisoformat(row["t"].replace("Z", "+00:00"))),
            open=float(row["o"]),
            high=float(row["h"]),
            low=float(row["l"]),
            close=float(row["c"]),
            volume=float(row.get("v") or 0),
        )
        for row in rows
    ]


def fetch_alpaca_bars(
    symbol: str,
    start: datetime,
    end: datetime,
    feed: str = "iex",
    timeout: float = 20.0,
) -> list[PriceBar]:
    key = os.environ.get("ALPACA_API_KEY_ID") or os.environ.get("APCA_API_KEY_ID")
    secret = os.environ.get("ALPACA_API_SECRET_KEY") or os.environ.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        raise ValueError(
            "Alpaca requires ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY in local .env"
        )
    symbol = symbol.upper()
    bars: list[PriceBar] = []
    page_token = None
    while True:
        params = {
            "symbols": symbol,
            "timeframe": "1Min",
            "start": iso(start),
            "end": iso(end),
            "limit": 10000,
            "adjustment": "raw",
            "feed": feed,
        }
        if page_token:
            params["page_token"] = page_token
        payload = _get_json(
            "https://data.alpaca.markets/v2/stocks/bars",
            params=params,
            headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
            timeout=timeout,
        )
        bars.extend(parse_alpaca_bars(payload, symbol))
        page_token = payload.get("next_page_token")
        if not page_token:
            break
    unique = {bar.timestamp: bar for bar in bars}
    return [unique[key] for key in sorted(unique)]


def parse_polygon_bars(payload: dict) -> list[PriceBar]:
    return [
        PriceBar(
            timestamp=iso(datetime.fromtimestamp(float(row["t"]) / 1000, tz=timezone.utc)),
            open=float(row["o"]),
            high=float(row["h"]),
            low=float(row["l"]),
            close=float(row["c"]),
            volume=float(row.get("v") or 0),
        )
        for row in payload.get("results") or []
    ]


def fetch_polygon_bars(
    symbol: str,
    start: datetime,
    end: datetime,
    timeout: float = 20.0,
) -> list[PriceBar]:
    key = os.environ.get("POLYGON_API_KEY")
    if not key:
        raise ValueError("Polygon requires POLYGON_API_KEY in local .env")
    payload = _get_json(
        "https://api.polygon.io/v2/aggs/ticker/"
        f"{quote(symbol.upper())}/range/1/minute/"
        f"{int(start.timestamp() * 1000)}/{int(end.timestamp() * 1000)}",
        params={"adjusted": "true", "sort": "asc", "limit": 50000, "apiKey": key},
        timeout=timeout,
    )
    return parse_polygon_bars(payload)


def available_equity_provider() -> str:
    if os.environ.get("ALPACA_API_KEY_ID") and os.environ.get("ALPACA_API_SECRET_KEY"):
        return "alpaca"
    if os.environ.get("POLYGON_API_KEY"):
        return "polygon"
    return "yahoo"


def fetch_equity_bars(
    symbol: str,
    start: datetime,
    end: datetime,
    provider: str = "auto",
    feed: str = "iex",
) -> tuple[list[PriceBar], str]:
    chosen = available_equity_provider() if provider == "auto" else provider.lower()
    if chosen == "yahoo":
        return fetch_yahoo_bars(symbol, start, end), "Yahoo Finance 1m chart (unofficial)"
    if chosen == "alpaca":
        return fetch_alpaca_bars(symbol, start, end, feed=feed), f"Alpaca 1m bars ({feed})"
    if chosen == "polygon":
        return fetch_polygon_bars(symbol, start, end), "Polygon 1m aggregates"
    raise ValueError(f"unknown equity provider: {provider}")


def cache_bars_csv(symbol: str, bars: list[PriceBar], out: str | Path | None = None) -> Path:
    path = Path(out) if out else PROJECT_ROOT / "data" / "prices" / f"{symbol.upper()}_1m.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    merged: dict[str, PriceBar] = {}
    if path.exists():
        for bar in load_bars_csv(path):
            merged[bar.timestamp] = bar
    for bar in bars:
        merged[bar.timestamp] = bar
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for key in sorted(merged):
            bar = merged[key]
            writer.writerow([bar.timestamp, bar.open, bar.high, bar.low, bar.close, bar.volume])
    return path
