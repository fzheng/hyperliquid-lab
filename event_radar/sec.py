from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .entities import ENTITIES
from .ingest import normalize_event
from .models import Event, clamp, iso, parse_dt, utcnow

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE = PROJECT_ROOT / "data" / "sec_company_tickers.json"
DEFAULT_WATCHLIST = [
    symbol
    for symbol, entity in ENTITIES.items()
    if entity.asset_type == "equity" and symbol not in {"SMH", "QQQ", "SPY", "TLT", "GLD"}
]

ITEM_LABELS = {
    "1.01": "material definitive agreement",
    "1.02": "termination of material agreement",
    "1.03": "bankruptcy/receivership",
    "2.01": "acquisition/disposition",
    "2.02": "earnings/results of operations",
    "2.03": "material direct financial obligation",
    "2.04": "triggering event accelerating obligation",
    "2.05": "exit/disposal costs",
    "2.06": "material impairment",
    "3.01": "delisting/continued listing failure",
    "3.02": "unregistered equity sale",
    "4.01": "auditor change",
    "4.02": "non-reliance on prior financial statements",
    "5.01": "change in control",
    "5.02": "director/officer departure or appointment",
    "5.03": "charter/bylaw amendment",
    "5.07": "shareholder vote results",
    "5.08": "shareholder director nominations",
    "7.01": "Regulation FD disclosure",
    "8.01": "other event",
    "9.01": "financial statements/exhibits",
}

ITEM_SURPRISE = {
    "1.01": 0.72,
    "1.02": 0.78,
    "1.03": 0.98,
    "2.01": 0.82,
    "2.02": 0.78,
    "2.03": 0.62,
    "2.04": 0.85,
    "2.05": 0.68,
    "2.06": 0.82,
    "3.01": 0.92,
    "3.02": 0.66,
    "4.01": 0.72,
    "4.02": 0.96,
    "5.01": 0.9,
    "5.02": 0.66,
    "5.03": 0.42,
    "5.07": 0.28,
    "5.08": 0.45,
    "7.01": 0.58,
    "8.01": 0.5,
    "9.01": 0.3,
}

NEGATIVE_ITEMS = {"1.02", "1.03", "2.04", "2.05", "2.06", "3.01", "4.02"}


class SecConfigurationError(RuntimeError):
    pass


def sec_user_agent(explicit: str | None = None) -> str:
    """Return a declared SEC fair-access User-Agent.

    SEC asks automated clients to identify themselves with a name/company and
    contact email.  We deliberately do not invent a contact address.
    """
    value = (
        explicit
        or os.getenv("EVENT_RADAR_SEC_USER_AGENT")
        or os.getenv("EVENT_RADAR_USER_AGENT")
        or ""
    ).strip()
    if "@" not in value or "example.com" in value:
        raise SecConfigurationError(
            "SEC ingestion needs EVENT_RADAR_SEC_USER_AGENT in the form "
            "'Your Name your-email@example.org' with a real contact email. "
            "Do not put it in git; set it in the shell or a local .env loader."
        )
    return value


class SecClient:
    def __init__(
        self,
        user_agent: str | None = None,
        cache_path: str | Path = DEFAULT_CACHE,
        min_interval_s: float = 0.15,
        timeout: float = 20.0,
    ):
        self.user_agent = sec_user_agent(user_agent)
        self.cache_path = Path(cache_path)
        self.min_interval_s = max(0.11, min_interval_s)  # stay below 10 req/s
        self.timeout = timeout
        self._last_request_at = 0.0

    def _get_json(self, url: str):
        wait = self.min_interval_s - (time.monotonic() - self._last_request_at)
        if wait > 0:
            time.sleep(wait)
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": self.user_agent,
                "Accept-Encoding": "gzip, deflate",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    import gzip

                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
        finally:
            self._last_request_at = time.monotonic()

    def ticker_map(self, refresh: bool = False) -> dict[str, dict]:
        if self.cache_path.exists() and not refresh:
            age = time.time() - self.cache_path.stat().st_mtime
            if age < 7 * 24 * 3600:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                return _parse_ticker_map(data)
        data = self._get_json("https://www.sec.gov/files/company_tickers.json")
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(data), encoding="utf-8")
        return _parse_ticker_map(data)

    def submissions(self, cik: int) -> dict:
        return self._get_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")


def _parse_ticker_map(data) -> dict[str, dict]:
    rows = data.values() if isinstance(data, dict) else data
    result: dict[str, dict] = {}
    for row in rows:
        ticker = str(row.get("ticker", "")).upper().replace(".", "-")
        if ticker:
            result[ticker] = {
                "cik": int(row["cik_str"]),
                "name": row.get("title", ""),
                "ticker": ticker,
            }
    return result


def filing_events_from_submissions(
    ticker: str,
    company_name: str,
    cik: int,
    submissions: dict,
    forms: set[str] | None = None,
    since: datetime | None = None,
    limit: int = 20,
) -> list[Event]:
    forms = {form.upper() for form in (forms or {"8-K"})}
    recent = (submissions.get("filings") or {}).get("recent") or {}
    count = len(recent.get("accessionNumber") or [])
    events: list[Event] = []
    for idx in range(count):
        form = str(_at(recent, "form", idx)).upper()
        if form not in forms:
            continue
        accepted_raw = _at(recent, "acceptanceDateTime", idx) or _at(
            recent, "filingDate", idx
        )
        accepted = parse_dt(str(accepted_raw))
        if since is not None and accepted < since:
            continue
        accession = str(_at(recent, "accessionNumber", idx))
        primary_doc = str(_at(recent, "primaryDocument", idx) or "")
        description = str(_at(recent, "primaryDocDescription", idx) or "")
        items_raw = str(_at(recent, "items", idx) or "")
        items = [item.strip() for item in items_raw.replace(";", ",").split(",") if item.strip()]
        labels = [ITEM_LABELS.get(item, f"Item {item}") for item in items]
        item_text = "; ".join(
            f"Item {item} {ITEM_LABELS.get(item, '')}".strip() for item in items
        )
        title = f"{ticker} {form}" + (f": {'; '.join(labels)}" if labels else "")
        if description and description.lower() not in title.lower():
            title = f"{title} — {description}"
        accession_nodash = accession.replace("-", "")
        url = (
            f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession_nodash}/{primary_doc}"
            if primary_doc
            else f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession_nodash}/"
        )
        surprise = max([ITEM_SURPRISE.get(item, 0.45) for item in items] or [0.5])
        if form in {"10-Q", "10-K"}:
            surprise = max(surprise, 0.62)
        direction = -1 if any(item in NEGATIVE_ITEMS for item in items) else 0
        tags = ["sec_filing", f"form_{form.lower().replace('-', '_')}"]
        if "2.02" in items or form in {"10-Q", "10-K"}:
            tags.append("earnings")
        if any(item in {"5.02"} for item in items):
            tags.append("management")
        if any(item in {"1.03", "3.01", "4.02"} for item in items):
            tags.append("regulatory")
        event = Event(
            source="SEC EDGAR",
            source_type="sec_filing",
            title=title,
            body=(
                f"{company_name} filed Form {form}. {item_text}. "
                f"Report date: {_at(recent, 'reportDate', idx) or 'n/a'}; "
                f"accession: {accession}."
            ),
            url=url,
            published_at=iso(accepted),
            entities=[ticker],
            tags=tags,
            credibility=0.99,
            surprise=clamp(surprise),
            priced_in=0.35,
            positioning=0.0,
            direction=direction,
            metadata={
                "cik": cik,
                "company_name": company_name,
                "form": form,
                "items": items,
                "accession_number": accession,
                "filing_date": _at(recent, "filingDate", idx),
                "report_date": _at(recent, "reportDate", idx),
                "acceptance_datetime": accepted_raw,
                "primary_document": primary_doc,
                "primary_doc_description": description,
                "is_xbrl": _at(recent, "isXBRL", idx),
                "is_inline_xbrl": _at(recent, "isInlineXBRL", idx),
            },
        )
        events.append(normalize_event(event))
        if len(events) >= limit:
            break
    return events


def _at(recent: dict, key: str, idx: int):
    values = recent.get(key) or []
    return values[idx] if idx < len(values) else None


def fetch_sec_events(
    tickers: list[str] | None = None,
    forms: set[str] | None = None,
    days: int = 14,
    limit_per_ticker: int = 10,
    user_agent: str | None = None,
    refresh_tickers: bool = False,
) -> tuple[list[Event], list[dict]]:
    client = SecClient(user_agent=user_agent)
    ticker_map = client.ticker_map(refresh=refresh_tickers)
    wanted = [ticker.upper().replace(".", "-") for ticker in (tickers or DEFAULT_WATCHLIST)]
    since = utcnow() - timedelta(days=days)
    events: list[Event] = []
    results: list[dict] = []
    for ticker in wanted:
        info = ticker_map.get(ticker)
        if not info:
            results.append({"ticker": ticker, "status": "ticker not found in SEC map", "events": 0})
            continue
        try:
            submissions = client.submissions(info["cik"])
            found = filing_events_from_submissions(
                ticker=ticker,
                company_name=info["name"],
                cik=info["cik"],
                submissions=submissions,
                forms=forms,
                since=since,
                limit=limit_per_ticker,
            )
            events.extend(found)
            results.append({"ticker": ticker, "status": "ok", "events": len(found), "cik": info["cik"]})
        except Exception as exc:
            results.append({"ticker": ticker, "status": f"error: {exc}", "events": 0})
    events.sort(key=lambda event: event.published_at, reverse=True)
    return events, results
