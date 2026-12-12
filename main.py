"""主循环：行情 -> 策略 -> 风控 -> 下单。

    python main.py --mode paper --coin BTC --strategy ma     # 默认，模拟成交
    python main.py --mode paper --coin BTC --strategy mm     # 做市 baseline
    python main.py --mode testnet --coin BTC --strategy ma   # testnet 真实订单
    python main.py --mode live --coin BTC --strategy ma      # 主网真钱，见下方警告

paper 模式读主网实时行情、本地模拟成交，不需要钱包。
testnet 模式需要 .env 里的 HL_MAIN_ADDRESS + HL_AGENT_PRIVATE_KEY。

⚠️ live 模式是真钱。启动前必须全部满足：
  1. .env 里 HL_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK（否则拒绝启动）
  2. HL_MAIN_ADDRESS + HL_AGENT_PRIVATE_KEY 已设置（agent wallet 只交易、不能提现）
  3. 账户里已有 USDC（Hyperliquid 主网经 Arbitrum 桥充值）
  4. 该币种无既有持仓，除非 HL_ALLOW_EXISTING_POSITION=true
启动后每轮都会把交易所实际持仓和本地记录对账，对不上立即停机。
停机方法：新建 kill.switch 文件，或 Ctrl+C；失联超时由 dead man's switch 自动撤单。
"""
import argparse
import csv
import logging
import os
import time

import config
from hl_client import HyperliquidClient, MarketDataStream, PaperEngine, round_size_down
from risk import RiskManager, kill_switch_active
from strategies import STRATEGIES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def log_live_trade(row):
    os.makedirs(os.path.dirname(config.LIVE_TRADE_LOG), exist_ok=True)
    exists = os.path.exists(config.LIVE_TRADE_LOG)
    with open(config.LIVE_TRADE_LOG, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["ts", "coin", "side", "size", "price", "result"])
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def live_preflight(client, coin):
    """live 启动前检查，任何一项不过都拒绝启动（抛错退出，不下单）。"""
    if config.LIVE_CONFIRM != config.LIVE_CONFIRM_PHRASE:
        raise SystemExit(
            "live 模式拒绝启动：请在 .env 里设置 "
            "HL_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK（真钱确认）"
        )
    if client.exchange is None:
        raise SystemExit("live 模式需要 .env 里的 HL_MAIN_ADDRESS + HL_AGENT_PRIVATE_KEY")
    state = client.user_state()
    margin = state.get("marginSummary", {})
    account_value = float(margin.get("accountValue", 0))
    logger.info("账户总价值: %.2f USDC，可用: %.2f USDC",
                account_value, float(margin.get("withdrawable", 0)))
    if account_value <= 0:
        raise SystemExit("账户里没有资金，请先在 Hyperliquid 主网充值 USDC 再启动")
    existing = client.get_position(coin)
    if existing != 0 and not config.ALLOW_EXISTING_POSITION:
        raise SystemExit(
            f"{coin} 已有持仓 {existing}，为防策略与既有仓位冲突已拒绝启动；"
            "确认无误后设置 HL_ALLOW_EXISTING_POSITION=true 再启动"
        )
    lev = client.set_leverage(coin, config.LEVERAGE)
    logger.info("杠杆设为 %sx：%s", config.LEVERAGE, lev)
    client.arm_dead_mans_switch(config.DMS_INTERVAL_S)
    logger.info("dead man's switch 已设置（%s 秒无重设则自动撤单）", config.DMS_INTERVAL_S)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default=config.MODE, choices=["paper", "testnet", "live"])
    parser.add_argument("--coin", default=config.COIN)
    parser.add_argument("--strategy", default="ma", choices=list(STRATEGIES))
    args = parser.parse_args()

    mode, coin = args.mode, args.coin
    logger.info("启动：mode=%s coin=%s strategy=%s", mode, coin, args.strategy)

    is_live = mode == "live"
    client = HyperliquidClient(testnet=(mode != "live"),
                               main_address=config.MAIN_ADDRESS or None,
                               agent_key=config.AGENT_PRIVATE_KEY or None)
    if mode in ("testnet", "live") and client.exchange is None:
        raise SystemExit(f"{mode} 模式需要 .env 里的 HL_MAIN_ADDRESS + HL_AGENT_PRIVATE_KEY")
    if is_live:
        live_preflight(client, coin)

    strategy = STRATEGIES[args.strategy]()
    if is_live:
        risk = RiskManager(config.LIVE_MAX_NOTIONAL, config.LIVE_MAX_ORDER_NOTIONAL,
                           config.LIVE_DAILY_LOSS_LIMIT)
        logger.info("实盘限额：单笔 ≤%.0f，持仓 ≤%.0f，日亏损熔断 %.0f USDC",
                    config.LIVE_MAX_ORDER_NOTIONAL, config.LIVE_MAX_NOTIONAL,
                    config.LIVE_DAILY_LOSS_LIMIT)
    else:
        risk = RiskManager()
    paper = PaperEngine() if mode == "paper" else None
    latest_mids = {}

    def on_mids(mids):
        latest_mids.clear()
        latest_mids.update(mids)

    if mode == "paper":
        ws_url = config.MAINNET_WS_URL
    elif mode == "testnet":
        ws_url = config.TESTNET_WS_URL
    else:
        ws_url = config.MAINNET_WS_URL
    stream = MarketDataStream(ws_url, on_mids)
    stream.start()

    last_dms_arm = time.time()
    tracked_position = 0.0  # 本程序建立的持仓（live 下每轮与交易所对账）
    try:
        while True:
            if kill_switch_active():
                logger.warning("kill.switch 存在，停机")
                break
            mid = latest_mids.get(coin)
            if mid is None:
                time.sleep(1)
                continue

            if is_live:
                # 对账：交易所实际持仓必须等于本地记录，否则停机。
                # 做市（mm）例外：挂单随时可能被动成交，交易所是唯一事实来源，
                # 所以每轮直接同步实际持仓，不把成交当成“对不上”。
                actual = client.get_position(coin)
                if args.strategy == "mm":
                    if abs(actual - tracked_position) > 1e-9:
                        logger.info("做市成交同步：持仓 %.6f -> %.6f", tracked_position, actual)
                        tracked_position = actual
                elif abs(actual - tracked_position) > 1e-9:
                    logger.error("持仓对不上：交易所 %.6f vs 本地 %.6f，停机",
                                 actual, tracked_position)
                    break
                equity = float(client.user_state()["marginSummary"]["accountValue"])
                if not risk.check_daily_loss(equity):
                    logger.warning("触发日亏损熔断，撤单并停机。equity=%.2f", equity)
                    client.cancel_all(coin)
                    break
            elif paper is not None:
                equity = paper.equity(latest_mids)
                if not risk.check_daily_loss(equity):
                    logger.warning("触发日亏损熔断，停机。equity=%.2f", equity)
                    break

            # ---- 做市分支：不走均线 signal 路径，直接挂双边 post-only 报价 ----
            if args.strategy == "mm":
                if mode == "paper":
                    pos = paper.positions.get(coin, 0.0)
                    # paper 模拟成交：mid 穿过挂单价即按挂单价成交
                    if strategy.paper_bid is not None and mid <= strategy.paper_bid[0]:
                        px, sz = strategy.paper_bid
                        res = paper.market_order(coin, True, sz, px)
                        logger.info("PAPER MM fill BUY %.4f %s @ %.2f -> %s", sz, coin, px, res["status"])
                        strategy.paper_bid = None
                        pos = paper.positions.get(coin, 0.0)
                    if strategy.paper_ask is not None and mid >= strategy.paper_ask[0]:
                        px, sz = strategy.paper_ask
                        res = paper.market_order(coin, False, sz, px)
                        logger.info("PAPER MM fill SELL %.4f %s @ %.2f -> %s", sz, coin, px, res["status"])
                        strategy.paper_ask = None
                        pos = paper.positions.get(coin, 0.0)
                elif mode == "testnet":
                    pos = client.get_position(coin)
                else:
                    pos = tracked_position
                strategy.update(mid)
                bid, ask = strategy.quotes(pos * mid)
                if bid is not None and strategy.needs_requote(bid, ask):
                    decimals = client.sz_decimals(coin) if mode != "paper" else 4
                    if mode != "paper":
                        client.cancel_all(coin)
                    strategy.paper_bid = strategy.paper_ask = None
                    for is_buy, px in ((True, bid), (False, ask)):
                        size = round_size_down(config.MM_ORDER_USD / px, decimals)
                        ok, reason = risk.check_order(coin, size if is_buy else -size, px, pos)
                        if not ok:
                            logger.warning("做市风控拦截 %s：%s", "BUY" if is_buy else "SELL", reason)
                            continue
                        if mode == "paper":
                            if is_buy:
                                strategy.paper_bid = (px, size)
                            else:
                                strategy.paper_ask = (px, size)
                        else:
                            res = client.place_limit(coin, is_buy, size, px, tif="Alo")
                            logger.info("MM %s %.4f %s @ %.2f -> %s",
                                        "BUY" if is_buy else "SELL", size, coin, px, res)
                            if is_live:
                                log_live_trade({"ts": int(time.time()), "coin": coin,
                                                "side": "mm-buy" if is_buy else "mm-sell",
                                                "size": size, "price": px, "result": str(res)})
                    strategy.mark_quoted(bid, ask)
                    logger.info("MM mid %.2f | pos $%.2f | quotes %.2f / %.2f", mid, pos * mid, bid, ask)
                if is_live and time.time() - last_dms_arm > config.DMS_INTERVAL_S / 2:
                    client.arm_dead_mans_switch(config.DMS_INTERVAL_S)
                    last_dms_arm = time.time()
                time.sleep(config.POLL_INTERVAL_S)
                continue

            strategy.update(mid)
            sig = strategy.signal()

            if sig != 0:
                decimals = client.sz_decimals(coin) if is_live else 4
                size = round_size_down(
                    config.LIVE_MAX_ORDER_NOTIONAL / mid if is_live
                    else config.MAX_ORDER_NOTIONAL / mid, decimals)
                pos = tracked_position if is_live else paper.positions.get(coin, 0.0)
                ok, reason = risk.check_order(coin, size, mid, pos)
                if not ok:
                    logger.warning("风控拦截：%s", reason)
                elif mode == "paper":
                    res = paper.market_order(coin, sig == 1, size, mid)
                    logger.info("PAPER %s %.4f %s @ %.2f -> %s", coin,
                                size, "BUY" if sig == 1 else "SELL", mid, res["status"])
                elif mode == "testnet":
                    res = client.place_limit(coin, sig == 1, size, mid)
                    logger.info("TESTNET order -> %s", res)
                else:
                    # live：限价 GTC；做多买入、平仓用 reduce-only IOC（见 close 逻辑）
                    if sig == 1 and tracked_position == 0:
                        res = client.place_limit(coin, True, size, mid)
                        logger.info("LIVE BUY %.4f %s @ %.2f -> %s", size, coin, mid, res)
                        log_live_trade({"ts": int(time.time()), "coin": coin, "side": "buy",
                                        "size": size, "price": mid, "result": str(res)})
                        tracked_position = size
                    elif sig == -1 and tracked_position > 0:
                        res = client.close_position_market(coin, tracked_position, mid)
                        logger.info("LIVE SELL %.4f %s @ %.2f -> %s",
                                    tracked_position, coin, mid, res)
                        log_live_trade({"ts": int(time.time()), "coin": coin, "side": "sell",
                                        "size": tracked_position, "price": mid,
                                        "result": str(res)})
                        tracked_position = 0.0
                    else:
                        logger.info("信号 %s 与当前持仓一致，忽略", sig)

            if is_live and time.time() - last_dms_arm > config.DMS_INTERVAL_S / 2:
                client.arm_dead_mans_switch(config.DMS_INTERVAL_S)
                last_dms_arm = time.time()
            time.sleep(config.POLL_INTERVAL_S)
    except KeyboardInterrupt:
        logger.info("手动停止")
    finally:
        stream.stop()
        if mode in ("testnet", "live") and client.exchange is not None:
            # 做市退出时撤掉所有挂单，不留裸报价；均线策略不自动撤单（原有行为不变）
            if args.strategy == "mm":
                try:
                    client.cancel_all(coin)
                    logger.info("做市退出：已撤掉 %s 的挂单", coin)
                except Exception as e:
                    logger.warning("做市退出撤单失败：%s", e)
            try:
                client.disarm_dead_mans_switch()
            except Exception as e:
                logger.warning("解除 dead man's switch 失败：%s", e)


if __name__ == "__main__":
    main()
