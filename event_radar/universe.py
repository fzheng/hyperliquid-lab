from __future__ import annotations

"""Aoying-system default universe.

These are event-transmission nodes, not recommendations and not email-derived
setups. Crypto event beta is discovered dynamically from exchange
announcements, Hyperliquid universe diffs, funding/OI anomalies, news, and X.
"""

CRYPTO_MAJORS = ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE"]

EQUITY_EVENT_NODES = [
    "NVDA",
    "AVGO",
    "MU",
    "SNDK",
    "TSLA",
    "COIN",
    "MSTR",
    "META",
    "MSFT",
    "AMZN",
    "GOOGL",
    "PLTR",
]

EQUITY_INDEX_NODES = ["SMH", "QQQ", "SPY"]
MACRO_NODES = ["FED", "CPI", "PPI", "PCE", "NFP", "TLT", "GLD"]

DEFAULT_CRYPTO_COINS = CRYPTO_MAJORS
DEFAULT_EQUITY_WATCHLIST = EQUITY_EVENT_NODES


def universe_summary() -> dict[str, list[str]]:
    return {
        "crypto_majors": CRYPTO_MAJORS,
        "equity_event_nodes": EQUITY_EVENT_NODES,
        "equity_index_nodes": EQUITY_INDEX_NODES,
        "macro_nodes": MACRO_NODES,
    }
