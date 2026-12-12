"""拉 K 线存 CSV，给算法训练用。不需要任何密钥。

用法：
    python data_collector.py --coins BTC ETH SOL --days 30 --interval 1h
输出 data/BTC_1h.csv 等，列：t,T,o,c,h,l,v,n
"""
import argparse
import csv
import os
import time

import config
from hl_client import HyperliquidClient


def fetch_and_save(client, coin, interval, days, out_dir="data"):
    os.makedirs(out_dir, exist_ok=True)
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - days * 24 * 3600 * 1000
    candles = client.candles(coin, interval, start_ms, end_ms)
    path = os.path.join(out_dir, f"{coin}_{interval}.csv")
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["t", "T", "o", "c", "h", "l", "v", "n"])
        writer.writeheader()
        for c in candles:
            writer.writerow({k: c.get(k) for k in ["t", "T", "o", "c", "h", "l", "v", "n"]})
    print(f"{coin} {interval}: {len(candles)} 根 K 线 -> {path}")
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--coins", nargs="+", default=["BTC", "ETH", "SOL"])
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--interval", default="1h")
    args = parser.parse_args()

    # 训练数据读主网（公开数据，无需登录）
    client = HyperliquidClient(testnet=False)
    for coin in args.coins:
        fetch_and_save(client, coin, args.interval, args.days)


if __name__ == "__main__":
    main()
