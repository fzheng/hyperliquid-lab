# Daily automation / 每日自动跑

一次定时运行 = ingest + liquidation/basis +（full: SEC / exchange / 日历）
+ `watch --once` 告警（去重）+ Aoying 日报 + sample library 导出。
不下单、不读钱包 key。X 抓取只在本地 `.env` 配了 token 时才跑。

## 手动试跑

```bash
cd /Users/admin/Work/hyperliquid-lab
./scripts/daily_aoying.sh --dry-run   # 只看步骤
./scripts/daily_aoying.sh quick       # 快速版
./scripts/daily_aoying.sh full        # 完整版（Nasdaq 日历慢，约几分钟）
```

产物：

- 日报 `data/reports/YYYY-MM-DD-aoying.md`
- 日志 `data/logs/YYYY-MM-DD-daily.log`（保留最近 30 份）
- 样本导出 `data/samples.jsonl` / `data/samples.csv` / `data/sample_library.md`
- 告警 `data/alerts.jsonl`（同事件去重，重启不重复报）

单实例锁 `data/.daily_aoying.lock` 防止两次运行重叠；超过 6 小时的残留锁自动清理。

## macOS launchd（推荐，本地 Mac）

工作日 08:00（盘前）和 17:30（收盘后）各跑一次 full；Mac 睡眠错过的时间点会在唤醒后补跑。

```bash
cd /Users/admin/Work/hyperliquid-lab
mkdir -p data/logs
cp scripts/com.fzheng.aoying-daily.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.fzheng.aoying-daily.plist
launchctl list | grep aoying   # 确认已加载
```

停用：

```bash
launchctl unload ~/Library/LaunchAgents/com.fzheng.aoying-daily.plist
```

克隆路径不是 `/Users/admin/Work/hyperliquid-lab` 时，先改 plist 里的三处路径。

## cron（Linux / 服务器）

```cron
0 8 * * 1-5  cd /path/to/hyperliquid-lab && ./scripts/daily_aoying.sh full
30 17 * * 1-5 cd /path/to/hyperliquid-lab && ./scripts/daily_aoying.sh full
```

注意时区：cron 用机器本地时区；美东时间运行需把机器时区设为 America/New_York 或自行换算。

## 边界

- 自动化只产出报告和告警；ticket 草稿、approve、preflight 仍是人工步骤。
- 数据库在本地 `data/`，不随 git 同步；云端和本地各跑各的，样本不合并。
- 某一步失败只记 WARN 并继续，不会因为 Nasdaq 日历超时丢掉整份日报。
