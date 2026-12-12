from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import Event, Score, iso, parse_dt, utcnow

STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with",
    "will", "says", "said", "after", "before", "over", "under", "new",
    "stock", "stocks", "shares", "market", "markets", "update", "news",
}


def alert_cluster_key(event: Event) -> str:
    """Stable-ish cluster for near-duplicate headlines about the same thing.

    Entity + salient title tokens.  This intentionally errs toward grouping:
    missing a repeat alert is cheaper than alert fatigue.
    """
    tokens = [
        token
        for token in re.findall(r"[a-z0-9]+", event.title.lower())
        if len(token) > 2 and token not in STOPWORDS
    ]
    salient = sorted(set(tokens))[:8]
    entities = ",".join(sorted(event.entities)[:4]) or "unmapped"
    seed = "|".join([entities, event.source_type, " ".join(salient)])
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]


def alert_decision(
    event: Event,
    score: Score,
    store,
    min_score: float = 55.0,
    cooldown_hours: float = 12.0,
    max_age_hours: float = 48.0,
    score_jump: float = 10.0,
    now: datetime | None = None,
) -> tuple[bool, str, str]:
    now = now or utcnow()
    cluster_key = alert_cluster_key(event)
    if score.total < min_score:
        return False, f"score {score.total:.1f} below {min_score:.1f}", cluster_key
    age_hours = (now - parse_dt(event.published_at)).total_seconds() / 3600
    if age_hours > max_age_hours:
        return False, f"event age {age_hours:.1f}h exceeds {max_age_hours:.1f}h", cluster_key
    if store.alert_for_event(event.id):
        return False, "event already alerted", cluster_key
    last = store.last_alert_for_cluster(cluster_key)
    if last:
        last_sent = parse_dt(last["sent_at"])
        if now - last_sent < timedelta(hours=cooldown_hours):
            if score.total < float(last.get("score") or 0) + score_jump:
                return (
                    False,
                    f"cluster cooldown until {iso(last_sent + timedelta(hours=cooldown_hours))}",
                    cluster_key,
                )
            return True, "score jump breaks cluster cooldown", cluster_key
    return True, "new alert cluster", cluster_key


def build_alert(event: Event, score: Score, cluster_key: str, channel: str = "console") -> dict[str, Any]:
    return {
        "id": hashlib.sha256(
            f"{event.id}|{cluster_key}|{channel}|{iso(utcnow())}".encode("utf-8")
        ).hexdigest()[:20],
        "event_id": event.id,
        "cluster_key": cluster_key,
        "channel": channel,
        "sent_at": iso(utcnow()),
        "score": score.total,
        "grade": score.grade,
        "title": event.title,
        "source": event.source,
        "url": event.url,
        "entities": event.entities,
        "direction": event.direction,
        "published_at": event.published_at,
        "observed_at": event.observed_at,
    }


def dispatch_alert(
    alert: dict[str, Any],
    store,
    alert_log: str | Path | None = None,
    webhook_url: str | None = None,
) -> list[str]:
    """Record first, then best-effort external delivery.

    Recording first is the dedupe guarantee: a crashed webhook must not cause
    the same alert to fire again on restart.
    """
    store.record_alert(alert)
    channels = ["console"]
    if alert_log:
        path = Path(alert_log)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(alert, ensure_ascii=False) + "\n")
        channels.append(f"log:{path}")
    url = webhook_url or os.environ.get("EVENT_RADAR_ALERT_WEBHOOK_URL")
    if url:
        try:
            import requests

            response = requests.post(url, json=alert, timeout=10)
            response.raise_for_status()
            channels.append("webhook")
        except Exception as exc:
            channels.append(f"webhook_failed:{exc}")
    return channels


def render_alert(alert: dict[str, Any]) -> str:
    entities = ",".join(alert.get("entities") or []) or "-"
    return (
        f"ALERT {alert['score']:.1f}/{alert['grade']} {alert['event_id'][:10]} "
        f"[{entities}] {alert['title']}\n"
        f"  {alert['source']} · published {alert['published_at']} · {alert.get('url') or ''}"
    )
