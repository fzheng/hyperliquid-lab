"""风控：单笔/持仓上限、日亏损熔断、kill switch 文件。"""
import os

import config


class RiskManager:
    def __init__(self, max_notional=None, max_order_notional=None, daily_loss_limit=None):
        self.max_notional = max_notional if max_notional is not None else config.MAX_NOTIONAL
        self.max_order_notional = (
            max_order_notional if max_order_notional is not None else config.MAX_ORDER_NOTIONAL
        )
        self.daily_loss_limit = (
            daily_loss_limit if daily_loss_limit is not None else config.DAILY_LOSS_LIMIT
        )
        self.day_start_equity = None

    def check_order(self, coin, size, price, current_position):
        """下单前检查，返回 (ok, reason)。size 可带符号：正数买入、负数卖出。"""
        notional = abs(size) * price
        if notional < 10.0:
            return False, f"单笔名义 {notional:.2f} 低于 Hyperliquid 最小值 $10"
        if notional > self.max_order_notional:
            return False, f"单笔名义 {notional:.2f} 超过上限 {self.max_order_notional}"
        new_notional = abs((current_position + size) * price)
        if new_notional > self.max_notional:
            return False, f"持仓名义 {new_notional:.2f} 超过上限 {self.max_notional}"
        return True, ""

    def check_daily_loss(self, equity):
        """日亏损熔断：首次调用记下起点，跌超限额返回 False。"""
        if self.day_start_equity is None:
            self.day_start_equity = equity
            return True
        if self.day_start_equity - equity > self.daily_loss_limit:
            return False
        return True


def kill_switch_active():
    return os.path.exists(config.KILL_SWITCH_FILE)
