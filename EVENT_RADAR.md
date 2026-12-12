# 事件雷达 + 交易票据系统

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
python -m event_radar market-snapshot --coins BTC,ETH,SOL,HYPE --min-funding 0.50

# 看高分事件
python -m event_radar list --min-score 45 --limit 20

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

## 演示数据

```bash
python -m event_radar --db data/event_radar_demo.db seed-demo
python -m event_radar --db data/event_radar_demo.db report
```

演示事件和价位全部是 synthetic，只验证流程，不是交易建议。

## 持续监控

```bash
python -m event_radar watch --interval 300 --min-score 60
```

它会轮询已启用 RSS 和 Hyperliquid 公开 funding/OI，只打印新高分事件。生产化时应放到独立进程，并加告警去重、数据过期检查和失败重试上限。

## 数据源与扩展顺序

当前已接入：

- Federal Reserve 官方 RSS（press releases、monetary policy、speeches）
- EIA Today in Energy 官方 RSS
- Hyperliquid 公开 `metaAndAssetCtxs`：funding、OI、mark、成交量；只读，不碰账户和订单
- 手动事件与 JSONL 导入

BLS 官方 RSS 已写进默认源但默认禁用：2026-12-12 在当前网络实测返回 HTTP 403；你的网络能读时可在自定义源文件里启用。

SEC 8-K Atom 也已写进默认源但默认禁用。启用前先设置符合 SEC fair-access 要求的真实联系标识：

```bash
export EVENT_RADAR_USER_AGENT="Your Name your-email@example.com"
```

然后复制 `event_radar/default_sources.json` 为自己的源文件，把 SEC 的 `enabled` 改为 `true`，用 `--source-file` 传入。

下一步最值得加的不是更多指标，而是：

1. SEC EDGAR 公司 CIK 映射 + 8-K/10-Q/10-K 发布时间与 accession 去重。
2. 财报日历、宏观日历、交易所上币/下币公告。
3. X/新闻 webhook 或 API，按发布分钟入库，保留原始文本和作者可信度。
4. 期权流、short interest、借币费率、链上大额转账。
5. 价格反应模块：事件后 1/5/15/60 分钟收益、成交量、跳空和回撤，用来估计 `priced_in`，而不是靠感觉填。
6. 票据结果回填：是否触发、实际成交、滑点、最大浮盈/浮亏、退出原因、跳过原因。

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
