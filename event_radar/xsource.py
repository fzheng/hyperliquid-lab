from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .models import Event
from .newsflow import event_from_payload, ingest_payload

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ACCOUNTS_FILE = PROJECT_ROOT / "data" / "x_accounts.json"
DEFAULT_STATE_FILE = PROJECT_ROOT / "data" / "x_state.json"
X_API = "https://api.x.com/2"
TWEET_FIELDS = "created_at,public_metrics,entities,referenced_tweets,lang"
USER_FIELDS = "username,name,verified,public_metrics"
EXPANSIONS = "author_id"


class XApiError(RuntimeError):
    pass


def load_accounts(path: str | Path | None = None) -> list[str]:
    env_accounts = os.environ.get("X_WATCH_ACCOUNTS", "")
    if env_accounts.strip():
        return _clean_accounts(env_accounts.split(","))
    accounts_path = Path(path) if path else DEFAULT_ACCOUNTS_FILE
    if not accounts_path.exists():
        return []
    data = json.loads(accounts_path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("accounts") or []
    return _clean_accounts(data)


def _clean_accounts(values: list[Any]) -> list[str]:
    accounts = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("username") or value.get("handle") or ""
        handle = str(value).strip().lstrip("@")
        if handle and handle.lower() not in {item.lower() for item in accounts}:
            accounts.append(handle)
    return accounts


def save_accounts(accounts: list[str], path: str | Path | None = None) -> Path:
    accounts_path = Path(path) if path else DEFAULT_ACCOUNTS_FILE
    accounts_path.parent.mkdir(parents=True, exist_ok=True)
    accounts_path.write_text(
        json.dumps({"accounts": _clean_accounts(accounts)}, indent=2) + "\n",
        encoding="utf-8",
    )
    return accounts_path


def load_state(path: str | Path | None = None) -> dict[str, Any]:
    state_path = Path(path) if path else DEFAULT_STATE_FILE
    if not state_path.exists():
        return {}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict[str, Any], path: str | Path | None = None) -> Path:
    state_path = Path(path) if path else DEFAULT_STATE_FILE
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    return state_path


def x_status() -> dict[str, Any]:
    return {
        "user_token_configured": bool(os.environ.get("X_USER_ACCESS_TOKEN")),
        "app_bearer_configured": bool(os.environ.get("X_BEARER_TOKEN")),
        "user_id_configured": bool(os.environ.get("X_USER_ID")),
        "watch_accounts": load_accounts(),
        "accounts_file": str(DEFAULT_ACCOUNTS_FILE),
        "state_file": str(DEFAULT_STATE_FILE),
        "home_timeline": "requires OAuth2 user-context token with tweet.read users.read follows.read; offline.access for refresh",
        "watchlist": "app bearer or user token can read public account timelines, subject to X API access/pricing",
        "webhook": "existing local webhook remains available for IFTTT/Zapier/manual automation",
    }


class XClient:
    def __init__(self, token: str, timeout: int = 20):
        if not token:
            raise XApiError("X token is not configured in local .env")
        self.token = token
        self.timeout = timeout

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict:
        query = urllib.parse.urlencode(
            {key: value for key, value in (params or {}).items() if value not in (None, "")}
        )
        url = f"{X_API}{path}" + (f"?{query}" if query else "")
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "User-Agent": "event-radar/0.1",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:500]
            raise XApiError(f"X API HTTP {exc.code}: {body}") from exc
        except Exception as exc:
            raise XApiError(f"X API request failed: {exc}") from exc

    def me(self) -> dict:
        return (self.get("/users/me", {"user.fields": USER_FIELDS}).get("data") or {})

    def user_by_username(self, username: str) -> dict:
        payload = self.get(
            f"/users/by/username/{urllib.parse.quote(username.lstrip('@'))}",
            {"user.fields": USER_FIELDS},
        )
        return payload.get("data") or {}

    def home_timeline(
        self,
        user_id: str,
        *,
        max_results: int = 50,
        since_id: str = "",
    ) -> dict:
        return self.get(
            f"/users/{user_id}/timelines/reverse_chronological",
            {
                "max_results": max(1, min(max_results, 100)),
                "since_id": since_id,
                "tweet.fields": TWEET_FIELDS,
                "user.fields": USER_FIELDS,
                "expansions": EXPANSIONS,
                "exclude": "retweets,replies",
            },
        )

    def user_tweets(
        self,
        user_id: str,
        *,
        max_results: int = 20,
        since_id: str = "",
    ) -> dict:
        return self.get(
            f"/users/{user_id}/tweets",
            {
                "max_results": max(5, min(max_results, 100)),
                "since_id": since_id,
                "tweet.fields": TWEET_FIELDS,
                "user.fields": USER_FIELDS,
                "expansions": EXPANSIONS,
                "exclude": "retweets,replies",
            },
        )


def events_from_x_payload(payload: dict, source: str = "X API") -> list[Event]:
    users = {
        str(user.get("id")): user
        for user in (payload.get("includes") or {}).get("users") or []
    }
    events = []
    for post in payload.get("data") or []:
        author = users.get(str(post.get("author_id"))) or {}
        username = author.get("username") or ""
        item = {
            "id": post.get("id"),
            "text": post.get("text"),
            "created_at": post.get("created_at"),
            "author_username": username,
            "url": f"https://x.com/{username}/status/{post.get('id')}" if username else "",
            "source": source,
            "source_type": "x",
            "public_metrics": post.get("public_metrics") or {},
            "entities": _cashtags(post),
        }
        events.append(event_from_payload(item))
    return events


def _cashtags(post: dict) -> list[str]:
    entities = post.get("entities") or {}
    tags = []
    for cashtag in entities.get("cashtags") or []:
        tag = str(cashtag.get("tag") or "").upper()
        if tag:
            tags.append(tag)
    return tags


def ingest_x_payload(store, payload: dict, source: str = "X API") -> dict[str, int]:
    inserted = duplicates = 0
    for event in events_from_x_payload(payload, source=source):
        # Reuse newsflow near-duplicate handling through payload shape.
        result = ingest_payload(
            store,
            {
                "id": event.metadata.get("post_id"),
                "text": event.body or event.title,
                "created_at": event.published_at,
                "author_username": event.metadata.get("author"),
                "url": event.url,
                "source": source,
                "source_type": "x",
                "entities": event.entities,
                "public_metrics": event.metadata.get("metrics") or {},
            },
        )
        _event, was_inserted, _status = result
        inserted += int(was_inserted)
        duplicates += int(not was_inserted)
    return {"inserted": inserted, "duplicates": duplicates, "seen": inserted + duplicates}


def newest_id(payload: dict) -> str:
    meta = payload.get("meta") or {}
    if meta.get("newest_id"):
        return str(meta["newest_id"])
    ids = [str(post.get("id")) for post in payload.get("data") or [] if post.get("id")]
    return max(ids, key=lambda value: int(value)) if ids else ""
