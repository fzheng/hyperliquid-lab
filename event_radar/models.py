from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_dt(value: str | datetime | None) -> datetime:
    """Parse ISO/RFC-822 timestamps and normalize them to UTC."""
    if value is None:
        return utcnow()
    if isinstance(value, datetime):
        dt = value
    else:
        text = value.strip()
        if not text:
            return utcnow()
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            dt = parsedate_to_datetime(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


@dataclass
class Event:
    source: str
    title: str
    published_at: str
    body: str = ""
    url: str = ""
    source_type: str = "manual"
    observed_at: str = field(default_factory=lambda: iso(utcnow()))
    entities: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    credibility: float = 0.5
    surprise: float | None = None
    priced_in: float = 0.5
    positioning: float = 0.0  # -1 crowded short ... +1 crowded long
    liquidity: float | None = None
    direction: int = 0  # -1 bearish, 0 unknown/watch, +1 bullish for direct entity
    metadata: dict[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        self.published_at = iso(parse_dt(self.published_at))
        self.observed_at = iso(parse_dt(self.observed_at))
        self.credibility = clamp(self.credibility)
        if self.surprise is not None:
            self.surprise = clamp(self.surprise)
        self.priced_in = clamp(self.priced_in)
        self.positioning = clamp(self.positioning, -1.0, 1.0)
        if self.liquidity is not None:
            self.liquidity = clamp(self.liquidity)
        self.direction = int(max(-1, min(1, self.direction)))
        self.entities = sorted(set(self.entities))
        self.tags = sorted(set(self.tags))
        if not self.id:
            # Canonicalize by URL when available so the same release arriving
            # through overlapping feeds is stored once, first-observed.
            identity = self.url.strip().lower() or self.source.strip().lower()
            seed = "|".join([identity, self.published_at, self.title.strip().lower()])
            self.id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Event":
        return cls(**data)


@dataclass
class Score:
    total: float
    grade: str
    components: dict[str, float]
    reasons: list[str]
    direction: int
    forced_flow: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Ticket:
    event_id: str
    symbol: str
    side: str  # long | short | watch
    thesis: str
    forced_flow: str
    trigger: float | None = None
    invalidation: float | None = None
    target: float | None = None
    entry_zone: str = ""
    time_stop_hours: float = 48.0
    max_risk_pct: float = 0.25
    cluster: str = ""
    status: str = "draft_research"
    evidence: list[str] = field(default_factory=list)
    unknowns: list[str] = field(default_factory=list)
    sizing: dict[str, float] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: iso(utcnow()))
    expires_at: str = ""
    id: str = ""

    def __post_init__(self) -> None:
        self.symbol = self.symbol.upper()
        self.side = self.side.lower()
        if self.side not in {"long", "short", "watch"}:
            raise ValueError("side must be long, short, or watch")
        self.created_at = iso(parse_dt(self.created_at))
        if self.expires_at:
            self.expires_at = iso(parse_dt(self.expires_at))
        if not self.id:
            seed = json.dumps(
                {
                    "event_id": self.event_id,
                    "symbol": self.symbol,
                    "side": self.side,
                    "trigger": self.trigger,
                    "invalidation": self.invalidation,
                    "target": self.target,
                    "created_at": self.created_at,
                },
                sort_keys=True,
            )
            self.id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Ticket":
        return cls(**data)
