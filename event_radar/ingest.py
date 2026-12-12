from __future__ import annotations

import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import timezone
from pathlib import Path

from .entities import liquidity_for, match_entities
from .models import Event, clamp, iso, parse_dt, utcnow
from .scoring import infer_direction, infer_tags
from .store import EventStore


@dataclass
class Source:
    name: str
    url: str
    source_type: str = "rss"
    credibility: float = 0.6
    enabled: bool = True
    note: str = ""
    limit: int | None = None


def default_sources() -> list[Source]:
    path = Path(__file__).with_name("default_sources.json")
    return [Source(**item) for item in json.loads(path.read_text(encoding="utf-8"))]


def load_sources(path: str | Path | None) -> list[Source]:
    if not path:
        return default_sources()
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [Source(**item) for item in data]


def _strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def _child_text(node: ET.Element, names: tuple[str, ...]) -> str:
    for child in list(node):
        local = child.tag.rsplit("}", 1)[-1].lower()
        if local in names:
            if local == "link" and child.attrib.get("href"):
                return child.attrib["href"].strip()
            return _strip_html("".join(child.itertext()))
    return ""


def normalize_event(event: Event) -> Event:
    text = f"{event.title} {event.body}"
    if not event.entities and not event.metadata.get("entities_locked"):
        event.entities = match_entities(text)
    lower = text.lower()
    # The publisher is not automatically the tradable subject.  A routine Fed
    # bank-application approval is not a rates event merely because the Fed
    # published it.
    if event.source.startswith("Federal Reserve"):
        monetary_terms = (
            "fomc", "federal open market committee", "monetary policy",
            "federal funds", "interest rate", "powell", "discount rate",
            "balance sheet", "quantitative",
        )
        if not any(term in lower for term in monetary_terms):
            event.entities = [entity for entity in event.entities if entity != "FED"]
    routine_terms = (
        "approval of application", "approval of two applications",
        "enforcement actions with former employee", "announces approval of application",
    )
    if any(term in lower for term in routine_terms):
        event.tags = sorted(set(event.tags + ["routine"]))
        event.surprise = 0.05
        event.priced_in = max(event.priced_in, 0.85)
        event.direction = 0
    event.tags = infer_tags(event)
    if event.direction == 0 and "routine" not in event.tags:
        event.direction = infer_direction(event)
    if event.liquidity is None:
        event.liquidity = liquidity_for(event.entities)
    return event


def parse_feed(xml_text: str, source: Source, limit: int = 40) -> list[Event]:
    root = ET.fromstring(xml_text)
    items: list[ET.Element] = []
    for node in root.iter():
        local = node.tag.rsplit("}", 1)[-1].lower()
        if local in {"item", "entry"}:
            items.append(node)
    events: list[Event] = []
    for item in items[:limit]:
        title = _child_text(item, ("title",))
        if not title:
            continue
        body = _child_text(item, ("description", "summary", "content"))
        url = _child_text(item, ("link", "guid", "id"))
        published = _child_text(item, ("pubdate", "published", "updated", "date")) or iso(utcnow())
        surprise = 0.42
        direction = 0
        priced_in = 0.45
        entities: list[str] = []
        metadata: dict = {"feed_url": source.url}
        if source.source_type == "news_rss":
            # Headlines are attention flow, not primary evidence.  Match
            # entities from the title only, start from low surprise unless
            # market-moving keywords are present, and assume more is priced in.
            from .newsflow import keyword_signals

            surprise, direction, hits = keyword_signals(title)
            surprise = clamp(surprise - 0.18, 0.05, 0.9)
            priced_in = 0.65
            if not hits:
                surprise = min(surprise, 0.12)
                priced_in = 0.8
            entities = match_entities(title)
            metadata.update(
                {"entities_locked": True, "keyword_hits": hits, "headline_only": True}
            )
            lower_title = title.lower()
            if any(
                term in lower_title
                for term in ("stocks that", "things to know", "what to watch", "here's what")
            ):
                surprise = min(surprise, 0.18)
                priced_in = 0.8
        event = Event(
            source=source.name,
            source_type=source.source_type,
            title=title,
            body=body,
            url=url,
            published_at=published,
            entities=entities,
            credibility=source.credibility,
            surprise=surprise,
            priced_in=priced_in,
            direction=direction,
            metadata=metadata,
        )
        events.append(normalize_event(event))
    return events


def fetch_text(url: str, timeout: float = 15.0) -> str:
    user_agent = os.getenv(
        "EVENT_RADAR_USER_AGENT", "event-radar/0.1 local-research"
    )
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5",
            "Accept-Encoding": "identity",
            "Connection": "close",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, errors="replace")


def ingest_sources(
    store: EventStore, sources: list[Source], limit_per_source: int = 40
) -> list[dict]:
    results: list[dict] = []
    for source in sources:
        if not source.enabled:
            results.append({"source": source.name, "status": "disabled", "new": 0, "seen": 0})
            continue
        try:
            limit = source.limit if source.limit is not None else limit_per_source
            events = parse_feed(fetch_text(source.url), source, limit=limit)
            new_count = 0
            duplicate_count = 0
            # Local import avoids a module cycle: newsflow imports normalize_event.
            from .newsflow import is_near_duplicate

            recent = store.recent_events(limit=300)
            for event in events:
                if source.source_type == "news_rss" and is_near_duplicate(event, recent):
                    duplicate_count += 1
                    continue
                inserted, _ = store.upsert_event(event)
                new_count += int(inserted)
                if inserted:
                    recent.insert(0, event)
            results.append(
                {
                    "source": source.name,
                    "status": "ok",
                    "new": new_count,
                    "seen": len(events),
                    "near_duplicates": duplicate_count,
                }
            )
        except Exception as exc:  # keep one bad feed from killing the radar
            results.append(
                {"source": source.name, "status": f"error: {exc}", "new": 0, "seen": 0}
            )
    return results


def import_jsonl(store: EventStore, path: str | Path) -> tuple[int, int]:
    seen = 0
    inserted = 0
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        data = json.loads(line)
        event = normalize_event(Event.from_dict(data))
        was_inserted, _ = store.upsert_event(event)
        seen += 1
        inserted += int(was_inserted)
    return seen, inserted


def hyperliquid_market_events(
    coins: list[str] | None = None,
    min_abs_funding_annualized: float = 0.50,
    timeout: float = 15.0,
) -> list[Event]:
    """Create crowded-positioning events from Hyperliquid public data.

    Read-only.  No account, key, or order endpoint is touched.
    """
    wanted = {coin.upper() for coin in (coins or ["BTC", "ETH", "SOL", "HYPE"])}
    meta = contexts = None
    # Prefer the project's already-installed official SDK: its HTTP stack is
    # more reliable for this large payload than urllib in some networks.
    try:
        from hyperliquid.info import Info
        from hyperliquid.utils import constants

        meta, contexts = Info(constants.MAINNET_API_URL, skip_ws=True).meta_and_asset_ctxs()
    except ImportError:
        meta = contexts = None
    except Exception:
        meta = contexts = None

    payload = json.dumps({"type": "metaAndAssetCtxs"}).encode("utf-8")
    last_error: Exception | None = None
    for _attempt in range(3 if meta is None else 0):
        request = urllib.request.Request(
            "https://api.hyperliquid.xyz/info",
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
                chunks: list[bytes] = []
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
            meta, contexts = json.loads(b"".join(chunks).decode("utf-8"))
            break
        except Exception as exc:  # transient incomplete reads happen on large payloads
            last_error = exc
    if meta is None or contexts is None:
        raise RuntimeError(f"Hyperliquid public info request failed: {last_error}")

    now = utcnow().replace(minute=0, second=0, microsecond=0, tzinfo=timezone.utc)
    events: list[Event] = []
    for asset, ctx in zip(meta.get("universe", []), contexts):
        coin = str(asset.get("name", "")).upper()
        if coin not in wanted:
            continue
        funding_hourly = float(ctx.get("funding") or 0.0)
        funding_annualized = funding_hourly * 24 * 365
        if abs(funding_annualized) < min_abs_funding_annualized:
            continue
        mark = float(ctx.get("markPx") or 0.0)
        prev = float(ctx.get("prevDayPx") or mark or 1.0)
        open_interest = float(ctx.get("openInterest") or 0.0)
        oi_notional = open_interest * mark
        day_volume = float(ctx.get("dayNtlVlm") or 0.0)
        change = (mark / prev - 1.0) if prev else 0.0
        crowded_long = funding_annualized > 0
        event = Event(
            source="Hyperliquid public info",
            source_type="market_state",
            title=(
                f"{coin} funding {funding_annualized:.1%} annualized; "
                f"OI ${oi_notional:,.0f}; 24h price {change:+.2%}"
            ),
            body=(
                f"mark={mark}; day_volume=${day_volume:,.0f}; "
                f"funding_hourly={funding_hourly:.8f}. "
                + (
                    "Positive funding means longs pay shorts; leverage is crowded long."
                    if crowded_long
                    else "Negative funding means shorts pay longs; leverage is crowded short."
                )
            ),
            url=f"hyperliquid://funding/{coin}/{now:%Y%m%d%H}",
            published_at=iso(now),
            entities=[coin],
            tags=["positioning", "funding", "market_state"],
            credibility=0.95,
            surprise=clamp(abs(funding_annualized) / 1.5),
            priced_in=0.35,
            positioning=clamp(funding_annualized, -1.0, 1.0),
            liquidity=0.95,
            # Baseline funding near 11% annualized is not, by itself, a
            # crowded-positioning signal.
            direction=(-1 if crowded_long else 1) if abs(funding_annualized) >= 0.50 else 0,
            metadata={
                "mark_px": mark,
                "funding_hourly": funding_hourly,
                "funding_annualized": funding_annualized,
                "open_interest_notional": oi_notional,
                "day_volume": day_volume,
                "price_change_24h": change,
            },
        )
        events.append(normalize_event(event))
    return events
