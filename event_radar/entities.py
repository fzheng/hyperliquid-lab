from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Relation:
    symbol: str
    channel: str
    strength: float  # 0..1
    sign: int = 1  # direction multiplier relative to the source event


@dataclass(frozen=True)
class Entity:
    symbol: str
    name: str
    aliases: tuple[str, ...]
    asset_type: str
    liquidity: float
    relations: tuple[Relation, ...] = ()


def rel(symbol: str, channel: str, strength: float, sign: int = 1) -> Relation:
    return Relation(symbol=symbol, channel=channel, strength=strength, sign=sign)


ENTITIES: dict[str, Entity] = {
    "NVDA": Entity(
        "NVDA", "NVIDIA", ("NVIDIA", "Jensen Huang"), "equity", 1.0,
        (rel("AVGO", "AI accelerator read-through", .72), rel("MU", "HBM/memory demand", .78),
         rel("SNDK", "storage/NAND read-through", .58), rel("SMH", "semiconductor beta", .86),
         rel("QQQ", "index weight", .55)),
    ),
    "AVGO": Entity(
        "AVGO", "Broadcom", ("Broadcom",), "equity", .96,
        (rel("NVDA", "AI networking/custom silicon read-through", .68),
         rel("SMH", "semiconductor beta", .82), rel("QQQ", "index weight", .45)),
    ),
    "MU": Entity(
        "MU", "Micron", ("Micron",), "equity", .94,
        (rel("SNDK", "memory pricing", .72), rel("NVDA", "HBM supply chain", .55),
         rel("SMH", "semiconductor beta", .76)),
    ),
    "SNDK": Entity(
        "SNDK", "SanDisk", ("SanDisk",), "equity", .82,
        (rel("MU", "memory pricing", .68), rel("SMH", "semiconductor beta", .62)),
    ),
    "SMH": Entity("SMH", "Semiconductor ETF", ("semiconductor ETF",), "etf", .95,
                  (rel("NVDA", "largest constituent beta", .8), rel("AVGO", "constituent beta", .65))),
    "QQQ": Entity("QQQ", "Nasdaq-100 ETF", ("Nasdaq-100", "Nasdaq 100"), "etf", 1.0,
                  (rel("NVDA", "index constituent", .55), rel("MSFT", "index constituent", .5),
                   rel("META", "index constituent", .45))),
    "MSFT": Entity("MSFT", "Microsoft", ("Microsoft",), "equity", 1.0,
                   (rel("QQQ", "index weight", .58), rel("NVDA", "AI capex read-through", .52))),
    "META": Entity("META", "Meta Platforms", ("Meta Platforms", "Facebook", "Instagram"), "equity", .98,
                   (rel("QQQ", "index weight", .5), rel("NVDA", "AI capex read-through", .48))),
    "AMZN": Entity("AMZN", "Amazon", ("Amazon", "AWS"), "equity", .99,
                   (rel("QQQ", "index weight", .48), rel("NVDA", "AI capex read-through", .42))),
    "GOOGL": Entity("GOOGL", "Alphabet", ("Alphabet", "Google"), "equity", .99,
                    (rel("QQQ", "index weight", .5), rel("NVDA", "AI capex read-through", .44))),
    "TSLA": Entity("TSLA", "Tesla", ("Tesla", "Elon Musk"), "equity", .99,
                   (rel("DOGE", "Musk-linked sentiment", .62), rel("QQQ", "index weight", .42))),
    "DOGE": Entity("DOGE", "Dogecoin", ("Dogecoin",), "crypto", .9,
                   (rel("BTC", "crypto beta", .55), rel("ETH", "crypto beta", .48))),
    "BTC": Entity("BTC", "Bitcoin", ("Bitcoin",), "crypto", 1.0,
                  (rel("ETH", "crypto beta", .82), rel("SOL", "crypto beta", .68),
                   rel("HYPE", "perp venue beta", .58), rel("COIN", "crypto equity beta", .66),
                   rel("MSTR", "treasury-company beta", .74))),
    "ETH": Entity("ETH", "Ethereum", ("Ethereum",), "crypto", .99,
                  (rel("BTC", "crypto beta", .78), rel("SOL", "smart-contract beta", .66),
                   rel("HYPE", "perp venue beta", .55), rel("COIN", "crypto equity beta", .55))),
    "SOL": Entity("SOL", "Solana", ("Solana",), "crypto", .94,
                  (rel("BTC", "crypto beta", .62), rel("ETH", "smart-contract beta", .62),
                   rel("HYPE", "perp venue beta", .48))),
    "HYPE": Entity("HYPE", "Hyperliquid", ("Hyperliquid",), "crypto", .88,
                   (rel("BTC", "crypto beta", .55), rel("ETH", "crypto beta", .5))),
    "COIN": Entity("COIN", "Coinbase", ("Coinbase",), "equity", .93,
                   (rel("BTC", "crypto beta", .68), rel("ETH", "crypto beta", .58))),
    "MSTR": Entity("MSTR", "Strategy", ("MicroStrategy", "Strategy"), "equity", .9,
                   (rel("BTC", "Bitcoin treasury beta", .86),)),
    "SPY": Entity("SPY", "S&P 500 ETF", ("S&P 500", "S and P 500"), "etf", 1.0,
                  (rel("QQQ", "equity beta", .72),)),
    "TLT": Entity("TLT", "Long Treasury ETF", ("long-term Treasury", "20+ Year Treasury"), "etf", .96,
                  (rel("QQQ", "duration/rates transmission", .58, -1), rel("BTC", "liquidity transmission", .42, -1))),
    "GLD": Entity("GLD", "Gold ETF", ("gold price", "spot gold"), "etf", .96,
                  (rel("BTC", "hard-asset narrative", .35),)),
    "FED": Entity("FED", "Federal Reserve", ("Federal Reserve", "FOMC", "Jerome Powell"), "macro", 1.0,
                  (rel("QQQ", "rates/liquidity", .78), rel("BTC", "liquidity", .62),
                   rel("TLT", "rates", .82), rel("GLD", "real yields", .55, -1))),
    "CPI": Entity("CPI", "Consumer Price Index", ("Consumer Price Index", "inflation report"), "macro", 1.0,
                  (rel("QQQ", "rates expectations", .72, -1), rel("BTC", "liquidity expectations", .55, -1),
                   rel("TLT", "rates expectations", .78, -1))),
    "PLTR": Entity("PLTR", "Palantir", ("Palantir",), "equity", .92,
                   (rel("QQQ", "AI software beta", .46), rel("NVDA", "AI demand read-through", .4))),
    "XRP": Entity("XRP", "XRP", ("Ripple",), "crypto", .9,
                   (rel("BTC", "crypto beta", .58), rel("ETH", "crypto beta", .5))),
    "PPI": Entity("PPI", "Producer Price Index", ("Producer Price Index",), "macro", 1.0,
                  (rel("QQQ", "rates expectations", .62, -1), rel("TLT", "rates expectations", .7, -1))),
    "PCE": Entity("PCE", "PCE Price Index", ("PCE price index", "personal consumption expenditures"), "macro", 1.0,
                  (rel("QQQ", "Fed reaction function", .74, -1), rel("BTC", "liquidity expectations", .56, -1),
                   rel("TLT", "rates expectations", .8, -1))),
    "NFP": Entity("NFP", "Nonfarm Payrolls", ("nonfarm payrolls", "jobs report", "employment report"), "macro", 1.0,
                  (rel("QQQ", "growth/rates tradeoff", .66), rel("BTC", "liquidity expectations", .5),
                   rel("TLT", "rates expectations", .72, -1))),
}


def match_entities(text: str) -> list[str]:
    """Match company names and unambiguous $TICKER / standalone tickers."""
    found: list[str] = []
    for symbol, entity in ENTITIES.items():
        patterns = [rf"\${re.escape(symbol)}\b"]
        # Standalone tickers are useful in headlines, but avoid common words.
        if symbol not in {"META", "COIN", "FED", "CPI", "GLD"}:
            patterns.append(rf"\b{re.escape(symbol)}\b")
        patterns.extend(rf"\b{re.escape(alias)}\b" for alias in entity.aliases)
        if any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns):
            found.append(symbol)
    return sorted(set(found))


def liquidity_for(symbols: list[str]) -> float:
    values = [ENTITIES[s].liquidity for s in symbols if s in ENTITIES]
    return sum(values) / len(values) if values else 0.45


def transmission_paths(symbols: list[str]) -> list[dict]:
    """Return direct and second-order exposures, strongest first."""
    best: dict[str, dict] = {}
    for source in symbols:
        entity = ENTITIES.get(source)
        if entity is None:
            continue
        candidates = [
            {
                "symbol": source,
                "source": source,
                "channel": "direct",
                "strength": 1.0,
                "sign": 1,
                "liquidity": entity.liquidity,
            }
        ]
        for relation in entity.relations:
            target = ENTITIES.get(relation.symbol)
            candidates.append(
                {
                    "symbol": relation.symbol,
                    "source": source,
                    "channel": relation.channel,
                    "strength": relation.strength,
                    "sign": relation.sign,
                    "liquidity": target.liquidity if target else 0.5,
                }
            )
        for candidate in candidates:
            current = best.get(candidate["symbol"])
            if current is None or candidate["strength"] > current["strength"]:
                best[candidate["symbol"]] = candidate
    return sorted(best.values(), key=lambda x: (x["strength"], x["liquidity"]), reverse=True)
