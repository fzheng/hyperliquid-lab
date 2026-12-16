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


DEFAULT_WATCH_ACCOUNTS = ['federalreserve', 'secgov', 'BLS_gov', 'binance', 'okx', 'coinbase', 'HyperliquidX', 'DeItaone', 'FirstSquawk', 'NickTimiraos', 'KobeissiLetter', 'tier10k', 'elonmusk', 'nvidia', 'sama', 'thankUcrypto', 'WuBlockchain', 'unusual_whales']


def load_accounts(path: str | Path | None = None) -> list[str]:
    env_accounts = os.environ.get("X_WATCH_ACCOUNTS", "")
    if env_accounts.strip():
        return _clean_accounts(env_accounts.split(","))
    accounts_path = Path(path) if path else DEFAULT_ACCOUNTS_FILE
    if not accounts_path.exists():
        return list(DEFAULT_WATCH_ACCOUNTS)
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
        "user_token_configured": bool(
            os.environ.get("X_USER_ACCESS_TOKEN") or DEFAULT_OAUTH_FILE.exists()
        ),
        "oauth_token_file": str(DEFAULT_OAUTH_FILE),
        "client_id_configured": bool(os.environ.get("X_CLIENT_ID")),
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


# ---- OAuth 2.0 Authorization Code + PKCE (home timeline) ----

import base64
import hashlib
import secrets
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

DEFAULT_OAUTH_FILE = PROJECT_ROOT / "data" / "x_oauth.json"
DEFAULT_PENDING_FILE = PROJECT_ROOT / "data" / "x_oauth_pending.json"
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8765/callback"
DEFAULT_SCOPES = "tweet.read users.read follows.read offline.access"
AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"


def _write_private_json(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def load_oauth_tokens(path: str | Path | None = None) -> dict[str, Any]:
    token_path = Path(path) if path else DEFAULT_OAUTH_FILE
    if not token_path.exists():
        return {}
    try:
        return json.loads(token_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_oauth_tokens(tokens: dict[str, Any], path: str | Path | None = None) -> Path:
    data = dict(tokens)
    if data.get("expires_in") and not data.get("expires_at"):
        data["expires_at"] = int(time.time()) + int(data["expires_in"])
    data["saved_at"] = int(time.time())
    return _write_private_json(Path(path) if path else DEFAULT_OAUTH_FILE, data)


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def build_authorize_url(
    *,
    client_id: str = "",
    redirect_uri: str = "",
    scopes: str = DEFAULT_SCOPES,
    pending_path: str | Path | None = None,
) -> dict[str, str]:
    client_id = client_id or os.environ.get("X_CLIENT_ID", "")
    redirect_uri = redirect_uri or os.environ.get("X_REDIRECT_URI", DEFAULT_REDIRECT_URI)
    if not client_id:
        raise XApiError("set X_CLIENT_ID in local .env before x-auth-login")
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    pending = {
        "state": state,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "scopes": scopes,
        "created_at": int(time.time()),
    }
    _write_private_json(Path(pending_path) if pending_path else DEFAULT_PENDING_FILE, pending)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scopes,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return {
        "url": f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}",
        "state": state,
        "redirect_uri": redirect_uri,
        "scopes": scopes,
    }


def _token_request(form: dict[str, str]) -> dict[str, Any]:
    client_id = os.environ.get("X_CLIENT_ID", "")
    client_secret = os.environ.get("X_CLIENT_SECRET", "")
    if not client_id:
        raise XApiError("set X_CLIENT_ID in local .env")
    body = dict(form)
    headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "event-radar/0.1",
        "Accept": "application/json",
    }
    if client_secret:
        basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        headers["Authorization"] = f"Basic {basic}"
    else:
        body["client_id"] = client_id
    request = urllib.request.Request(
        TOKEN_URL,
        data=urllib.parse.urlencode(body).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise XApiError(f"X token HTTP {exc.code}: {detail}") from exc
    except Exception as exc:
        raise XApiError(f"X token request failed: {exc}") from exc


def exchange_code(
    code: str,
    state: str = "",
    *,
    pending_path: str | Path | None = None,
    token_path: str | Path | None = None,
) -> dict[str, Any]:
    pending_file = Path(pending_path) if pending_path else DEFAULT_PENDING_FILE
    if not pending_file.exists():
        raise XApiError("no pending OAuth state; run x-auth-login first")
    pending = json.loads(pending_file.read_text(encoding="utf-8"))
    if state and state != pending.get("state"):
        raise XApiError("OAuth state mismatch; aborting")
    if int(time.time()) - int(pending.get("created_at") or 0) > 900:
        raise XApiError("pending OAuth state expired; run x-auth-login again")
    tokens = _token_request(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": pending["redirect_uri"],
            "code_verifier": pending["code_verifier"],
        }
    )
    save_oauth_tokens(tokens, token_path)
    try:
        pending_file.unlink()
    except OSError:
        pass
    return tokens


def refresh_oauth_tokens(token_path: str | Path | None = None) -> dict[str, Any]:
    tokens = load_oauth_tokens(token_path)
    refresh_token = tokens.get("refresh_token") or os.environ.get("X_REFRESH_TOKEN", "")
    if not refresh_token:
        raise XApiError("no refresh token stored; run x-auth-login with offline.access")
    refreshed = _token_request(
        {"grant_type": "refresh_token", "refresh_token": refresh_token}
    )
    # Refresh tokens rotate: always persist the newest one immediately.
    save_oauth_tokens(refreshed, token_path)
    return refreshed


def current_user_token(*, refresh_if_needed: bool = True) -> str:
    tokens = load_oauth_tokens()
    access_token = tokens.get("access_token") or os.environ.get("X_USER_ACCESS_TOKEN", "")
    expires_at = int(tokens.get("expires_at") or 0)
    if access_token and (not expires_at or expires_at > int(time.time()) + 60):
        return access_token
    if refresh_if_needed and (tokens.get("refresh_token") or os.environ.get("X_REFRESH_TOKEN")):
        return str(refresh_oauth_tokens().get("access_token") or "")
    return access_token


def run_oauth_login(*, redirect_uri: str = "", timeout_seconds: int = 300) -> dict[str, Any]:
    auth = build_authorize_url(redirect_uri=redirect_uri)
    parsed = urllib.parse.urlparse(auth["redirect_uri"])
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise XApiError("local login receiver requires a localhost redirect URI")
    result: dict[str, Any] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            code = (query.get("code") or [""])[0]
            state = (query.get("state") or [""])[0]
            error = (query.get("error") or [""])[0]
            if error:
                result["error"] = error
                body = b"X authorization failed. You can close this tab."
            elif code:
                try:
                    tokens = exchange_code(code, state)
                    result["tokens"] = {
                        "scope": tokens.get("scope"),
                        "expires_in": tokens.get("expires_in"),
                        "has_refresh_token": bool(tokens.get("refresh_token")),
                    }
                    body = b"X authorization saved locally. You can close this tab."
                except Exception as exc:
                    result["error"] = str(exc)
                    body = b"X token exchange failed. Check the terminal."
            else:
                body = b"Waiting for X authorization code."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer((parsed.hostname, parsed.port or 80), Handler)
    server.timeout = timeout_seconds
    print("Open this URL in your browser and authorize:")
    print(auth["url"])
    print(f"Waiting for callback on {auth['redirect_uri']} ...")
    try:
        server.handle_request()
    finally:
        server.server_close()
    if result.get("error"):
        raise XApiError(str(result["error"]))
    if not result.get("tokens"):
        raise XApiError("OAuth callback timed out or returned no code")
    return result["tokens"]
