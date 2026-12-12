from __future__ import annotations

import csv
import hashlib
import json
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import Event, clamp, iso, parse_dt, utcnow

HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"
DEFAULT_HORIZONS_MINUTES = (1, 5, 15, 60, 240, 1440)


@dataclass
class PriceBar:
    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @property
    def dt(self) -> datetime:
        return parse_dt(self.timestamp)


@dataclass
class Reaction:
    event_id: str
    symbol: str
    source: str
    event_time: str
    baseline_time: str
    baseline_price: float
    direction: int = 0
    horizons: dict[str, dict[str, Any]] = field(default_factory=dict)
    max_runup_pct: float | None = None
    max_drawdown_pct: float | None = None
    volume_ratio_60m: float | None = None
    priced_in_estimate: float | None = None
    notes: list[str] = field(default_factory=list)
    observed_at: str = field(default_factory=lambda: iso(utcnow()))
    id: str = ""

    def __post_init__(self) -> None:
        self.symbol = self.symbol.upper()
        if not self.id:
            seed = "|".join([self.event_id, self.symbol, self.source, self.observed_at])
            self.id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Reaction":
        return cls(**data)


def _float(row: dict, *keys: str, default: float = 0.0) -> float:
    for key in keys:
        if key in row and row[key] not in (None, ""):
            return float(row[key])
    return default


def load_bars_csv(path: str | Path) -> list[PriceBar]:
    """Load OHLCV bars from CSV.

    Accepted timestamp columns: timestamp/time/date/t.  Hyperliquid collector
    CSV uses t/T/o/c/h/l/v/n with millisecond timestamps.  Equity exports with
    Date/Open/High/Low/Close/Volume also work.
    """
    bars: list[PriceBar] = []
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        for raw in reader:
            row = {str(key).strip(): value for key, value in raw.items() if key}
            lower = {key.lower(): value for key, value in row.items()}
            stamp = (
                row.get("timestamp")
                or row.get("time")
                or row.get("date")
                or lower.get("timestamp")
                or lower.get("time")
                or lower.get("date")
                or row.get("t")
            )
            if stamp in (None, ""):
                continue
            stamp_text = str(stamp).strip()
            if stamp_text.replace(".", "", 1).isdigit():
                value = float(stamp_text)
                seconds = value / 1000 if value > 10_000_000_000 else value
                dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
                stamp_text = iso(dt)
            else:
                stamp_text = iso(parse_dt(stamp_text))
            close = _float(row, "close", "Close", "c")
            bars.append(
                PriceBar(
                    timestamp=stamp_text,
                    open=_float(row, "open", "Open", "o", default=close),
                    high=_float(row, "high", "High", "h", default=close),
                    low=_float(row, "low", "Low", "l", default=close),
                    close=close,
                    volume=_float(row, "volume", "Volume", "v"),
                )
            )
    bars.sort(key=lambda bar: bar.dt)
    return [bar for bar in bars if bar.close > 0]


def _fetch_hyperliquid_chunk(
    coin: str, start: datetime, end: datetime, interval: str, timeout: float
) -> list[dict]:
    payload = {
        "type": "candleSnapshot",
        "req": {
            "coin": coin.upper(),
            "interval": interval,
            "startTime": int(start.timestamp() * 1000),
            "endTime": int(end.timestamp() * 1000),
        },
    }
    last_error = None
    for _attempt in range(3):
        try:
            try:
                import requests

                response = requests.post(
                    HYPERLIQUID_INFO_URL,
                    json=payload,
                    headers={"User-Agent": "event-radar/0.1"},
                    timeout=timeout,
                )
                response.raise_for_status()
                return response.json() or []
            except ImportError:
                request = urllib.request.Request(
                    HYPERLIQUID_INFO_URL,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "User-Agent": "event-radar/0.1",
                    },
                )
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    return json.loads(response.read().decode("utf-8")) or []
        except Exception as exc:  # IncompleteRead and transient network errors
            last_error = exc
    raise RuntimeError(f"Hyperliquid candle fetch failed: {last_error}")


def fetch_hyperliquid_bars(
    coin: str,
    start: datetime,
    end: datetime,
    interval: str = "1m",
    timeout: float = 20.0,
) -> list[PriceBar]:
    rows: list[dict] = []
    cursor = start
    # Chunk long 1m windows; a single 25-hour response is large enough to hit
    # incomplete reads on some networks.
    while cursor < end:
        chunk_end = min(end, cursor + timedelta(hours=6))
        rows.extend(_fetch_hyperliquid_chunk(coin, cursor, chunk_end, interval, timeout))
        cursor = chunk_end
    bars = []
    for row in rows or []:
        dt = datetime.fromtimestamp(float(row["t"]) / 1000, tz=timezone.utc)
        bars.append(
            PriceBar(
                timestamp=iso(dt),
                open=float(row["o"]),
                high=float(row["h"]),
                low=float(row["l"]),
                close=float(row["c"]),
                volume=float(row.get("v") or 0),
            )
        )
    unique = {bar.timestamp: bar for bar in bars}
    return [unique[key] for key in sorted(unique)]


def estimate_priced_in(
    return_60m_pct: float | None,
    direction: int,
    volume_ratio_60m: float | None = None,
) -> float:
    """Heuristic only: how much of the obvious move already happened.

    This is not a probability.  It exists to stop the radar from treating a
    late, already-extended reaction as fresh.  Calibrate it from the journal
    once enough reactions are recorded.
    """
    if return_60m_pct is None:
        return 0.5
    move = abs(return_60m_pct)
    if move >= 4:
        estimate = 0.88
    elif move >= 2.5:
        estimate = 0.78
    elif move >= 1.5:
        estimate = 0.66
    elif move >= 0.75:
        estimate = 0.52
    elif move >= 0.3:
        estimate = 0.40
    else:
        estimate = 0.28
    if volume_ratio_60m is not None:
        if volume_ratio_60m >= 3:
            estimate += 0.06
        elif volume_ratio_60m >= 2:
            estimate += 0.03
        elif volume_ratio_60m < 0.7:
            estimate -= 0.04
    if direction and return_60m_pct * direction < 0:
        # Price rejected the naive direction; the event may be misunderstood,
        # hedged, or already positioned the other way.
        estimate -= 0.12
    return clamp(estimate, 0.05, 0.95)


def compute_reaction(
    event: Event,
    symbol: str,
    bars: list[PriceBar],
    source: str,
    horizons_minutes: tuple[int, ...] = DEFAULT_HORIZONS_MINUTES,
) -> Reaction:
    if not bars:
        raise ValueError("no price bars supplied")
    bars = sorted(bars, key=lambda bar: bar.dt)
    event_dt = parse_dt(event.published_at)
    before = [bar for bar in bars if bar.dt <= event_dt]
    baseline = before[-1] if before else bars[0]
    notes: list[str] = []
    if not before:
        notes.append("No bar at or before event time; baseline is first available bar.")
    if baseline.dt > event_dt + timedelta(minutes=5):
        notes.append("Baseline bar starts well after event; reaction may miss the first move.")

    horizons: dict[str, dict[str, Any]] = {}
    for minutes in horizons_minutes:
        target = event_dt + timedelta(minutes=minutes)
        candidates = [bar for bar in bars if bar.dt >= target]
        if not candidates:
            horizons[str(minutes)] = {"available": False}
            continue
        bar = candidates[0]
        return_pct = (bar.close / baseline.close - 1) * 100
        horizons[str(minutes)] = {
            "available": True,
            "time": bar.timestamp,
            "price": bar.close,
            "return_pct": round(return_pct, 4),
            "directional_return_pct": round(return_pct * event.direction, 4)
            if event.direction
            else None,
        }

    window = [bar for bar in bars if event_dt <= bar.dt <= event_dt + timedelta(hours=24)]
    max_runup = None
    max_drawdown = None
    if window:
        max_runup = round((max(bar.high for bar in window) / baseline.close - 1) * 100, 4)
        max_drawdown = round((min(bar.low for bar in window) / baseline.close - 1) * 100, 4)

    volume_ratio = None
    prior = [bar for bar in bars if bar.dt < event_dt][-60:]
    after_60 = [
        bar for bar in bars if event_dt <= bar.dt < event_dt + timedelta(minutes=60)
    ]
    if prior and after_60:
        prior_avg = sum(bar.volume for bar in prior) / len(prior)
        after_avg = sum(bar.volume for bar in after_60) / len(after_60)
        if prior_avg > 0:
            volume_ratio = round(after_avg / prior_avg, 4)

    return_60 = horizons.get("60", {}).get("return_pct")
    priced_in = estimate_priced_in(return_60, event.direction, volume_ratio)
    if return_60 is None:
        notes.append("60-minute horizon unavailable; priced-in estimate is neutral.")

    return Reaction(
        event_id=event.id,
        symbol=symbol,
        source=source,
        event_time=event.published_at,
        baseline_time=baseline.timestamp,
        baseline_price=baseline.close,
        direction=event.direction,
        horizons=horizons,
        max_runup_pct=max_runup,
        max_drawdown_pct=max_drawdown,
        volume_ratio_60m=volume_ratio,
        priced_in_estimate=round(priced_in, 4),
        notes=notes,
    )


def render_reaction(reaction: Reaction) -> str:
    lines = [
        f"Reaction {reaction.id[:10]} · {reaction.symbol} · {reaction.source}",
        f"Event {reaction.event_id[:10]} at {reaction.event_time}; baseline {reaction.baseline_price:g} at {reaction.baseline_time}",
    ]
    for minutes, item in reaction.horizons.items():
        if not item.get("available"):
            lines.append(f"  +{minutes}m: unavailable")
        else:
            lines.append(
                f"  +{minutes}m: {item['price']:g} ({item['return_pct']:+.2f}%) at {item['time']}"
            )
    lines.append(
        f"24h max runup {reaction.max_runup_pct}% · max drawdown {reaction.max_drawdown_pct}% · "
        f"60m volume ratio {reaction.volume_ratio_60m} · priced-in estimate {reaction.priced_in_estimate:.0%}"
        if reaction.priced_in_estimate is not None
        else "priced-in estimate unavailable"
    )
    for note in reaction.notes:
        lines.append(f"Note: {note}")
    return "\n".join(lines)
