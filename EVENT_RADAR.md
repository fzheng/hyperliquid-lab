# 事件雷达 + 交易票据系统

这是熬鹰系统的研究层，设计原则见 `AOYING_SYSTEM.md`。它不是邮箱扫描系统，默认 universe 是事件传导节点，不是 setup 名单。

这是凸性卫星账户的研究层，不是自动下单机器人。它只做四件事：

1. 按发布时间和首次观测时间保存事件，避免回测偷看未来。
2. 用可解释规则给事件打分：来源可信度、意外程度、传导强度、流动性、拥挤定位、新鲜度、已定价惩罚。
3. 用实体关系图找二阶暴露，例如 NVDA → MU/SNDK/AVGO，TSLA/Musk → DOGE，BTC → ETH/SOL/HYPE/COIN/MSTR。
4. 生成必须人工批准的交易票据：论点、被迫交易者、触发、失效、目标、时间止损、最大风险、未知项。

系统没有下单代码。`approve` 只表示票据通过纪律检查、可以进入人工执行复核，不会发送订单。

## 快速开始

在 `hyperliquid-lab/` 目录运行。事件雷达核心只用 Python 标准库；Hyperliquid 快照会优先使用项目已安装的官方 SDK，缺失时回退到标准库 HTTP。

```bash
# 看默认数据源（Fed/EIA 已启用；BLS 与 SEC 8-K 默认禁用，见下文）
python -m event_radar sources

# 拉官方 RSS，并读取 Hyperliquid 公开 funding/OI 状态
python -m event_radar ingest
python -m event_radar market-snapshot --coins BTC,ETH,SOL,HYPE,XRP,DOGE --min-funding 0.50

# SEC EDGAR：先设置真实联系标识，再拉 watchlist 的 8-K（也可加 10-Q/10-K）
export EVENT_RADAR_SEC_USER_AGENT="Your Name your-email@example.org"
python -m event_radar sec-filings --forms 8-K,10-Q,10-K --days 14

# 财报日历：默认只保留 watchlist；--all 保留全部公司
python -m event_radar earnings-calendar --days 14
python -m event_radar calendar --days 30

# 宏观日历：Nasdaq 美国经济日历（默认 importance>=3）+ Fed 官方 FOMC 日历
python -m event_radar macro-calendar --days 14
python -m event_radar fomc-calendar

# 交易所公告：Binance/OKX 上币与下币；Hyperliquid 用 universe 快照 diff 检测新增/下架
python -m event_radar exchange-announcements --days 14
python -m event_radar hyperliquid-universe

# 熬鹰热点雷达：事件速度/来源广度 + Hyperliquid 全市场成交量/换手/funding 热度
python -m event_radar attention --hours 6 --limit 20
python -m event_radar aoying-score --hours 24 --limit 20
python -m event_radar transmission NVDA --direction 1
python -m event_radar regime
python -m event_radar crowded --limit 15
python -m event_radar draft-ticket <event_id> --preview
python -m event_radar aoying-daily --out data/reports/aoying-daily.md
python -m event_radar preflight <ticket_id> --equity 100000
python -m event_radar derivatives BTC,ETH,SOL,HYPE,XRP,DOGE --emit-event

# 看高分事件
python -m event_radar list --min-score 45 --limit 20

# 策略验证：先登记假设和 kill criteria，再记录 R 序列；family 试验数进入多重检验门槛
python -m event_radar experiment-register --family event-ticket --name pullback-reclaim-v1 \
  --hypothesis "事件后回踩 reclaim 期望为正" --strategy "event ticket" \
  --point-in-time --kill-criteria "30 笔后 OOS expectancy <= 0 则停止"
python -m event_radar experiment-run <experiment_id> --from-outcomes
python -m event_radar validation-report

# 期权/做空定位：Nasdaq 期权链 + short interest + FINRA 每日 short volume
python -m event_radar positioning NVDA,COIN --emit-event

# 股票/crypto 分钟级价格：默认 crypto 走 Hyperliquid，股票走 Yahoo；
# 本地 .env 配了 Alpaca/Polygon key 时自动优先用对应数据商
python -m event_radar prices NVDA --days 5
python -m event_radar prices NVDA --provider yahoo --days 5

# 事件后价格反应：auto 按 symbol 选择 Hyperliquid 或股票价格源；CSV 仍可用
python -m event_radar reaction <event_id_prefix> --symbol BTC --interval 1m
python -m event_radar reaction <event_id_prefix> --symbol NVDA
python -m event_radar reaction <event_id_prefix> --symbol MU --csv data/MU_1m.csv
python -m event_radar reactions

# 看单个事件的传导路径
python -m event_radar show <event_id_prefix>

# 生成票据：没有触发/失效/目标时只能是 draft_research，不能批准
python -m event_radar ticket <event_id_prefix> \
  --symbol MU --side long \
  --trigger 100 --invalidation 97.5 --target 106 \
  --equity 100000 --risk-pct 0.25

# 批准/拒绝/日志/报告
python -m event_radar approve <ticket_id_prefix> --note "levels checked"
python -m event_radar reject <ticket_id_prefix> --note "already priced in"
python -m event_radar journal
python -m event_radar report --out data/event_radar_report.md

# 票据结果回填：跳过、未触发、成交、平仓都要记；复盘看流程泄漏，不只看盈亏
python -m event_radar outcome <ticket_id_prefix> --status skipped \
  --reason "gap above pass level" --lesson "pass rule worked"
python -m event_radar outcome <ticket_id_prefix> --status closed \
  --entry-price 100.5 --exit-price 106 --quantity 100 --fees 5 \
  --mfe-r 2.4 --mae-r -0.4 --exit-reason target --mistakes late
python -m event_radar outcomes
python -m event_radar review --out data/ticket_review.md
```

数据库默认在 `data/event_radar.db`，已被 `.gitignore` 的 `data/` 规则忽略。

## 手动录入 X / 新闻 / 盘前计划事件

没有 X API 凭据时，先用手动录入或 JSONL 导入。关键是保留真实发布时间，不要用事后知道结果的时间。

```bash
python -m event_radar add-event \
  --title "Elon Musk post revives Dogecoin speculation" \
  --source "X manual" \
  --url "https://x.com/..." \
  --published-at "2026-12-12T01:00:00Z" \
  --entities TSLA,DOGE \
  --credibility 0.55 --surprise 0.70 --priced-in 0.55 --positioning 0.45 \
  --direction 1
```

JSONL 每行一个事件对象，字段与 `event_radar.models.Event` 一致：

```bash
python -m event_radar import-jsonl data/events.jsonl
```

## X / 新闻事件流

新闻 RSS 已默认接入 CNBC Top News、CNBC Markets、MarketWatch Top Stories、CoinDesk；每源默认最多 20 条，标题高度相似的近重复新闻会被聚类掉。新闻只是 headline flow，交易前仍要回 SEC、公司 IR、Fed 等一手源核对。

X 没有官方 API 凭据时，用本地 webhook 接收外部自动化工具推送的帖子。先在本地 `.env` 设置随机共享密钥，不要提交：

```bash
EVENT_RADAR_WEBHOOK_TOKEN=replace-with-a-long-random-string
python -m event_radar webhook --host 127.0.0.1 --port 8787
```

然后 POST 到 `http://127.0.0.1:8787/events`，header 带 `X-Event-Radar-Token: ...` 或 `Authorization: Bearer ...`：

```json
{"id":"123","author_username":"elonmusk","text":"Tesla raises guidance after record revenue","created_at":"2026-12-12T13:45:00Z"}
```

也支持批量 JSON 数组，以及离线导入：

```bash
python -m event_radar import-payloads data/x_payloads.jsonl
```

作者可信度有起始先验，可在本地 `data/author_credibility.json` 覆盖，例如 `{"elonmusk":0.72,"reuters":0.88}`。关键词会给 surprise/direction 先验，但这只是注意力排序，不是事实核查。不要把 webhook 直接暴露到公网；需要远程推送时先加反向代理、TLS 和 token。

## 演示数据

```bash
python -m event_radar --db data/event_radar_demo.db seed-demo
python -m event_radar --db data/event_radar_demo.db report
```

演示事件和价位全部是 synthetic，只验证流程，不是交易建议。

## 持续监控

```bash
python -m event_radar watch --interval 300 --min-score 55 --alert-min-score 55 \
  --cooldown-hours 12 --max-age-hours 48 --sec --exchange --daily-report \
  --alert-log data/alerts.jsonl
python -m event_radar watch --once --min-score 55 --verbose
python -m event_radar alerts --days 7
python -m event_radar daily-report --tz America/New_York
```

它会轮询已启用 RSS 和 Hyperliquid 公开 funding/OI；`--sec` 加 SEC EDGAR，`--earnings-days`/`--macro-days` 刷新日历，`--exchange` 加交易所公告。告警去重是持久化的：同一事件只告警一次，近重复标题按 entity + 关键词聚类并进入默认 12 小时 cooldown，分数跳升至少 10 分才突破 cooldown；超过 `--max-age-hours` 的旧事件不告警。重启 watch 不会重复发送已记录告警。可选 `--alert-log` 写 JSONL，`EVENT_RADAR_ALERT_WEBHOOK_URL` 或 `--alert-webhook-url` 做 JSON POST。`daily-report` 默认写 `data/reports/<date>.md`，汇总当日首次观测事件、告警、未来 7 天日历、open tickets、reactions 和 outcome review。Nasdaq 日历接口较慢，生产化时建议把日历降到每日刷新，不要每五分钟拉 14 天。

## 数据源与扩展顺序

当前已接入：

- Federal Reserve 官方 RSS（press releases、monetary policy、speeches）
- EIA Today in Energy 官方 RSS
- Hyperliquid 公开 `metaAndAssetCtxs`：funding、OI、mark、成交量；只读，不碰账户和订单
- SEC EDGAR submissions API：ticker → CIK 映射缓存、8-K/10-Q/10-K、Item 代码、accession、acceptance time、原文链接；请求间隔至少 0.15 秒，低于 SEC 10 req/s 上限
- Nasdaq 财报日历：未来事件单独存 `calendar_events` 表，不混进已发生事件评分；默认 watchlist 为 NVDA、AVGO、MU、SNDK、MSFT、META、AMZN、GOOGL、TSLA、COIN、MSTR
- 价格反应：Hyperliquid 公开 K 线、股票 1 分钟价格或 OHLCV CSV，计算事件后 1/5/15/60/240/1440 分钟收益、24 小时最大上冲/回撤、60 分钟成交量比和 priced-in 启发式估计；反应单独存 `reactions` 表，不改写原始事件的首次观测评分
- 股票分钟级价格：Yahoo chart JSON 为默认 keyless 源（非官方、含盘前盘后、1m 历史有限、按 7 天分块）；本地 `.env` 配 `ALPACA_API_KEY_ID`/`ALPACA_API_SECRET_KEY` 或 `POLYGON_API_KEY` 后 auto 优先使用数据商。`prices` 会把 bars 合并缓存到 `data/prices/<SYMBOL>_1m.csv`，reaction 拉取时也会缓存
- 新闻 RSS：CNBC、MarketWatch、CoinDesk headline flow，带近重复标题聚类
- X/news webhook：本地 token 保护的 HTTP 接收器、批量 payload、JSONL 导入、作者可信度先验和关键词 surprise/direction 先验
- 宏观日历：Nasdaq 美国经济日历按 importance 过滤 CPI/PPI/PCE/NFP/FOMC/零售/ISM/JOLTS/初请/EIA 等，保留 consensus/previous；Fed 官方 FOMC 日历解析决议日和 SEP 会议。Nasdaq 经济日历同样是非官方网站 JSON，时间按 ET 展示，交易前回一手源核对
- 交易所公告：Binance 上币/下币 catalog、OKX 上币/下币公告、Hyperliquid universe 快照 diff。Binance catalog 列表不返回发布时间，系统用 article code URL 去重并保留首次观测时间；Coinbase blog RSS 当前被 Cloudflare 403，未默认接入
- 期权/做空定位：Nasdaq 期权链快照（volume、OI、P/C、premium proxy、volume/OI 异常、与上一快照 diff）、Nasdaq short interest（双周 settlement、days to cover）、FINRA Reg SHO 每日 short volume。期权链不能识别买方/卖方、开仓/平仓或对冲意图；short volume 含做市/对冲，不等于 short interest 或方向性做空
- 策略验证和试验登记：假设必须在运行前登记并写 kill criteria；同一 family 的试验数作为多重检验分母。Run 记录 R 序列、expectancy、win rate、profit factor、max drawdown R、bootstrap 95% CI、t-stat、Bonferroni 调整、walk-forward folds、参数扰动正收益比例。Promotion gates 要求 point-in-time 数据、成本计入、至少 30 笔、CI 下界 >0、t-stat 清除 family-wise 门槛、回撤不超限、OOS expectancy >0；不满足只能 blocked，不能 promoted
- 手动事件与 JSONL 导入

BLS 官方 RSS 已写进默认源但默认禁用：2026-12-12 在当前网络实测返回 HTTP 403；你的网络能读时可在自定义源文件里启用。

SEC EDGAR 需要先设置符合 fair-access 要求的真实联系标识。不要把填好的邮箱提交进 git：

```bash
export EVENT_RADAR_SEC_USER_AGENT="Your Name your-email@example.org"
python -m event_radar sec-filings --tickers NVDA,COIN,TSLA --forms 8-K --days 14
```

8-K Item 会映射成事件标签和 surprise 先验：2.02 是财报，4.02 是 prior financial statements non-reliance，1.03 是 bankruptcy，3.01 是 delisting，5.02 是高管/董事变动。方向默认未知，只有明确负面 Item 才给 bearish 先验；财报好坏仍要读 exhibit 和价格反应，不能只看 Item 代码。

Nasdaq 财报日历是网站公开 JSON、不是正式 API 产品，字段和可用性可能变；EPS forecast 等数值只作日历上下文，交易前要回公司 IR/SEC 原文核对。2026-12-12 实测 watchlist 未来 12 天只有 MU 在 2026-12-17 盘后财报。

下一步最值得加的不是更多指标，而是：

1. Coinbase 官方公告源或 API；当前 blog RSS 被 Cloudflare 拦截。
2. X 官方 API 或可信数据商接入；当前 webhook 需要外部自动化工具把帖子推进来。
3. 期权流、short interest、借币费率、链上大额转账。
4. 股票价格源生产化：给 Alpaca/Polygon 配 key 并验证 SIP/延迟权限；Yahoo 只适合研究和复盘，不适合执行。
5. 用真实票据结果校准 priced-in 启发式和评分权重；样本少时只修流程泄漏，不拟合噪声。

## 评分与纪律

评分不是预测概率，只是注意力排序：

- 可信度 20 分
- 意外程度 25 分
- 传导强度 20 分
- 流动性 15 分
- 拥挤定位 10 分
- 新鲜度 10 分
- 已定价惩罚最高 -20 分

票据批准硬门槛：

- 方向不能是 `watch`
- 触发、失效、目标必须齐全且顺序正确
- 盈亏比至少 1.5R
- 单笔最大风险不超过净值 1%
- 票据未过期
- 论点和被迫交易者必须写清楚

仓位由失效距离反推。杠杆是结果，不是目标；名义仓位还会受 `--max-notional-pct` 上限约束。

## 测试

```bash
python -m unittest tests.test_event_radar -v
python -m unittest discover -s tests -v
```


本地一键运行：`./scripts/run_aoying.sh`（quick）、`./scripts/run_aoying.sh full --open`、`./scripts/run_aoying.sh watch`、`./scripts/run_aoying.sh test`。脚本不下单、不读钱包私钥。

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

