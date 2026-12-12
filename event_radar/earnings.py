from __future__ import annotations

import hashlib
import json
import time
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

from .models import iso, utcnow
from .sec import DEFAULT_WATCHLIST

NASDAQ_EARNINGS_URL = "https://api.nasdaq.com/api/calendar/earnings?date={date}"
NASDAQ_HEADERS = {
    # Nasdaq's public calendar JSON is an undocumented website endpoint, not
    # an official API product.  Keep pacing slow and treat schema changes as
    # expected maintenance.
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nasdaq.com/market-activity/earnings",
}


@dataclass
class CalendarEvent:
    symbol: str
    event_date: str  # YYYY-MM-DD, exchange-local calendar date
    timing: str = "not_supplied"  # pre_market | after_hours | not_supplied
    title: str = ""
    source: str = "Nasdaq earnings calendar"
    company_name: str = ""
    fiscal_quarter_ending: str = ""
    eps_forecast: str = ""
    estimates_count: str = ""
    market_cap: str = ""
    observed_at: str = field(default_factory=lambda: iso(utcnow()))
    metadata: dict[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        self.symbol = self.symbol.upper()
        if not self.title:
            self.title = f"{self.symbol} earnings"
        if not self.id:
            seed_parts = [self.source, self.symbol, self.event_date, self.fiscal_quarter_ending]
            if self.metadata.get("kind") == "macro":
                seed_parts.extend([self.title, self.timing])
            seed = "|".join(seed_parts)
            self.id = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CalendarEvent":
        return cls(**data)


def _timing(value: str) -> str:
    value = (value or "").lower()
    if "pre" in value:
        return "pre_market"
    if "after" in value:
        return "after_hours"
    return "not_supplied"


def parse_nasdaq_earnings(payload: dict, event_date: date) -> list[CalendarEvent]:
    data = payload.get("data") or {}
    rows = data.get("rows") or []
    events: list[CalendarEvent] = []
    for row in rows:
        symbol = str(row.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        events.append(
            CalendarEvent(
                symbol=symbol,
                event_date=event_date.isoformat(),
                timing=_timing(str(row.get("time") or "")),
                title=f"{symbol} earnings ({row.get('fiscalQuarterEnding') or 'quarter n/a'})",
                company_name=str(row.get("name") or ""),
                fiscal_quarter_ending=str(row.get("fiscalQuarterEnding") or ""),
                eps_forecast=str(row.get("epsForecast") or ""),
                estimates_count=str(row.get("noOfEsts") or ""),
                market_cap=str(row.get("marketCap") or ""),
                metadata={
                    "as_of": data.get("asOf"),
                    "last_year_report_date": row.get("lastYearRptDt"),
                    "last_year_eps": row.get("lastYearEPS"),
                    "raw_time": row.get("time"),
                    "unofficial_endpoint": True,
                },
            )
        )
    return events


def fetch_nasdaq_earnings_day(event_date: date, timeout: float = 30.0) -> list[CalendarEvent]:
    url = NASDAQ_EARNINGS_URL.format(date=event_date.isoformat())
    request = urllib.request.Request(url, headers=NASDAQ_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    return parse_nasdaq_earnings(payload, event_date)


def fetch_earnings_calendar(
    start: date | None = None,
    days: int = 14,
    tickers: list[str] | None = None,
    include_all: bool = False,
    pace_s: float = 0.35,
    progress=None,
) -> tuple[list[CalendarEvent], list[dict]]:
    start = start or date.today()
    wanted = None
    if not include_all:
        wanted = {
            ticker.upper().replace(".", "-")
            for ticker in (tickers or DEFAULT_WATCHLIST)
        }
    events: list[CalendarEvent] = []
    results: list[dict] = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        if progress:
            progress(f"Fetching Nasdaq earnings {day.isoformat()} ...")
        try:
            found = fetch_nasdaq_earnings_day(day)
            kept = [event for event in found if wanted is None or event.symbol in wanted]
            events.extend(kept)
            result = {"date": day.isoformat(), "status": "ok", "seen": len(found), "kept": len(kept)}
            results.append(result)
            if progress:
                progress(
                    f"{result['date']}: ok; seen={result['seen']} kept={result['kept']}"
                )
        except Exception as exc:
            result = {"date": day.isoformat(), "status": f"error: {exc}", "seen": 0, "kept": 0}
            results.append(result)
            if progress:
                progress(f"{result['date']}: {result['status']}")
        if pace_s:
            time.sleep(pace_s)
    events.sort(key=lambda event: (event.event_date, event.timing, event.symbol))
    return events, results
