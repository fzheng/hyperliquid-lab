# Hyperliquid Lab + 熬鹰事件雷达

两部分：`event_radar/` 是熬鹰式事件驱动交易研究层（热点/注意力/传导/regime/crowded/票据/样本，
**没有下单代码**）；repo 根目录是 Hyperliquid 实验平台（paper/testnet/live 三种模式）。
其他 agent 或新接手的人先读 [`AGENTS.md`](AGENTS.md)（how to run + 硬边界）。

## Hyperliquid lab 三种模式

| 模式 | 说明 | 需要什么 |
|---|---|---|
| `paper`（默认） | 读主网实时行情，订单在本地模拟撮合，训练算法、回测、记日志 | 什么都不需要 |
| `testnet` | 在 Hyperliquid testnet 下真实订单，资金是水龙头领的 mock USDC | testnet 钱包 + agent wallet |
| `live` | 主网实盘，硬风控门控：确认短语、默认 $100 单笔 / $500 仓位 / $50 日亏 halt / 1x leverage、agent wallet、dead man's switch | 明确批准 + 本地 `.env` 配置；本项目至今未下真实订单、未用真实私钥 |

注意：testnet 水龙头只给**已在主网 deposit 过**的地址发 1,000 mock USDC。纯实验建议直接用 `paper` 模式，完全绕开这个门槛；testnet 盘口也比主网薄得多，价格会偏离主网，只适合验证下单链路，不适合评估策略收益。

## 快速开始

```bash
cd hyperliquid-lab
python3 -m venv.venv && source.venv/bin/activate
pip install -r requirements.txt

# 1) 只看行情 + 收集训练数据（不需要任何密钥）
python data_collector.py --coins BTC ETH SOL --days 30

# 2) 纸上交易跑示例策略（均线交叉）
python main.py --mode paper --coin BTC --strategy ma

# 2b) 做市 baseline：双边 post-only 报价，带库存倾斜（改编自 starter-bots）
python main.py --mode paper --coin BTC --strategy mm
# 参数见 .env.example：HL_MM_SPREAD_BPS=10（总价差）、HL_MM_ORDER_USD=25（每边名义）
# 退出时自动撤单；live 下成交后持仓直接按交易所同步，不会误触发对账停机

# 3) 在收集好的数据上回测
python backtest.py --file data/BTC_1h.csv --strategy ma
```

## 设计文档

项目起因、PM 目的、系统设计、已完成项与未完成项见 [`DESIGN.md`](DESIGN.md)；
运行与接手说明见 [`AGENTS.md`](AGENTS.md)，每日定时见 [`AUTOMATION.md`](AUTOMATION.md)，
X 关注源见 [`X_SOURCE.md`](X_SOURCE.md)。

## 事件雷达 + 交易票据

`event_radar/` 是熬鹰系统的研究层，设计原则见 `AOYING_SYSTEM.md`；默认 universe 是事件传导节点，不是邮箱 setup 名单。它是凸性卫星账户的研究层：按发布时间保存 Fed/EIA 官方 RSS、CNBC/MarketWatch/CoinDesk 新闻 RSS、SEC EDGAR 8-K/10-Q/10-K、Nasdaq 财报日历、Hyperliquid 公开 funding/OI、X/news webhook 和手动事件，做可解释评分与二阶传导映射，再生成必须人工批准的交易票据。它没有下单代码，`approve` 只表示票据通过纪律检查。

```bash
.venv/bin/python -m event_radar ingest
.venv/bin/python -m event_radar market-snapshot --coins BTC,ETH,SOL,HYPE,XRP,DOGE --min-funding 0.50
export EVENT_RADAR_SEC_USER_AGENT="Your Name your-email@example.org"
.venv/bin/python -m event_radar sec-filings --forms 8-K,10-Q,10-K --days 14
.venv/bin/python -m event_radar earnings-calendar --days 14
.venv/bin/python -m event_radar macro-calendar --days 14
.venv/bin/python -m event_radar fomc-calendar
.venv/bin/python -m event_radar exchange-announcements --days 14
.venv/bin/python -m event_radar hyperliquid-universe
./scripts/run_aoying.sh
./scripts/run_aoying.sh full --open
./scripts/run_aoying.sh watch
./scripts/run_aoying.sh test
.venv/bin/python -m event_radar attention --hours 6 --limit 20
.venv/bin/python -m event_radar aoying-score --hours 24 --limit 20
.venv/bin/python -m event_radar transmission NVDA --direction 1
.venv/bin/python -m event_radar regime
.venv/bin/python -m event_radar crowded --limit 15
.venv/bin/python -m event_radar derivatives BTC,ETH,SOL,HYPE,XRP,DOGE --emit-event
.venv/bin/python -m event_radar draft-ticket <event_id> --preview
.venv/bin/python -m event_radar aoying-daily --out data/reports/aoying-daily.md
.venv/bin/python -m event_radar preflight <ticket_id> --equity 100000
.venv/bin/python -m event_radar watch --once --min-score 60 --aoying-daily
.venv/bin/python -m event_radar transmission BTC --direction 1
.venv/bin/python -m event_radar calendar --days 30
.venv/bin/python -m event_radar watch --once --min-score 55 --verbose
.venv/bin/python -m event_radar daily-report
.venv/bin/python -m event_radar validation-report
.venv/bin/python -m event_radar positioning NVDA,COIN --emit-event
.venv/bin/python -m event_radar prices NVDA --days 5
.venv/bin/python -m event_radar reaction <event_id_prefix> --symbol BTC --interval 1m
.venv/bin/python -m event_radar reaction <event_id_prefix> --symbol NVDA
.venv/bin/python -m event_radar webhook --host 127.0.0.1 --port 8787
.venv/bin/python -m event_radar list --min-score 45 --limit 20
.venv/bin/python -m event_radar outcome <ticket_id_prefix> --status skipped --reason "gap above pass level"
.venv/bin/python -m event_radar review --out data/ticket_review.md
.venv/bin/python -m event_radar report --out data/event_radar_report.md
```

完整说明见 [EVENT_RADAR.md](EVENT_RADAR.md)。

## 用 testnet 真实下单（可选）

1. 在 [app.hyperliquid-testnet.xyz/drip](https://app.hyperliquid-testnet.xyz/drip) 领 1,000 mock USDC（需该地址先在主网 deposit 过）。
2. 在 testnet App 里 `More → API` 生成 agent wallet（只交易、不能提现），主钱包私钥不上服务器。
3. 复制 `.env.example` 为 `.env`，填入：

```bash
HL_MODE=testnet
HL_MAIN_ADDRESS=0x你的主钱包地址
HL_AGENT_PRIVATE_KEY=0x你的 agent wallet 私钥
```

4. 运行：`python main.py --mode testnet --coin BTC --strategy ma`

## 主网实盘（live，真钱）

> **先读完这段再动手。** Hyperliquid 条款把居住、位于美国的人列为 Restricted Persons，并禁止用 VPN/代理隐藏位置；从美国用真钱交易 Hyperliquid 违反其条款，账户或资金被冻结后没有申诉渠道。新加坡服务器只解决延迟，不改变这一点。下面的保护措施防的是**操作事故**，不是合规风险。

启动前准备：

1. 在 [app.hyperliquid.xyz](https://app.hyperliquid.xyz) 经 Arbitrum 桥充入 USDC（先充小额，例如 $200–500 练手）。
2. 在主网 App 里 `More → API` 生成 agent wallet，主钱包私钥永远不上服务器。
3. `.env` 里填：

```bash
HL_MODE=live
HL_MAIN_ADDRESS=0x你的主钱包地址
HL_AGENT_PRIVATE_KEY=0x你的 agent wallet 私钥
HL_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK   # 不填这行，程序拒绝启动
HL_LEVERAGE=1                            # 默认 1x
HL_LIVE_MAX_NOTIONAL=500                 # 持仓上限（USDC 名义）
HL_LIVE_MAX_ORDER_NOTIONAL=100           # 单笔上限
HL_LIVE_DAILY_LOSS_LIMIT=50              # 日亏损熔断
```

4. 运行：`python main.py --mode live --coin BTC --strategy ma`

实盘保护（全部默认开启，没法用参数关掉）：

- **确认短语**：没填 `HL_LIVE_CONFIRM` 就拒绝启动。
- **启动前检查**：查账户余额（没钱拒绝启动）、查该币种既有持仓（有仓拒绝启动，除非显式允许）、设杠杆、挂 dead man's switch。
- **每轮对账**：交易所实际持仓与本地记录对不上，立即停机。
- **限额与熔断**：单笔/持仓上限、日亏损熔断触发时撤单停机。
- **平仓用 reduce-only IOC 单**，不会反手开出新仓。
- **所有实盘成交记到 `data/live_trades.csv`**，方便对账。
- **停机**：新建 `kill.switch` 文件或 Ctrl+C；程序失联超时后 dead man's switch 自动撤单。

建议顺序：paper 模式跑通 → testnet 验证下单链路 → live 先用最小资金（例如单笔 $100 以内）跑一周，确认对账、撤单、熔断都正常，再考虑加仓。策略本身（现在只是均线交叉示例）没有任何收益承诺。

## 目录

- `config.py` — 所有可调参数（币种、仓位上限、止损、轮询间隔），全部从环境变量读
- `hl_client.py` — 行情 WebSocket（自带断线重连）、Info/Exchange 封装、paper 模拟撮合引擎
- `strategies.py` — 策略接口 + 一个均线交叉示例，训练算法时替换这里；做市 baseline 在同一个文件（`MarketMaker`，`--strategy mm`），报价数学改编自 starter-bots 的 `market_maker.py`，下单/取整/风控仍走我们自己的封装，退出时自动撤单
- `risk.py` — 仓位上限、日亏损熔断、kill switch（`kill.switch` 文件存在即停机）
- `data_collector.py` — 拉 K 线存 CSV，给算法训练用
- `backtest.py` — 用 CSV 做简单回测
- `main.py` — 主循环：行情 → 策略 → 风控 → 下单（paper/testnet）

## 安全设计

- 默认 paper 模式，**代码里没有任何主网地址**，`config.py` 只认 testnet URL。
- 主钱包私钥永远不上服务器；交易只用 agent wallet，且 testnet 的 agent wallet 不能提现。
- testnet 模式会定时重设 `schedule_cancel`（dead man's switch）：bot 失联超时自动撤掉所有挂单。注意 Hyperliquid 限制每天最多触发 10 次，按需调整 `DMS_INTERVAL_S`。
- `.env` 已加入 `.gitignore`，不要把私钥提交进任何仓库。

## 参考实现（已拉到本地）

`reference/hyperliquid-starter-bots/` 是从 GitHub 拉来的开源教学机器人（MIT 协议），
里面 4 个策略（做市、剥头皮、网格、资金费率套利）+ TWAP，每个一两百行，可读性很好，
适合对照着抄它的价格/数量取整规则（`hlbots/specs.py`）和风控结构（`hlbots/risk.py`）。

注意两点：第一，它默认会给你的账户挂上作者的 referral code（`CONCEPT211`，前 $25M
成交量手续费里作者分 4%），用 `HL_REFERRAL=off` 可以关掉；第二，它是教学代码，没有
验证过的收益，跑主网之前先读一遍代码、确认私钥处理方式。

我们的骨架已经吸收了它的取整规则：`hl_client.py` 里的 `round_price` / `round_size_down`
（价格最多 5 位有效数字、数量向下取整），以及 $10 最小名义检查。

## 只让 bot 走 VPN（per-app VPN）

有三种做法，按推荐顺序：

**1. Docker + Gluetun（推荐，已写好配置）** — `docker/docker-compose.vpn.yml`。原理：Gluetun 是一个装了 VPN 客户端的容器，bot 容器用 `network_mode: "service:gluetun"` 共享它的 network namespace，于是只有 bot 的流量走 VPN 隧道，宿主机和其他应用完全不受影响；VPN 断线时 Gluetun 自带防火墙直接断网，不会悄悄漏回直连【2484205152974102181†L102-L104】。注意：用了这个模式的容器不能自己 publish 端口，端口要挂在 Gluetun 服务上【2484205152974102181†L166-L172】（我们的 bot 不需要对外端口，所以没影响）。

```bash
cd docker
cp .env.gluetun.example .env.gluetun   # 填 VPN 账号 / WireGuard 密钥，出口选新加坡或日本
cp ../.env.example ../.env              # 填交易配置，HL_MODE=live
docker compose -f docker-compose.vpn.yml up -d --build
docker exec hyperliquid-bot curl -s ifconfig.me   # 验证出口 IP 是不是 VPN 的
```

**2. Linux network namespace（不用 Docker）** — 把 WireGuard 接口放进一个独立的 namespace，只让 bot 跑在里面：

```bash
sudo ip netns add vpnns
sudo ip link set wg0 netns vpnns
sudo ip netns exec vpnns python main.py --mode live
```

或者更简单的 `proxychains4 python main.py`，只让这一个进程走 SOCKS5 代理。

**3. Windows / macOS** — 主流 VPN 客户端（Mullvad、ProtonVPN、NordVPN）都有 split tunneling（分应用隧道），把 `python` 或 bot 加进去就行；macOS 上这功能比较受限，Docker 方案更稳。

两点注意：VPN 会多一跳延迟，出口尽量选新加坡或日本；Railway 上做不了这个（加不了 `NET_ADMIN` 容器），在 Railway 上换出口 IP 的办法就是选 region。

最后再提醒一句：这套配置只改变 bot 的出口 IP。Hyperliquid 条款禁止用 VPN/代理隐藏位置，VPN 改变不了你的居住地、也不会改变资金来源——合规风险和之前说的一样，技术上绕过去不等于合规。

## 部署到 Railway（可选）

实验跑在本地就够了。如果想 24 小时挂着：

1. 把本目录推到 GitHub 私有仓库。
2. Railway 新建项目 → 从仓库部署，region 选 **Singapore（asia-southeast1）**——离 Hyperliquid 撮合引擎（东京）近；服务类型选 Worker，不需要对外端口。
3. 在 Railway Variables 里填 `.env` 的内容（不要写进仓库）。
4. Start Command：`python main.py --mode paper --coin BTC --strategy ma`。

Railway 只是换了台一直开着的电脑，不改变任何合规属性；paper 模式下它只读公开行情。

## 训练算法的建议路径

1. `data_collector.py` 拉 30–90 天多周期 K 线 + 盘口快照，存 `data/`。
2. 在 `strategies.py` 里实现你的信号，先用 `backtest.py` 离线评估，注意区分 in-sample / out-of-sample，别只看回测收益。
3. 再用 `paper` 模式跑 live 行情，验证信号在实时数据、延迟和滑点假设下的表现。
4. 只有当你明确要验证真实撮合时，才上 testnet。

X 关注源：见 `X_SOURCE.md`；命令 `.venv/bin/python -m event_radar x-status`、`.venv/bin/python -m event_radar x-fetch --mode watchlist`。

Derivatives 已接入 Aoying 日报 Liquidation/basis section 和 preflight cascade check；`preflight <ticket_id> --refresh-derivatives` 可刷新 crypto 票据的 liquidation/basis。


风险预算 v1 已写入 `risk_budget.json`：base ticket 0.25%、单票上限 0.50%、cluster 0.50%、总 open risk 1.00%、日亏停 1.00%、周亏停 2.00%、satellite drawdown 停/复盘 5.00%、单票 notional 上限 20%、最低 RR 1.5R、偏好 RR 2.0R、连亏 4 笔暂停。查看：`.venv/bin/python -m event_radar risk-budget --equity 100000`。本地覆盖可放 `data/risk_budget.json` 或用 `AOYING_RISK_BUDGET` 指定路径。

## Sample library / outcome 样本积累

`samples` 把每张票据 join 成一条可审计样本（事件 + 预登记 levels + 最新 outcome revision）：

```bash
.venv/bin/python -m event_radar samples --out data/sample_library.md \
  --export-jsonl data/samples.jsonl --export-csv data/samples.csv
.venv/bin/python -m event_radar samples --pending-only
```

- Pending queue：过期未回填 / 等 outcome / 等平仓的票据，并给出回填命令模板。
- Completeness：按样本状态应有字段打分，缺什么列什么，不猜、不补造。
- Process 样本（skipped/not_triggered/expired）只测纪律，永不进 R 序列；只有 closed 且有 realized R 的样本 validation-eligible，进度按 30 笔 closed 显示。
- Fees 未记录时不能声称 costs_included；导出 JSONL/CSV 供离线分析，数据库仍是唯一事实源。

## Watchlist 名单 v1（2026-12-15 Feng 确认）

18 个账号，写入 `DEFAULT_WATCH_ACCOUNTS`（无本地 `data/x_accounts.json` / `X_WATCH_ACCOUNTS` 时的默认），
credibility prior 在 `event_radar/newsflow.py`：

- 一手/官方（0.90–0.97）：federalreserve, secgov, BLS_gov, binance, okx, coinbase, HyperliquidX
- 快讯/宏观（0.68–0.85，需一手确认）：DeItaone, FirstSquawk, NickTimiraos, KobeissiLetter, tier10k
- 事件源头（0.72–0.88）：elonmusk, nvidia, sama
- Crypto 低权重（0.55–0.68，只看 attention）：thankUcrypto, WuBlockchain, unusual_whales

本地覆盖：`x-accounts --add/--remove` 写 `data/x_accounts.json`，或设 `X_WATCH_ACCOUNTS`。
抓取仍需 X Developer token；名单本身不等于已接通。

## 每日自动跑

`scripts/daily_aoying.sh` 一次运行完成 ingest + derivatives + watch 告警 + 日报 + 样本导出，
macOS launchd 模板在 `scripts/com.fzheng.aoying-daily.plist`（工作日 08:00 / 17:30），
说明见 `AUTOMATION.md`。自动化只产出报告和告警，不下单。

