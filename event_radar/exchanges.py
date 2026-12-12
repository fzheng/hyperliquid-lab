from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .ingest import normalize_event
from .models import Event, clamp, iso, parse_dt, utcnow

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_UNIVERSE_STATE = PROJECT_ROOT / "data" / "hyperliquid_universe.json"

BINANCE_CATALOGS = {
    48: ("listing", "Binance listings"),
    161: ("delisting", "Binance delistings"),
}
OKX_TYPES = {
    "announcements-new-listings": ("listing", "OKX listings"),
    "announcements-delistings": ("delisting", "OKX delistings"),
}


def _get_json(url: str, params: dict | None = None, timeout: float = 20.0) -> dict:
    headers = {"User-Agent": "Mozilla/5.0 event-radar/0.1", "Accept": "application/json"}
    try:
        import requests

        response = requests.get(url, params=params, headers=headers, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except ImportError:
        import urllib.parse
        import urllib.request

        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))


def _symbols_from_title(title: str) -> list[str]:
    symbols = []
    for symbol in re.findall(r"\(([A-Z0-9]{2,12})\)", title):
        if symbol not in symbols:
            symbols.append(symbol)
    for symbol in re.findall(r"\b([A-Z0-9]{2,12})/(?:USD|USDT|USDC)\b", title):
        if symbol not in symbols:
            symbols.append(symbol)
    delist_match = re.search(r"\bdelist\s+([A-Z0-9, ]+?)(?:\s+on\s+|\s+spot|\s*$)", title, re.I)
    if delist_match:
        stop = {"SPOT", "TRADING", "PAIRS", "MARGIN", "LOANS", "AND"}
        for symbol in re.findall(r"\b[A-Z0-9]{2,12}\b", delist_match.group(1).upper()):
            if symbol not in stop and symbol not in symbols:
                symbols.append(symbol)
    return symbols


def _title_date(title: str):
    match = re.search(r"(20\d{2})-(\d{2})-(\d{2})", title)
    if not match:
        return None
    try:
        return datetime(
            int(match.group(1)), int(match.group(2)), int(match.group(3)),
            tzinfo=timezone.utc,
        )
    except ValueError:
        return None


def _announcement_event(
    exchange: str,
    kind: str,
    title: str,
    url: str,
    published_at: str,
    metadata: dict[str, Any],
) -> Event:
    symbols = _symbols_from_title(title)
    direction = 1 if kind == "listing" else -1 if kind == "delisting" else 0
    surprise = 0.72 if kind in {"listing", "delisting"} else 0.45
    if any(term in title.lower() for term in ("perpetual", "futures", "margin")):
        surprise = min(0.85, surprise + 0.08)
    event = Event(
        source=f"{exchange} announcements",
        source_type="exchange_announcement",
        title=title,
        body=f"{exchange} {kind} announcement. Verify effective time and trading pairs on the exchange page.",
        url=url,
        published_at=published_at,
        entities=symbols,
        tags=["exchange", kind],
        credibility=0.92,
        surprise=surprise,
        priced_in=0.35,
        direction=direction,
        metadata={**metadata, "exchange": exchange, "kind": kind, "symbols": symbols},
    )
    return normalize_event(event)


def parse_binance_articles(payload: dict, catalog_id: int) -> list[Event]:
    kind, _label = BINANCE_CATALOGS.get(catalog_id, ("announcement", "Binance"))
    articles = (payload.get("data") or {}).get("articles") or []
    events: list[Event] = []
    for article in articles:
        title = str(article.get("title") or "").strip()
        code = str(article.get("code") or "")
        if not title:
            continue
        url = (
            f"https://www.binance.com/en/support/announcement/{code}"
            if code
            else "https://www.binance.com/en/support/announcement"
        )
        # The catalog list endpoint does not return publishDate in the
        # observed payload.  First-observed time is preserved by the store;
        # article code in the URL keeps dedupe stable across polls.
        events.append(
            _announcement_event(
                "Binance",
                kind,
                title,
                url,
                iso(utcnow()),
                {"catalog_id": catalog_id, "article_id": article.get("id"), "code": code},
            )
        )
    return events


def fetch_binance_announcements(limit: int = 20) -> list[Event]:
    events: list[Event] = []
    for catalog_id in BINANCE_CATALOGS:
        payload = _get_json(
            "https://www.binance.com/bapi/composite/v1/public/cms/article/catalog/list/query",
            params={"catalogId": catalog_id, "pageNo": 1, "pageSize": limit},
        )
        events.extend(parse_binance_articles(payload, catalog_id))
    return events


def parse_okx_announcements(payload: dict, ann_type: str) -> list[Event]:
    kind, _label = OKX_TYPES.get(ann_type, ("announcement", "OKX"))
    details: list[dict] = []
    for group in payload.get("data") or []:
        details.extend(group.get("details") or [])
    events: list[Event] = []
    for item in details:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        published = iso(utcnow())
        p_time = item.get("pTime")
        if p_time:
            try:
                published = iso(
                    datetime.fromtimestamp(float(p_time) / 1000, tz=timezone.utc)
                )
            except (TypeError, ValueError, OSError):
                pass
        events.append(
            _announcement_event(
                "OKX",
                kind,
                title,
                str(item.get("url") or "https://www.okx.com/help"),
                published,
                {"ann_type": ann_type, "business_time": item.get("businessPTime")},
            )
        )
    return events


def fetch_okx_announcements(limit: int = 20) -> list[Event]:
    events: list[Event] = []
    for ann_type in OKX_TYPES:
        payload = _get_json(
            "https://www.okx.com/api/v5/support/announcements",
            params={"annType": ann_type},
        )
        events.extend(parse_okx_announcements(payload, ann_type)[:limit])
    return events


def fetch_exchange_announcements(
    limit: int = 20,
    days: int = 14,
    exchanges: set[str] | None = None,
) -> tuple[list[Event], list[dict]]:
    wanted = exchanges or {"binance", "okx"}
    events: list[Event] = []
    results: list[dict] = []
    cutoff = utcnow() - timedelta(days=days) if days > 0 else None
    fetchers = []
    if "binance" in wanted:
        fetchers.append(("Binance", fetch_binance_announcements))
    if "okx" in wanted:
        fetchers.append(("OKX", fetch_okx_announcements))
    for name, fetcher in fetchers:
        try:
            found = fetcher(limit)
            kept = []
            for event in found:
                if cutoff is not None and parse_dt(event.published_at) < cutoff:
                    continue
                # Binance catalog rows omit publishDate; a title effective
                # date far in the past usually means an old announcement.
                title_date = _title_date(event.title)
                if cutoff is not None and title_date is not None and title_date < cutoff:
                    continue
                kept.append(event)
            events.extend(kept)
            results.append(
                {"exchange": name, "status": "ok", "seen": len(found), "kept": len(kept)}
            )
        except Exception as exc:
            results.append(
                {"exchange": name, "status": f"error: {exc}", "seen": 0, "kept": 0}
            )
    events.sort(key=lambda event: event.published_at, reverse=True)
    return events, results


def hyperliquid_universe_events(
    state_path: str | Path | None = None,
    timeout: float = 20.0,
) -> tuple[list[Event], dict]:
    """Detect Hyperliquid perp universe additions/removals by snapshot diff.

    First run only writes the baseline and emits no events; otherwise every
    existing asset would look like a fresh listing.
    """
    path = Path(state_path) if state_path else DEFAULT_UNIVERSE_STATE
    try:
        from hyperliquid.info import Info
        from hyperliquid.utils import constants

        meta = Info(constants.MAINNET_API_URL, skip_ws=True).meta()
    except Exception:
        import urllib.request

        request = urllib.request.Request(
            "https://api.hyperliquid.xyz/info",
            data=json.dumps({"type": "meta"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "event-radar/0.1"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            meta = json.loads(response.read().decode("utf-8"))

    universe = {}
    for asset in meta.get("universe", []):
        name = str(asset.get("name") or "").upper()
        if name:
            universe[name] = {
                "sz_decimals": asset.get("szDecimals"),
                "max_leverage": asset.get("maxLeverage"),
                "is_delisted": bool(asset.get("isDelisted")),
            }

    previous: dict = {}
    if path.exists():
        try:
            previous = json.loads(path.read_text(encoding="utf-8")).get("universe", {})
        except Exception:
            previous = {}

    events: list[Event] = []
    if previous:
        now = iso(utcnow())
        for symbol in sorted(set(universe) - set(previous)):
            events.append(
                _announcement_event(
                    "Hyperliquid",
                    "listing",
                    f"Hyperliquid adds {symbol} perpetual",
                    "https://app.hyperliquid.xyz/trade",
                    now,
                    {"universe_diff": "added", **universe[symbol]},
                )
            )
        for symbol in sorted(set(previous) - set(universe)):
            events.append(
                _announcement_event(
                    "Hyperliquid",
                    "delisting",
                    f"Hyperliquid removes {symbol} perpetual",
                    "https://app.hyperliquid.xyz/trade",
                    now,
                    {"universe_diff": "removed", **previous[symbol]},
                )
            )
        for symbol in sorted(set(universe) & set(previous)):
            if universe[symbol]["is_delisted"] and not previous[symbol].get("is_delisted"):
                events.append(
                    _announcement_event(
                        "Hyperliquid",
                        "delisting",
                        f"Hyperliquid marks {symbol} perpetual delisted",
                        "https://app.hyperliquid.xyz/trade",
                        now,
                        {"universe_diff": "delisted_flag", **universe[symbol]},
                    )
                )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"observed_at": iso(utcnow()), "universe": universe},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return events, {
        "assets": len(universe),
        "baseline_created": not bool(previous),
        "changes": len(events),
        "state_path": str(path),
    }
