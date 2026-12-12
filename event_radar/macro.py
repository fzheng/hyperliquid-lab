from __future__ import annotations

import json
import re
import time
import urllib.request
from datetime import date, timedelta

from .earnings import CalendarEvent, NASDAQ_HEADERS

NASDAQ_ECONOMIC_URL = "https://api.nasdaq.com/api/calendar/economicevents?date={date}"
FOMC_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

IMPORTANT_RULES: list[tuple[str, str, int]] = [
    ("fomc member", "FED_SPEAKER", 3),
    ("powell speaks", "FED_SPEAKER", 5),
    ("fomc", "FOMC", 5),
    ("federal funds rate", "FOMC", 5),
    ("consumer price index", "CPI", 5),
    ("core cpi", "CPI", 5),
    ("cpi", "CPI", 5),
    ("pce price index", "PCE", 5),
    ("core pce", "PCE", 5),
    ("nonfarm payroll", "NFP", 5),
    ("non-farm payroll", "NFP", 5),
    ("unemployment rate", "UNEMPLOYMENT", 5),
    ("producer price index", "PPI", 4),
    ("core ppi", "PPI", 4),
    ("ppi", "PPI", 4),
    ("retail sales", "RETAIL", 4),
    ("gdp", "GDP", 4),
    ("ism manufacturing", "ISM", 4),
    ("ism services", "ISM", 4),
    ("jolts", "JOLTS", 4),
    ("initial jobless claims", "JOBLESS", 3),
    ("continuing jobless claims", "JOBLESS", 3),
    ("adp employment", "ADP", 3),
    ("eia crude oil inventories", "EIA", 3),
    ("crude oil inventories", "EIA", 3),
    ("consumer confidence", "CONFIDENCE", 3),
    ("durable goods", "DURABLES", 3),
    ("housing starts", "HOUSING", 2),
    ("building permits", "HOUSING", 2),
    ("treasury", "TREASURY", 2),
    ("bill auction", "TREASURY", 1),
    ("note auction", "TREASURY", 2),
    ("bond auction", "TREASURY", 2),
]


def macro_importance(event_name: str) -> tuple[str, int]:
    lower = event_name.lower()
    for term, symbol, importance in IMPORTANT_RULES:
        if term in lower:
            return symbol, importance
    return "MACRO", 1


def _clean(value) -> str:
    text = str(value or "").replace("&nbsp;", "").strip()
    return "" if text == "-" else text


def parse_nasdaq_economic(
    payload: dict,
    event_date: date,
    countries: set[str] | None = None,
    min_importance: int = 3,
) -> list[CalendarEvent]:
    rows = (payload.get("data") or {}).get("rows") or []
    wanted_countries = countries or {"United States"}
    events: list[CalendarEvent] = []
    for row in rows:
        country = _clean(row.get("country"))
        if wanted_countries and country not in wanted_countries:
            continue
        name = _clean(row.get("eventName"))
        if not name:
            continue
        symbol, importance = macro_importance(name)
        if importance < min_importance:
            continue
        time_et = _clean(row.get("gmt"))
        events.append(
            CalendarEvent(
                symbol=symbol,
                event_date=event_date.isoformat(),
                timing=time_et or "not_supplied",
                title=name,
                source="Nasdaq economic calendar",
                company_name=country,
                eps_forecast=_clean(row.get("consensus")),
                metadata={
                    "country": country,
                    "time_et": time_et,
                    "consensus": _clean(row.get("consensus")),
                    "previous": _clean(row.get("previous")),
                    "actual": _clean(row.get("actual")),
                    "description": _clean(row.get("description")),
                    "importance": importance,
                    "unofficial_endpoint": True,
                    "kind": "macro",
                },
            )
        )
    # Nasdaq repeats titles such as PPI for m/m and y/y without labeling the
    # variant.  When duplicates occur, infer the variant from the previous
    # value's magnitude so both rows survive with distinct calendar IDs.
    groups: dict[tuple[str, str, str], list[CalendarEvent]] = {}
    for event in events:
        groups.setdefault((event.event_date, event.timing, event.title), []).append(event)
    for group in groups.values():
        if len(group) < 2:
            continue
        for event in group:
            previous = event.metadata.get("previous", "")
            try:
                magnitude = abs(float(previous.replace("%", "").replace(",", "")))
            except ValueError:
                magnitude = 0
            variant = "y/y" if previous.endswith("%") and magnitude >= 2 else "m/m"
            event.title = f"{event.title} ({variant})"
            event.metadata["variant"] = variant
            event.id = ""
            event.__post_init__()
    return events


def fetch_nasdaq_economic_day(
    event_date: date, min_importance: int = 3, timeout: float = 30.0
) -> list[CalendarEvent]:
    url = NASDAQ_ECONOMIC_URL.format(date=event_date.isoformat())
    headers = dict(NASDAQ_HEADERS)
    headers["Referer"] = "https://www.nasdaq.com/market-activity/economic-calendar"
    try:
        import requests

        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status()
        payload = response.json()
    except ImportError:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    return parse_nasdaq_economic(payload, event_date, min_importance=min_importance)


def fetch_macro_calendar(
    start: date | None = None,
    days: int = 14,
    min_importance: int = 3,
    pace_s: float = 0.35,
    progress=None,
) -> tuple[list[CalendarEvent], list[dict]]:
    start = start or date.today()
    events: list[CalendarEvent] = []
    results: list[dict] = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        if progress:
            progress(f"Fetching Nasdaq economic calendar {day.isoformat()} ...")
        try:
            found = fetch_nasdaq_economic_day(day, min_importance=min_importance)
            events.extend(found)
            result = {"date": day.isoformat(), "status": "ok", "kept": len(found)}
        except Exception as exc:
            result = {"date": day.isoformat(), "status": f"error: {exc}", "kept": 0}
        results.append(result)
        if progress:
            progress(f"{result['date']}: {result['status']}; kept={result['kept']}")
        if pace_s:
            time.sleep(pace_s)
    events.sort(key=lambda event: (event.event_date, event.timing, event.symbol, event.title))
    return events, results


MONTHS = {
    name: index
    for index, name in enumerate(
        [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ],
        start=1,
    )
}


def parse_fomc_calendar(html: str, years: list[int] | None = None) -> list[CalendarEvent]:
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    events: list[CalendarEvent] = []
    current_year = date.today().year
    wanted_years = years or [current_year, current_year + 1]
    for year in wanted_years:
        match = re.search(
            rf"{year} FOMC Meetings(.*?)(?:\d{{4}} FOMC Meetings|Back to Top)",
            text,
        )
        if not match:
            continue
        section = match.group(1)
        # Future-year pages append SEP explanations and a next-year meeting
        # note after the list; stop before those notes.
        section = re.split(r"\*\s+The March|Note:", section)[0]
        # Examples: January 27-28, March 17-18*, September 14-15*
        for month_name, first_day, second_day, sep in re.findall(
            r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})-(\d{1,2})(\*)?",
            section,
        ):
            decision_date = date(year, MONTHS[month_name], int(second_day))
            events.append(
                CalendarEvent(
                    symbol="FOMC",
                    event_date=decision_date.isoformat(),
                    timing="14:00",
                    title=(
                        "FOMC decision"
                        + (" + Summary of Economic Projections" if sep else "")
                    ),
                    source="Federal Reserve FOMC calendar",
                    company_name="United States",
                    metadata={
                        "kind": "macro",
                        "importance": 5,
                        "meeting_start": date(
                            year, MONTHS[month_name], int(first_day)
                        ).isoformat(),
                        "summary_of_economic_projections": bool(sep),
                        "time_et": "14:00",
                        "url": FOMC_CALENDAR_URL,
                    },
                )
            )
    events.sort(key=lambda event: event.event_date)
    return events


def fetch_fomc_calendar(years: list[int] | None = None, timeout: float = 20.0) -> list[CalendarEvent]:
    headers = {"User-Agent": "event-radar/0.1 local-research"}
    try:
        import requests

        response = requests.get(FOMC_CALENDAR_URL, headers=headers, timeout=timeout)
        response.raise_for_status()
        html = response.text
    except ImportError:
        request = urllib.request.Request(FOMC_CALENDAR_URL, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            html = response.read().decode("utf-8", errors="replace")
    return parse_fomc_calendar(html, years=years)
