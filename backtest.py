"""离线回测：用 data_collector 拉好的 CSV 跑策略。

用法：
    python backtest.py --file data/BTC_1h.csv --strategy ma
注意：这是简化回测（收盘价成交、无滑点、无手续费），结果只用于比较策略
思路，不能当作收益预测。评估时把数据分成 in-sample / out-of-sample 两段。
"""
import argparse
import csv

from strategies import STRATEGIES


def load_closes(path):
    with open(path) as f:
        return [float(row["c"]) for row in csv.DictReader(f)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--strategy", default="ma", choices=list(STRATEGIES))
    args = parser.parse_args()

    closes = load_closes(args.file)
    strategy = STRATEGIES[args.strategy]()
    cash, position, trades = 10000.0, 0.0, []
    for price in closes:
        strategy.update(price)
        sig = strategy.signal()
        if sig == 1 and position == 0:
            position = cash / price  # 全仓买入（实验简化，实盘不要这样做）
            cash = 0.0
            trades.append(("buy", price))
        elif sig == -1 and position > 0:
            cash = position * price
            position = 0.0
            trades.append(("sell", price))
    equity = cash + position * closes[-1]
    print(f"回测区间：{len(closes)} 根 K 线，交易 {len(trades)} 次")
    print(f"起始 10000 -> 期末 {equity:.2f}，收益率 {(equity / 10000 - 1) * 100:.2f}%")
    print("注意：无滑点、无手续费、无资金费率，仅供策略思路比较。")


if __name__ == "__main__":
    main()
