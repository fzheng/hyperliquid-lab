"""策略接口。训练算法时只改这里：实现 signal(prices) -> -1/0/1。

signal 返回：1 做多，-1 做空（本实验默认只做多/空仓，可自行扩展），0 空仓/无信号。
prices 是最近收盘价序列（旧 -> 新）。
"""
from collections import deque

import config


class MovingAverageCross:
    """均线交叉示例：快线上穿慢线做多，下穿则平仓。纯教学，无收益承诺。"""

    def __init__(self, fast=config.MA_FAST, slow=config.MA_SLOW):
        self.fast = fast
        self.slow = slow
        self.prices = deque(maxlen=slow + 5)
        self.position = 0  # 0 空仓，1 持有

    def update(self, price):
        self.prices.append(price)

    def signal(self):
        if len(self.prices) < self.slow:
            return 0
        prices = list(self.prices)
        fast_ma = sum(prices[-self.fast:]) / self.fast
        slow_ma = sum(prices[-self.slow:]) / self.slow
        prev_fast = sum(prices[-self.fast - 1:-1]) / self.fast
        prev_slow = sum(prices[-self.slow - 1:-1]) / self.slow
        if prev_fast <= prev_slow and fast_ma > slow_ma and self.position == 0:
            self.position = 1
            return 1
        if prev_fast >= prev_slow and fast_ma < slow_ma and self.position == 1:
            self.position = 0
            return -1
        return 0


STRATEGIES = {"ma": MovingAverageCross}


# ---- 做市（market making）----
# 改编自 reference/hyperliquid-starter-bots/bots/market_maker.py（MIT）：
# 双边 post-only 报价，带库存倾斜。只借它的报价数学，不抄它的客户端、
# referral、风控——下单、取整、风控仍走我们自己的 hl_client / risk。
# 这只是一个能直接跑的 baseline，没有收益承诺，训练算法时改这里。

def compute_quotes(mid, spread_bps, position_usd, max_position_usd, skew_bps):
    """mid 两侧的 bid/ask。库存倾斜：多仓时整体下移（ask 先成交），空仓时上移。"""
    half = spread_bps / 2 / 10_000
    inventory = max(-1.0, min(1.0, position_usd / max_position_usd)) if max_position_usd > 0 else 0.0
    shift = -inventory * skew_bps / 10_000
    center = mid * (1 + shift)
    return center * (1 - half), center * (1 + half)


def moved_bps(old, new):
    return float("inf") if not old else abs(new - old) / old * 10_000


class MarketMaker:
    """做市 baseline：每轮算一对 bid/ask，移动超过阈值才撤单重挂。

    用法：update(mid) 喂价，quotes(position_usd) 取报价，
    needs_requote(bid, ask) 判断是否要重挂。position 由 main.py
    从交易所/纸上引擎同步进来，这里只记报价状态，不碰订单。
    """

    def __init__(self, spread_bps=config.MM_SPREAD_BPS, skew_bps=config.MM_SKEW_BPS,
                 requote_bps=config.MM_REQUOTE_BPS,
                 max_position_usd=config.MM_MAX_POSITION_USD):
        self.spread_bps = spread_bps
        self.skew_bps = skew_bps
        self.requote_bps = requote_bps
        self.max_position_usd = max_position_usd
        self.mid = None
        self.last_bid = None
        self.last_ask = None
        # paper 模式的待成交挂单（testnet/live 走交易所真实挂单）
        self.paper_bid = None
        self.paper_ask = None

    def update(self, price):
        self.mid = price

    def quotes(self, position_usd):
        if self.mid is None:
            return None, None
        return compute_quotes(self.mid, self.spread_bps, position_usd,
                              self.max_position_usd, self.skew_bps)

    def needs_requote(self, bid, ask):
        return (moved_bps(self.last_bid, bid) >= self.requote_bps
                or moved_bps(self.last_ask, ask) >= self.requote_bps)

    def mark_quoted(self, bid, ask):
        self.last_bid, self.last_ask = bid, ask

    def signal(self):
        # 做市不走均线那条 signal 路径，main.py 会单独处理 mm；
        # 留这个方法只是为了接口统一，返回 0 表示“无方向信号”。
        return 0


STRATEGIES["mm"] = MarketMaker
