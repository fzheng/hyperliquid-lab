from __future__ import annotations

import json
import os
import re
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .ingest import normalize_event
from .models import Event, clamp, iso, parse_dt, utcnow
from .store import EventStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_AUTHOR_FILE = PROJECT_ROOT / "data" / "author_credibility.json"

# Starting priors only.  Edit data/author_credibility.json locally to tune:
# {"elonmusk": 0.72, "federalreserve": 0.97, ...}
DEFAULT_AUTHOR_CREDIBILITY = {
    "elonmusk": 0.72,
    "federalreserve": 0.97,
    "secgov": 0.97,
    "reuters": 0.88,
    "bloomberg": 0.86,
    "wsj": 0.84,
    "cnbc": 0.78,
    "coindesk": 0.72,
    "unusual_whales": 0.68,
    "bls_gov": 0.97,
    "binance": 0.9,
    "okx": 0.9,
    "coinbase": 0.9,
    "hyperliquidx": 0.9,
    "deitaone": 0.75,
    "firstsquawk": 0.75,
    "nicktimiraos": 0.85,
    "kobeissiletter": 0.68,
    "tier10k": 0.7,
    "nvidia": 0.88,
    "sama": 0.8,
    "thankucrypto": 0.55,
    "wublockchain": 0.68,
}

POSITIVE_TERMS = {
    "beats": 0.18,
    "beat estimates": 0.22,
    "raises guidance": 0.28,
    "raised guidance": 0.28,
    "upgrade": 0.14,
    "buyback": 0.16,
    "approval": 0.18,
    "approved": 0.18,
    "partnership": 0.14,
    "record revenue": 0.18,
    "listing": 0.16,
    "listed": 0.16,
    "etf inflow": 0.14,
}
NEGATIVE_TERMS = {
    "misses": -0.18,
    "missed estimates": -0.22,
    "cuts guidance": -0.30,
    "cut guidance": -0.30,
    "downgrade": -0.14,
    "lawsuit": -0.16,
    "investigation": -0.20,
    "hack": -0.30,
    "exploit": -0.30,
    "bankruptcy": -0.38,
    "delist": -0.28,
    "resigns": -0.16,
    "recall": -0.18,
    "warning": -0.14,
    "etf outflow": -0.14,
}
SURPRISE_TERMS = {
    "breaking": 0.18,
    "unexpected": 0.20,
    "surprise": 0.20,
    "guidance": 0.16,
    "halt": 0.24,
    "halted": 0.24,
    "bankruptcy": 0.35,
    "hack": 0.30,
    "exploit": 0.30,
    "approval": 0.18,
    "rejected": 0.22,
    "resigns": 0.18,
    "acquisition": 0.20,
    "merger": 0.18,
    "listing": 0.16,
    "delist": 0.24,
}


def load_author_credibility(path: str | Path | None = None) -> dict[str, float]:
    values = dict(DEFAULT_AUTHOR_CREDIBILITY)
    author_path = Path(path) if path else DEFAULT_AUTHOR_FILE
    if author_path.exists():
        try:
            data = json.loads(author_path.read_text(encoding="utf-8"))
            for key, value in data.items():
                values[str(key).lstrip("@").lower()] = clamp(float(value))
        except Exception:
            pass
    return values


def keyword_signals(text: str) -> tuple[float, int, list[str]]:
    lower = text.lower()
    direction_score = 0.0
    surprise = 0.42
    hits: list[str] = []
    for term, weight in POSITIVE_TERMS.items():
        if term in lower:
            direction_score += weight
            hits.append(term)
    for term, weight in NEGATIVE_TERMS.items():
        if term in lower:
            direction_score += weight
            hits.append(term)
    for term, weight in SURPRISE_TERMS.items():
        if term in lower:
            surprise += weight
    direction = 1 if direction_score >= 0.12 else -1 if direction_score <= -0.12 else 0
    return clamp(surprise, 0.05, 0.95), direction, hits


def _first(payload: dict, *keys: str, default: Any = "") -> Any:
    for key in keys:
        value = payload.get(key)
        if value not in (None, ""):
            return value
    return default


def event_from_payload(
    payload: dict,
    author_credibility: dict[str, float] | None = None,
) -> Event:
    """Normalize X/news webhook payloads from common automation tools.

    Accepted shapes include X API-like fields, IFTTT/Zapier-style fields, and
    the event radar's own manual fields.  Unknown fields are preserved in
    metadata.raw_keys only; the full raw payload is not stored by default.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    author_obj = data.get("author") if isinstance(data.get("author"), dict) else {}
    author = str(
        _first(
            data,
            "author_username",
            "username",
            "screen_name",
            "author",
            "user",
            default=author_obj.get("username") or author_obj.get("name") or "",
        )
    ).lstrip("@")
    text = str(_first(data, "text", "title", "headline", "content", "body")).strip()
    if not text:
        raise ValueError("payload needs text/title/headline/content")
    title = str(_first(data, "title", "headline", default="")).strip()
    if not title:
        title = text if len(text) <= 180 else text[:177].rstrip() + "..."
    body = str(_first(data, "body", "description", "summary", default="")).strip()
    if not body and text != title:
        body = text
    post_id = str(_first(data, "id", "post_id", "tweet_id", "guid", default=""))
    url = str(_first(data, "url", "link", "permalink", default=""))
    if not url and author and post_id:
        url = f"https://x.com/{author}/status/{post_id}"
    published = str(
        _first(data, "published_at", "created_at", "timestamp", "date", default=iso(utcnow()))
    )
    source = str(_first(data, "source", default="X webhook" if author else "news webhook"))
    source_type = str(_first(data, "source_type", default="x" if author else "news_webhook"))
    credibility_map = author_credibility or load_author_credibility()
    credibility = data.get("credibility")
    if credibility is None:
        credibility = credibility_map.get(author.lower(), 0.55 if author else 0.62)
    surprise, direction, hits = keyword_signals(f"{title} {body}")
    if data.get("surprise") is not None:
        surprise = clamp(float(data["surprise"]))
    if data.get("direction") is not None:
        direction = int(data["direction"])
    entities = data.get("entities") or []
    if isinstance(entities, str):
        entities = [item.strip().upper() for item in entities.split(",") if item.strip()]
    tags = data.get("tags") or []
    if isinstance(tags, str):
        tags = [item.strip() for item in tags.split(",") if item.strip()]
    metrics = data.get("public_metrics") or data.get("metrics") or {}
    event = Event(
        source=f"{source} @{author}" if author and author.lower() not in source.lower() else source,
        source_type=source_type,
        title=title,
        body=body,
        url=url,
        published_at=published,
        entities=[str(item).upper() for item in entities],
        tags=[str(item) for item in tags],
        credibility=clamp(float(credibility)),
        surprise=surprise,
        priced_in=clamp(float(data.get("priced_in", 0.45))),
        positioning=clamp(float(data.get("positioning", 0.0)), -1.0, 1.0),
        direction=direction,
        metadata={
            "author": author,
            "post_id": post_id,
            "keyword_hits": hits,
            "metrics": metrics if isinstance(metrics, dict) else {},
            "raw_keys": sorted(str(key) for key in data.keys()),
        },
    )
    return normalize_event(event)


def title_tokens(title: str) -> set[str]:
    stop = {
        "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "with",
        "as", "at", "by", "is", "are", "after", "before", "over", "under",
    }
    return {
        token
        for token in re.findall(r"[a-z0-9$]+", title.lower())
        if len(token) > 2 and token not in stop
    }


def is_near_duplicate(
    event: Event,
    recent: list[Event],
    threshold: float = 0.82,
    window_hours: float = 12.0,
) -> Event | None:
    tokens = title_tokens(event.title)
    if len(tokens) < 4:
        return None
    event_dt = parse_dt(event.published_at)
    for other in recent:
        if other.id == event.id:
            continue
        if abs((event_dt - parse_dt(other.published_at)).total_seconds()) > window_hours * 3600:
            continue
        other_tokens = title_tokens(other.title)
        if not other_tokens:
            continue
        similarity = len(tokens & other_tokens) / len(tokens | other_tokens)
        shared_entity = bool(set(event.entities) & set(other.entities))
        if similarity >= threshold and (shared_entity or similarity >= 0.92):
            return other
    return None


def ingest_payload(
    store: EventStore,
    payload: dict,
    author_credibility: dict[str, float] | None = None,
) -> tuple[Event, bool, str]:
    event = event_from_payload(payload, author_credibility)
    recent = store.recent_events(limit=300)
    duplicate = is_near_duplicate(event, recent)
    if duplicate:
        return duplicate, False, "near_duplicate"
    inserted, _score = store.upsert_event(event)
    return event, inserted, "inserted" if inserted else "duplicate"


def run_webhook_server(
    store: EventStore,
    host: str = "127.0.0.1",
    port: int = 8787,
    token: str | None = None,
) -> None:
    expected_token = token if token is not None else os.getenv("EVENT_RADAR_WEBHOOK_TOKEN", "")
    author_credibility = load_author_credibility()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002 - stdlib signature
            print(f"{self.address_string()} - {format % args}", flush=True)

        def _send(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 - stdlib handler name
            if self.path in {"/", "/health"}:
                self._send(200, {"ok": True, "service": "event-radar webhook"})
            else:
                self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):  # noqa: N802 - stdlib handler name
            if self.path not in {"/events", "/webhook", "/x", "/news"}:
                self._send(404, {"ok": False, "error": "not found"})
                return
            if expected_token:
                supplied = self.headers.get("X-Event-Radar-Token", "")
                auth = self.headers.get("Authorization", "")
                if supplied != expected_token and auth != f"Bearer {expected_token}":
                    self._send(401, {"ok": False, "error": "unauthorized"})
                    return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 1_000_000:
                self._send(400, {"ok": False, "error": "invalid body length"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                payloads = payload if isinstance(payload, list) else [payload]
                results = []
                for item in payloads:
                    event, inserted, status = ingest_payload(
                        store, item, author_credibility
                    )
                    results.append(
                        {
                            "event_id": event.id,
                            "inserted": inserted,
                            "status": status,
                            "title": event.title,
                            "entities": event.entities,
                        }
                    )
                self._send(200, {"ok": True, "results": results})
            except Exception as exc:
                self._send(400, {"ok": False, "error": str(exc)})

    server = ThreadingHTTPServer((host, port), Handler)
    auth_note = "token required" if expected_token else "NO TOKEN SET; bind only to trusted networks"
    print(f"Event radar webhook listening on http://{host}:{port}/events ({auth_note})", flush=True)
    print("POST JSON like {\"author_username\":\"elonmusk\",\"text\":\"...\",\"created_at\":\"...\"}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()
