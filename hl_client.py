"""行情 + 下单封装。

- 行情：原生 WebSocket 直连（自带断线重连），不依赖 SDK 的 ws，避免 SDK ws 的历史坑。
- 只读查询 / testnet 下单：走官方 Python SDK。
- paper 模式：本地模拟撮合引擎，订单按 mid 价成交，只记账不碰链。
"""
import json
import logging
import threading
import time

import websocket

from hyperliquid.exchange import Exchange
from hyperliquid.info import Info
from hyperliquid.utils import constants

logger = logging.getLogger(__name__)

MIN_NOTIONAL_USD = 10.0  # Hyperliquid 永续最小名义 $10


def round_price(price, sz_decimals, is_spot=False):
    """价格取整：最多 5 位有效数字，且小数位不超过 (6 - szDecimals)。

    Hyperliquid 拒单最常见的原因就是价格精度超限（例如 BTC mid 48960.5 是 6 位
    有效数字，直接下单会被拒）。规则来自官方文档 "Tick and lot size"。
    """
    if price <= 0:
        raise ValueError(f"price must be positive, got {price}")
    if price >= 10**5 and float(price).is_integer():
        return float(price)
    sig = float(f"{price:.5g}")
    max_decimals = max((8 if is_spot else 6) - sz_decimals, 0)
    return round(sig, max_decimals)


def round_size_down(size, sz_decimals):
    """数量向下取整到 lot size，避免超过预期仓位。"""
    import math

    factor = 10**sz_decimals
    return math.floor(abs(size) * factor + 1e-9) / factor


class MarketDataStream:
    """订阅 allMids，断线自动重连。回调收到 {coin: mid(float)}。"""

    def __init__(self, ws_url, on_mids, reconnect_delay_s=5):
        self.ws_url = ws_url
        self.on_mids = on_mids
        self.reconnect_delay_s = reconnect_delay_s
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            try:
                ws = websocket.create_connection(self.ws_url, timeout=10)
                ws.send(json.dumps({"method": "subscribe", "subscription": {"type": "allMids"}}))
                logger.info("WS connected: %s", self.ws_url)
                while not self._stop.is_set():
                    msg = json.loads(ws.recv())
                    if msg.get("channel") == "allMids" and "data" in msg:
                        mids = msg["data"].get("mids", {})
                        self.on_mids({k: float(v) for k, v in mids.items()})
            except Exception as e:  # 断线、超时都走重连
                logger.warning("WS dropped (%s), reconnecting in %ss", e, self.reconnect_delay_s)
                time.sleep(self.reconnect_delay_s)


class HyperliquidClient:
    """Info（只读）+ Exchange（testnet 下单）的薄封装。"""

    def __init__(self, testnet=True, main_address=None, agent_key=None):
        self.base_url = constants.TESTNET_API_URL if testnet else constants.MAINNET_API_URL
        self.info = Info(self.base_url, skip_ws=True)
        self.exchange = None
        self.main_address = main_address
        if agent_key and main_address:
            from eth_account import Account

            wallet = Account.from_key(agent_key)
            # agent wallet 只签名；查余额/持仓永远用主账户地址
            self.exchange = Exchange(wallet, self.base_url, account_address=main_address)

    def all_mids(self):
        return {k: float(v) for k, v in self.info.all_mids().items()}

    def candles(self, coin, interval, start_ms, end_ms):
        """K 线：interval 如 '1h'/'15m'/'1d'，返回 list[dict]，含 o/c/h/l/v/t。"""
        return self.info.candles_snapshot(coin, interval, start_ms, end_ms)

    def user_state(self):
        if not self.main_address:
            raise RuntimeError("MAIN_ADDRESS 未设置")
        return self.info.user_state(self.main_address)

    def open_orders(self):
        if not self.main_address:
            raise RuntimeError("MAIN_ADDRESS 未设置")
        return self.info.open_orders(self.main_address)

    def place_limit(self, coin, is_buy, size, price, tif="Gtc"):
        if self.exchange is None:
            raise RuntimeError("testnet/live 模式需要 HL_AGENT_PRIVATE_KEY + HL_MAIN_ADDRESS")
        px = round_price(price, self.sz_decimals(coin))
        sz = round_size_down(size, self.sz_decimals(coin))
        return self.exchange.order(coin, is_buy, sz, px, {"limit": {"tif": tif}})

    def cancel(self, coin, oid):
        return self.exchange.cancel(coin, oid)

    def cancel_all(self, coin):
        """逐个撤掉该币种所有挂单（没有一键撤单接口时用这个）。"""
        results = []
        for o in self.open_orders():
            if o.get("coin") == coin:
                results.append(self.exchange.cancel(coin, o["oid"]))
        return results

    def set_leverage(self, coin, leverage, is_cross=True):
        return self.exchange.update_leverage(leverage, coin, is_cross)

    def sz_decimals(self, coin):
        """从交易所元数据取该币种的数量小数位，下单数量按此取整。"""
        for asset in self.info.meta().get("universe", []):
            if asset.get("name") == coin:
                return int(asset.get("szDecimals", 4))
        return 4

    def get_position(self, coin):
        """返回当前持仓数量（无仓返回 0.0），正数多仓、负数空仓。"""
        state = self.user_state()
        for pos in state.get("assetPositions", []):
            p = pos.get("position", {})
            if p.get("coin") == coin:
                return float(p.get("szi", 0))
        return 0.0

    def close_position_market(self, coin, size, mid):
        """IOC 限价单平仓（reduce-only），价格穿 0.5% 提高成交概率。"""
        is_buy = size < 0  # 空仓平仓需要买入
        decimals = self.sz_decimals(coin)
        px = round_price(mid * (1.005 if is_buy else 0.995), decimals)
        return self.exchange.order(
            coin, is_buy, round_size_down(size, decimals), px,
            {"limit": {"tif": "Ioc"}}, reduce_only=True,
        )

    def arm_dead_mans_switch(self, seconds_ahead):
        """失联超时自动撤单。触发次数每天上限 10 次，重设间隔别太短。"""
        ts_ms = int((time.time() + seconds_ahead) * 1000)
        return self.exchange.schedule_cancel(ts_ms)

    def disarm_dead_mans_switch(self):
        return self.exchange.schedule_cancel(None)


class PaperEngine:
    """纸上撮合：市价逻辑——买单按当前 mid 成交，记录持仓/现金/逐笔。"""

    def __init__(self, starting_cash=10000.0):
        self.cash = starting_cash
        self.starting_cash = starting_cash
        self.positions = {}  # coin -> size
        self.trades = []  # {ts, coin, side, size, price, notional}
        self.daily_pnl = 0.0

    def market_order(self, coin, is_buy, size, mid):
        notional = size * mid
        if is_buy and notional > self.cash:
            return {"status": "rejected", "reason": "insufficient paper cash"}
        self.positions[coin] = self.positions.get(coin, 0.0) + (size if is_buy else -size)
        self.cash += -notional if is_buy else notional
        trade = {
            "ts": int(time.time()),
            "coin": coin,
            "side": "buy" if is_buy else "sell",
            "size": size,
            "price": mid,
            "notional": notional,
        }
        self.trades.append(trade)
        return {"status": "filled", **trade}

    def equity(self, mids):
        total = self.cash
        for coin, size in self.positions.items():
            total += size * mids.get(coin, 0.0)
        return total

    def pnl(self, mids):
        return self.equity(mids) - self.starting_cash
