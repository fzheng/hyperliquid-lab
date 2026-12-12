from __future__ import annotations

import math
import re

from .entities import liquidity_for, transmission_paths
from .models import Event, Score, clamp, parse_dt, utcnow

POSITIVE = {
    "beat", "beats", "raises guidance", "raised guidance", "approval", "approved",
    "wins", "won", "record revenue", "buyback", "partnership", "rate cut",
    "surge", "soars", "upgrade", "upgraded", "settlement", "launch",
}
NEGATIVE = {
    "miss", "misses", "cuts guidance", "cut guidance", "lawsuit", "resign",
    "resigns", "hack", "hacked", "liquidation", "ban", "banned", "investigation",
    "downgrade", "downgraded", "default", "bankruptcy", "delay", "recall",
    "outage", "fraud", "charges", "warning",
}
SURPRISE_WORDS = {
    "unexpected", "surprise", "emergency", "resign", "hack", "approval", "ban",
    "record", "guidance", "investigation", "default", "liquidation", "halt",
}


def _hits(text: str, phrases: set[str]) -> int:
    return sum(1 for phrase in phrases if re.search(rf"\b{re.escape(phrase)}\b", text))


def infer_direction(event: Event) -> int:
    if event.direction != 0:
        return event.direction
    text = f"{event.title} {event.body}".lower()
    pos = _hits(text, POSITIVE)
    neg = _hits(text, NEGATIVE)
    if pos > neg:
        return 1
    if neg > pos:
        return -1
    return 0


def infer_surprise(event: Event) -> float:
    if event.surprise is not None:
        return event.surprise
    text = f"{event.title} {event.body}".lower()
    hits = _hits(text, SURPRISE_WORDS)
    return clamp(0.32 + 0.14 * hits)


def infer_tags(event: Event) -> list[str]:
    text = f"{event.title} {event.body}".lower()
    rules = {
        "earnings": ("earnings", "guidance", "revenue", "eps"),
        "macro": ("federal reserve", "fomc", "consumer price index", "inflation", "jobs report"),
        "regulatory": ("sec", "lawsuit", "investigation", "ban", "approval", "court"),
        "security": ("hack", "exploit", "outage", "breach"),
        "positioning": ("funding", "open interest", "liquidation", "short interest"),
        "index_flow": ("index", "rebalance", "inclusion", "deletion"),
        "management": ("resign", "ceo", "chief executive", "appoint"),
    }
    tags = set(event.tags)
    for tag, words in rules.items():
        if any(word in text for word in words):
            tags.add(tag)
    return sorted(tags)


def infer_forced_flow(event: Event, direction: int) -> str:
    tags = set(event.tags)
    if "index_flow" in tags:
        return "index/rebalance flow may be forced regardless of valuation"
    if "positioning" in tags and event.positioning > 0.45:
        return "crowded longs are vulnerable to liquidation/unstaking of leverage"
    if "positioning" in tags and event.positioning < -0.45:
        return "crowded shorts are vulnerable to covering"
    if direction > 0 and event.positioning < -0.25:
        return "short covering plus under-positioned buyers"
    if direction < 0 and event.positioning > 0.25:
        return "long liquidation plus momentum sellers"
    if direction > 0:
        return "FOMO/under-positioned buyers if price confirms"
    if direction < 0:
        return "risk reduction/hedging if price confirms"
    return "unknown; do not assume forced flow without price/positioning confirmation"


def score_event(event: Event, now=None) -> Score:
    now = parse_dt(now) if now is not None else utcnow()
    published = parse_dt(event.published_at)
    age_hours = max(0.0, (now - published).total_seconds() / 3600.0)
    tags = infer_tags(event)
    event.tags = tags
    direction = infer_direction(event)
    surprise = infer_surprise(event)
    paths = transmission_paths(event.entities)
    transmission = paths[0]["strength"] if paths else 0.25
    liquidity = event.liquidity if event.liquidity is not None else liquidity_for(event.entities)

    half_life = 24.0
    if "macro" in tags:
        half_life = 12.0
    elif "earnings" in tags:
        half_life = 48.0
    elif "security" in tags or "positioning" in tags:
        half_life = 8.0
    freshness = math.exp(-math.log(2) * age_hours / half_life)

    components = {
        "credibility": 20.0 * event.credibility,
        "surprise": 25.0 * surprise,
        "transmission": 20.0 * transmission,
        "liquidity": 15.0 * liquidity,
        "positioning": 10.0 * abs(event.positioning),
        "freshness": 10.0 * freshness,
        "priced_in_penalty": -20.0 * event.priced_in,
    }
    # Attention decays with age.  Without this multiplier, a stale but
    # high-credibility release can outrank a fresh tradable event forever.
    total = max(0.0, min(100.0, sum(components.values()) * (0.55 + 0.45 * freshness)))
    grade = "A" if total >= 75 else "B" if total >= 60 else "C" if total >= 45 else "IGNORE"

    reasons: list[str] = []
    if event.credibility >= 0.85:
        reasons.append("high-credibility source")
    if surprise >= 0.65:
        reasons.append("high surprise")
    if paths:
        top = paths[0]
        reasons.append(f"strongest exposure {top['symbol']} via {top['channel']}")
    if abs(event.positioning) >= 0.5:
        reasons.append("crowded positioning")
    if event.priced_in >= 0.7:
        reasons.append("likely substantially priced in")
    if age_hours > half_life * 2:
        reasons.append("stale relative to event half-life")
    if direction == 0:
        reasons.append("direction unresolved; watch only")

    return Score(
        total=round(total, 2),
        grade=grade,
        components={k: round(v, 2) for k, v in components.items()},
        reasons=reasons,
        direction=direction,
        forced_flow=infer_forced_flow(event, direction),
    )
