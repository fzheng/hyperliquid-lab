# DESIGN.md — 熬鹰交易系统 / Hyperliquid Lab 设计文档

> 最后更新：2026-12-15（watchlist v1 + 每日自动跑推送后）。已完成/未完成以第 5/6 节为准。

> 状态：截至 2026-12-15，GitHub `main` 最新提交 `98b3d94`，33 个事件雷达单元测试通过。
> 仓库：`fzheng/hyperliquid-lab`
> 本地运行：`./scripts/run_aoying.sh full --open`

---

## 1. 项目起因

### 1.1 最初的问题

项目最初并不是一个“交易系统”，而是两个相邻问题的拼接：

1. **能不能搭一个 crypto 自动交易平台？**
   - 2026-12-09，PM 提出用 Hyperliquid API 搭建自动交易平台，问如何稳定在美国运行、是否要部署到 Railway Singapore。
   - 研究结论是：服务器地区只能改变延迟和出口 IP，不能改变交易者本人是否属于 Hyperliquid 条款中的受限人群；VPN/代理也不能把合规问题变成技术问题。
   - PM 明确表示希望用真实资金实战训练，并接受风险。于是项目保留了 Hyperliquid lab，但把真实下单放在硬风控门之后：确认短语、小额默认上限、agent wallet、dead man's switch、逐轮对账、reduce-only 平仓。
   - 截至本文档日期，项目**没有下过真实 Hyperliquid 订单，也没有使用真实钱包私钥**。

2. **为什么只有熬鹰成功？AI 时代怎样搭一个能稳定盈利的交易系统？**
   - 2026-12-11，PM 说币圈交易员熬鹰（@thankUcrypto）的经历让他感触很深，他也想通过交易拿到大结果，并要求全网搜索熬鹰的交易经验、访谈，以及 AI 时代稳定盈利系统的搭建方法、多数人失败的原因。
   - 研究结论不是“复制熬鹰”，而是拆解可迁移部分与不可复制部分：
     - 可迁移：热点事件、注意力/成交量、传导链、二阶资产、流动性与 regime、拥挤仓位与被迫交易、快速失效、赔率优先于胜率、实际杠杆低于名义杠杆、预定义亏损预算、不用生活钱、不借钱交易。
     - 不可复制：债务状态下的风险偏好、2024 年 inscription/AI/meme 行情窗口、连续命中、公开流量与信息网络、个人盘感与极端盯盘时间、运气。
     - 熬鹰本人也说过自己没有固定系统、路径不可复制；公开资产数字来自自述和媒体叙事，不是第三方审计业绩。

### 1.2 中心纠偏：从邮箱 setup 到熬鹰系统

项目早期一度被邮箱里的股票扫描 setup 带偏：MU、AVGO 等例子开始影响默认 universe、示例和下一步选择。

2026-12-12，PM 明确纠正：

> “no no no, you mess up, i want to build a 熬鹰 system for trading, you read my email and mess up”

这次纠偏成为项目最重要的设计约束：

- **邮箱 setup 不是系统中心。** 它们最多是某一天的输入样本，不能定义 universe、评分、默认值或路线图。
- **系统中心是熬鹰方法：** 热点事件 → 注意力形成 → 传导链/二阶资产 → 谁被迫交易 → regime 是否允许 → 赔率是否值得下注 → 快速失效与复盘。
- 任何只服务于某个邮箱 setup、而不服务于上述主线的功能，不进入主线。

纠偏后写了 `AOYING_SYSTEM.md`，并把默认 universe 重构为“传导节点”，而不是推荐名单。

### 1.3 为什么先做研究层，而不是自动下单

研究证据显示，多数主动交易者失败不是因为缺少下单按钮，而是因为：

- 没有扣除费用、滑点、funding、税费后的可测 edge；
- 把牛市 beta 或一次凸性命中误认为技能；
- 杠杆和仓位超过估计误差能承受的范围；
- 撤止损、亏损加仓、报复交易、用生活钱/借钱交易；
- 相关仓位误认为分散；
- regime 不匹配时仍用同一打法；
- 回测过拟合、数据窥探、试验次数不登记；
- 无法在 edge 或流动性消失时停手。

因此本项目先做**研究与纪律层**：事件发现、评分、传导、拥挤、regime、票据、preflight、结果复盘、策略验证。自动下单不是第一阶段目标；事件雷达没有下单代码，`approve` 只表示票据通过纪律检查，等待人工执行复核。

---

## 2. PM 的项目目的

### 2.1 总目标

PM 的目标可以概括为一句话：

> 在不复制熬鹰不可复制路径的前提下，把熬鹰可迁移的方法工程化，搭建一个 AI 辅助、纪律优先、能寻找凸性大结果机会、同时能长期存活的交易系统。

这里的“大结果”不是靠单次梭哈，而是靠：

- 平时小风险、少交易、无机会时明确不交易；
- 热点事件出现时，能比普通人更快发现注意力、传导和被迫交易；
- 赔率足够时，用预定义风险预算参与凸性机会；
- 错了快速失效，对了让利润奔跑；
- 每一次尝试都被登记、复盘、验证，避免把运气误认为系统。

### 2.2 产品目标

1. **发现热点，而不是追逐噪音**
   - 从官方源、SEC、交易所公告、新闻、X、宏观/财报日历、市场热度中发现事件。
   - 区分一手事实、媒体转述、社交注意力与市场已经定价的部分。

2. **判断注意力是否正在形成**
   - 事件提及速度、来源广度、成交量、turnover、价格异动、funding 拥挤共同构成注意力雷达。
   - 高注意力只表示“值得写票据”，不表示“应该开仓”。

3. **找到二阶资产，而不是只盯一阶标的**
   - 一阶资产往往已经涨完或被定价；二阶/三阶传导资产可能还没热起来。
   - 系统要给出传导路径、通道、符号、强度、流动性、滞后先验和当前热度状态。

4. **识别谁被迫交易**
   - 空头被迫回补、多头被迫止损、期权 dealer 对冲、指数/ETF 流、交易所上币/下币、强平级联，都是 forced flow。
   - 拥挤既可能是 fuel，也可能是 trap；必须结合价格位置和 trigger 判断。

5. **用 regime 决定能不能打、打多大**
   - 同一事件在 risk-on trend、neutral range、liquidity stress 中赔率完全不同。
   - Regime 输出 size multiplier：`0x / 0.4x / 0.7x / 1.0x`，直接缩放票据风险。

6. **把每个想法变成可审计票据**
   - 没有 thesis、forced flow、trigger、invalidation、target、time stop、max risk、unknowns，就不能批准。
   - 目标价不能为了凑 RR 而编造；缺 target 就 BLOCK。

7. **用验证系统防止自欺**
   - 策略先登记 hypothesis 和 kill criteria，再看结果。
   - 同一 family 的试验次数是多重检验分母；试得越多，显著性门槛越高。
   - 没有 point-in-time 数据、真实成本、样本外结果，就不能 promotion。

8. **本地可运行、数据可控**
   - PM 本地 Mac 有 clone：`/Users/admin/Work/hyperliquid-lab`，使用 SSH remote。
   - 代码进 GitHub；`.env`、SQLite 数据库、报告、价格缓存、token 不进 GitHub。
   - 一键脚本让 PM 不需要记一串命令。

### 2.3 非目标

- 不做“AI 预测价格然后自动下单”的黑箱。
- 不把邮箱扫描 setup 做成系统 universe。
- 不把 options flow、attention、crowding 包装成开仓推荐。
- 不为了每天有交易而降低门槛；没有 ticket candidate 时，正确输出就是 watchlist only。
- 不绕过交易所条款、地区限制或数据源访问限制。
- 不在聊天、GitHub、日志中保存密码、私钥、token、验证码。

---

## 3. 系统设计

### 3.1 总体架构

```text
数据源
  ├─ 官方/一手：Fed、EIA、SEC EDGAR、FOMC 日历、交易所公告
  ├─ 新闻：CNBC、MarketWatch、CoinDesk RSS
  ├─ 社交：X watchlist / home timeline / webhook
  ├─ 日历：Nasdaq 财报日历、Nasdaq 宏观日历
  ├─ Crypto 市场：Hyperliquid 全市场 funding/OI/volume/basis
  ├─ Derivatives：OKX liquidation / basis / funding / OI
  ├─ 股票市场：Yahoo/Alpaca/Polygon 分钟线、Nasdaq 期权链、short interest、FINRA short volume
  └─ 手动输入：manual event、JSONL、webhook payload
        │
        ▼
事件存储（SQLite，point-in-time）
  ├─ events：published_at + first observed_at，重复事件保留首次观察
  ├─ calendar_events：未来财报/宏观，不冒充已发生事件
  ├─ reactions：事件后价格反应与 priced-in 估计
  ├─ tickets / outcomes：票据与结果复盘
  ├─ alerts：告警去重与 cooldown
  ├─ positioning_snapshots：期权/做空/derivatives 快照
  └─ experiments / runs：策略验证与试验登记
        │
        ▼
熬鹰分析层
  ├─ attention：事件注意力 + crypto/equity 市场热度
  ├─ aoying score：事件是否值得写票据
  ├─ transmission：传导链与二阶资产发现
  ├─ regime：流动性、趋势、拥挤、size multiplier
  ├─ crowded：fuel vs trap
  └─ derivatives：liquidation cascade / basis
        │
        ▼
决策与纪律层
  ├─ draft-ticket：自动草稿，只进 draft_research
  ├─ ticket：人工确认 trigger/invalidation/target/risk
  ├─ preflight：PASS / WARN / BLOCK
  ├─ approve：人工批准复核，不下单
  └─ outcome/review：结果、R、MFE/MAE、错误标签、教训
        │
        ▼
输出
  ├─ Aoying daily report
  ├─ watch alerts（去重、cooldown）
  ├─ CLI 查询与报告文件
  └─ 本地一键脚本
```

### 3.2 默认 universe：传导节点，不是推荐名单

`event_radar/universe.py` 定义默认节点：

- Crypto majors：BTC、ETH、SOL、HYPE、XRP、DOGE
- 股票事件节点：NVDA、AVGO、MU、SNDK、TSLA、COIN、MSTR、META、MSFT、AMZN、GOOGL、PLTR
- 指数节点：SMH、QQQ、SPY
- 宏观节点：FED、CPI、PPI、PCE、NFP、TLT、GLD

Crypto 事件 beta **不预设**。它通过交易所上币/下币、Hyperliquid universe diff、funding/OI 异常、新闻/X 注意力动态发现。这一点直接来自熬鹰方法：热点在哪里，beta 就在哪里，而不是提前写死一个山寨币名单。

### 3.3 数据层设计

#### Point-in-time 原则

事件存储保留：

- `published_at`：事件发布时间；
- `observed_at`：系统首次观察时间；
- 来源、URL、实体、方向先验、可信度、surprise、priced-in、positioning、metadata。

重复事件保留首次观察版本，避免事后用新信息改写当时判断。价格反应单独存 `reactions`，不回写原始事件评分。

#### 数据源分层

| 层级 | 来源 | 用途 | 注意事项 |
|---|---|---|---|
| 一手事实 | Fed、EIA、SEC、FOMC、交易所公告 | 确认事件真伪与时间 | SEC 需要声明联系邮箱；只放本地 `.env` |
| 日历 | Nasdaq 财报/宏观、Fed FOMC | 提前知道催化时间 | Nasdaq 是非官方 endpoint，consensus 常为空，需一手核对 |
| 新闻 | CNBC、MarketWatch、CoinDesk RSS | 注意力与叙事扩散 | 只按标题匹配实体；近重复聚类；普通标题压低 surprise |
| 社交 | X API / webhook | 热点速度、作者信号 | Home timeline 需要 OAuth user token；帖子不是事实证明 |
| Crypto 市场 | Hyperliquid public info | funding、OI、volume、turnover、basis | 只读公开数据，不用账户/私钥 |
| Derivatives | OKX public API | liquidation、basis、funding、OI | 单交易所、recent window，不是剩余强平位 |
| 股票定位 | Nasdaq 期权链、short interest、FINRA | call/put pressure、做空拥挤 | 不能识别买方/卖方、开仓/平仓、对冲意图 |
| 股票价格 | Yahoo / Alpaca / Polygon | 分钟线、事件反应、成交量热度 | Yahoo 非官方；有 key 时优先 Alpaca/Polygon |

#### 已知数据源限制

- BLS RSS 从构建网络返回 403，默认禁用。
- Coinbase blog RSS 被 Cloudflare 403，未接入。
- Binance futures 与 Bybit 在当前网络地区受限，未接入 derivatives。
- Yahoo options 需要 crumb，Cboe delayed options 被 Cloudflare 403；期权链改用 Nasdaq。
- Stooq 分钟线被 JS verification 拦截，未接入。
- X 浏览器登录曾被 X 拒绝；正式路线是 X API OAuth/watchlist/webhook，不做绕过。

### 3.4 分析层设计

#### Attention radar

`event_radar/attention.py`

- 事件注意力 0–60：提及速度 vs 自身基线、来源广度、可信度×surprise、时效。
- 市场热度 0–40：
  - Crypto：Hyperliquid 全市场 day volume、turnover（volume/OI）、24h move、funding 拥挤、OI 变化。
  - 股票：session dollar volume、volume ratio vs 前几日中位数、session move、range。
- 动态发现：任何 Hyperliquid 上市币都可浮现；只有市场热、没有催化事件的标的会被标记为需要先找 catalyst。
- 自生成事件（positioning/attention/market_state）不进入事件注意力，避免反馈回路。
- 高分含义：值得写票据，不是开仓推荐。

#### Aoying event scoring

`event_radar/aoying.py`

评分拆解：

- credibility 15
- surprise 15
- attention 20
- transmission 15
- liquidity 10
- crowded / forced flow 10
- regime fit 10
- persistence bonus：sustainable +5，one-off/negative shock -3
- priced-in penalty：最高 -20
- freshness decay：按事件类型半衰期衰减

Buckets：

- `ticket_candidate`：总分 ≥70 且无 blocker，值得起草票据；
- `watch`：总分 ≥50；
- `fade_or_trap_watch`：高分但已 priced-in 且 positioning 极端；
- `ignore`：其余。

Blockers 包括方向未定、likely priced in、流动性太薄、注意力未确认、regime hostile、事件过期。

设计意图：系统必须敢于说“没有机会”。2026-12-12 多次实测最高分约 45，全部 ignore，日报输出 watchlist only。这不是失败，而是纪律在工作。

#### Transmission chains

`event_radar/transmission.py` + `event_radar/entities.py`

- 多跳传导：direct → first-order → second-order → third-order。
- 每条路径带 channel、strength、sign、liquidity、asset type、lag prior、implied direction。
- 符号沿路径相乘。例如 hot CPI 可通过 rates/liquidity 通道给 TLT/QQQ/BTC short bias。
- Discovery score 奖励强传导、高流动性、注意力正在形成；惩罚已经很热、已经大涨、可能 priced-in。
- 状态：`direct`、`attention_forming`、`quiet_not_hot`、`already_hot`。
- 日报只展示 quiet transmission candidates，避免把已经热透的标的当机会。

#### Regime / liquidity

`event_radar/regime.py`

输入：

- Crypto：majors 24h、breadth、aggregate/median turnover、funding median、extreme funding share、收益离散度；
- 股票：QQQ、SPY、SMH、TLT、GLD 最新 session move。

输出：

- label：`risk_on_trend`、`risk_on_range`、`neutral_range`、`defensive_range`、`risk_off`、`euphoric_crowded`、`liquidity_stress`
- risk score、liquidity score、trend strength、crowding、event friendliness、regime fit
- size multiplier：0x / 0.4x / 0.7x / 1.0x
- playbooks：追随、回踩 reclaim、fade extremes、或不新增事件风险

Regime 是仓位与打法过滤器，不是方向预测器。

#### Crowded / forced flow

`event_radar/crowded.py`

核心区分 **fuel vs trap**：

- 空头付极端 funding 且价格 reclaim：squeeze fuel；
- 空头付极端 funding 但价格已经跌完：追空 trap；
- 多头同理镜像。

Crypto 输入：funding、turnover/OI、24h move、day volume。
股票输入：期权 premium skew、P/C volume/OI、short days-to-cover、short interest 变化、FINRA short-volume ratio、volume ratio、session move。

未知项必须明说：期权买卖方与开平仓未知、dealer hedge 方向未知、FINRA short volume 含做市/对冲。

#### Liquidation / basis

`event_radar/derivatives.py`

- Hyperliquid：mark/oracle basis、premium、funding、OI、turnover；
- OKX：mark/index basis、funding、OI、recent liquidation orders；
- Liquidation 按合约面值换算名义金额，拆 long/short liquidation、imbalance、liquidation/OI、cascade score；
- 标签：`long_liquidation_cascade`、`short_liquidation_squeeze`、`basis_premium_extreme`、`basis_discount_extreme`、`liquidations_elevated`、`derivatives_calm`。

边界：这是单交易所 capped recent window 的已执行强平，不是全市场剩余 liquidation levels。

### 3.5 决策与纪律层

#### Ticket

`event_radar/tickets.py`

每张票据必须有：

- thesis
- forced_flow
- trigger
- invalidation
- target
- entry zone
- time stop / expiry
- max_risk_pct
- cluster
- evidence
- unknowns
- sizing

批准门槛：

- side 不能是 watch；
- trigger/invalidation/target 齐全；
- long 要求 invalidation < trigger < target；short 相反；
- reward/risk ≥1.5R；
- max risk >0 且 ≤1% equity；
- 未过期；
- thesis 与 forced flow 非空。

#### Auto-draft

`event_radar/draft.py`

自动草稿合成 Aoying score、transmission、crowded、regime size、机械 swing/volatility 占位 levels、2R target、sizing、evidence、unknowns、human blockers。

硬门：

- `ignore` bucket 默认拒绝起草，`--force` 只用于研究脚手架；
- 方向未定拒绝，除非人工判断后传 `--side`；
- 自动草稿强制 `draft_research`；
- 机械 levels 不能直接批准，必须人工换成结构位；
- `--preview` 不保存；
- 无下单代码。

#### Preflight

`event_radar/preflight.py`

执行前检查 PASS/WARN/BLOCK：

- ticket discipline
- human levels（auto-draft 占位 levels BLOCK）
- reward/risk（<1.5R BLOCK，1.5–2R WARN）
- price location（越过 invalidation/target BLOCK；离 trigger >0.5R WARN chase）
- regime size（x0 BLOCK；x0.4/x0.7 WARN 并缩放 sizing）
- Aoying bucket（ignore BLOCK；fade/trap WARN）
- crowded trap（trap ≥70 且与票据同侧 BLOCK）
- derivatives cascade（cascade ≥75 且 forced flow 与票据相反 BLOCK；cascade ≥45 或 |basis| ≥30bp WARN）
- cluster risk
- daily loss
- calendar 近期催化

Preflight 是纪律门，不是下单；approve 仍需人工。

#### Outcome / review

`event_radar/outcomes.py`

记录 skipped、not_triggered、triggered_not_filled、filled_open、closed、expired、invalidated，以及 entry/exit、fees、slippage、PnL、planned risk、realized R、MFE/MAE、exit reason、mistake tags、lesson。

Review 聚合 win rate、expectancy R、total R/PnL、average win/loss、slippage、MFE capture、mistake counts。系统明确警告：几张票据的 expectancy 不是 edge 估计，先用来找流程漏洞。

#### Strategy validation

`event_radar/validation.py`

- 试验先登记：family、hypothesis、strategy、params、universe/timeframe、point-in-time、costs included、train/test window、kill criteria；
- 同 family 试验数 = 多重检验分母；
- R-series 指标：expectancy、t-stat、Bonferroni、bootstrap CI、win rate、profit factor、max drawdown；
- walk-forward folds；
- parameter perturbation robustness；
- promotion gates：point-in-time、costs included、≥30 trades、positive expectancy、bootstrap CI 下界 >0、t-stat 过多重检验、drawdown 不超限、OOS positive、参数扰动 positive fraction ≥60%。

第一个登记试验是 `event-ticket/pullback-reclaim-v1`，只存在于云端主库；本地 Mac 需要本地登记，trial count 才会本地累积。SQLite 不随 git pull 同步。

### 3.6 输出层

#### Aoying daily

`event_radar/aoying_daily.py`

日报包含：

- Action queue：写票据 / fade-trap watch / no forced trade；
- Regime/liquidity 与 size multiplier；
- Attention radar；
- Aoying event scores 与 blockers；
- Crowded/forced flow；
- Liquidation/basis；
- Quiet transmission candidates；
- Calendar next 7 days；
- Open/draft tickets。

#### Watch / alerts

`event_radar/alerts.py`

- 告警持久化到 SQLite，重启不重发；
- 同事件只告警一次；
- 近重复按 entity + source type + 标题关键词聚类，默认 12 小时 cooldown；
- 分数跳升 ≥10 才突破 cooldown；
- 默认最大事件年龄 48 小时；
- 可选 JSONL log 与 generic webhook；
- `watch --aoying-daily` 每轮刷新日报。

#### 本地一键运行

`scripts/run_aoying.sh`

- `quick`：建 venv/装依赖 → ingest → derivatives → daily；
- `full --open`：再加 SEC、交易所公告、Hyperliquid universe diff、财报/宏观/FOMC 日历，Mac 打开报告；
- `watch`：5 分钟 watch + 日报刷新 + alerts log；
- `test`：单元测试；
- 单步失败警告但继续；
- 不下单、不读钱包私钥。

2026-12-12 云端等价 `full` 实测 9 步全 OK，约 4 分 44 秒，慢点是 Nasdaq 日历。结论仍是 no ticket candidate、neutral_range、size x0.4、watchlist only。

### 3.7 Hyperliquid lab 与事件雷达的关系

仓库里有两层：

1. **Hyperliquid lab**（`main.py`、`hl_client.py`、`strategies.py`、`risk.py` 等）
   - paper/testnet/live 模式；
   - market maker baseline；
   - 数据收集、回测；
   - live 硬风控；
   - Docker/Gluetun per-app VPN 示例；
   - Railway 配置示例。
   - 这是执行与实验层，不是当前主线中心。

2. **Event radar / Aoying system**（`event_radar/`）
   - 当前主线；
   - 研究、评分、传导、regime、crowded、derivatives、票据、preflight、复盘、验证；
   - 没有下单代码。

未来如果要接执行，必须先通过票据、preflight、验证、人工批准，再考虑小额、硬上限、可审计的执行适配器。不能让 LLM 自然语言判断直接变成无约束订单。

### 3.8 安全与合规设计

- `.env`、token、私钥、数据库、报告、缓存不进 GitHub。
- SEC 联系邮箱、X token、webhook token、Alpaca/Polygon key 只放本地 `.env`。
- X OAuth token 存 `data/x_oauth.json`，chmod 600；refresh token 轮换后立即保存。
- Webhook 默认 localhost；远程使用需要 TLS + reverse proxy + token。
- 第三方代码先审计 referral code、builder fee、key handling，再运行。已审计的 starter-bots 默认 referral code 为 `CONCEPT211`，可用 `HL_REFERRAL=off` 关闭；本项目没有导入其 client/risk 实现。
- 数据源地区/条款限制不绕过；被 block 就明确记录并换可用源。
- 每次 GitHub push 都需要 PM 单独批准；manifest 明确排除 `.env`、`data/`、`.venv/`、cache、第三方 `reference/`。

---

## 4. 项目如何实现目的

### 4.1 从“想拿大结果”到可执行流程

| PM 目的 | 系统机制 | 输出 |
|---|---|---|
| 发现热点 | RSS/SEC/交易所/X/日历 ingest + attention radar | 热点排名、事件速度、市场热度 |
| 判断是否值得打 | Aoying score + blockers + priced-in | ticket_candidate / watch / fade-trap / ignore |
| 找二阶机会 | Transmission graph + quiet discovery | 传导路径、quiet candidates |
| 识别被迫交易 | Crowded fuel/trap + derivatives cascade | squeeze fuel、trap watch、cascade |
| 控制 regime 风险 | Regime fit + size multiplier | 0x/0.4x/0.7x/1.0x 仓位缩放 |
| 避免冲动下单 | Ticket + auto-draft gates + preflight | PASS/WARN/BLOCK |
| 避免编造目标 | RR 门槛 + target 必填 | 缺 target 直接 BLOCK |
| 积累真实 edge | Outcome review + validation registry | R、expectancy、OOS、promotion gates |
| 长期可运行 | 一键脚本、watch、alerts 去重、本地 DB | 日报、告警、复盘记录 |

### 4.2 一次典型工作流

1. 早上或事件发生后运行：

   ```bash
   ./scripts/run_aoying.sh full --open
   ```

2. 先看 action queue：
   - 有 ticket candidate：核对一手来源，再起草票据；
   - fade/trap watch：不追，等待关键位；
   - no ticket candidate：不交易，只观察。

3. 对候选事件运行：

   ```bash
   .venv/bin/python -m event_radar transmission <SYMBOL> --direction 1
   .venv/bin/python -m event_radar crowded <SYMBOL>
   .venv/bin/python -m event_radar derivatives <SYMBOL>
   .venv/bin/python -m event_radar draft-ticket <event_id> --preview
   ```

4. 人工把机械 levels 换成结构位，确认 trigger/invalidation/target/risk。

5. 执行前：

   ```bash
   .venv/bin/python -m event_radar preflight <ticket_id> --equity <equity> --refresh-derivatives
   ```

6. 只有 preflight 不 BLOCK、且人工批准后，才考虑手动执行。系统本身不下单。

7. 无论成交、跳过、未触发、失效，都记录 outcome：

   ```bash
   .venv/bin/python -m event_radar outcome <ticket_id> --status skipped --reason "..." --lesson "..."
   .venv/bin/python -m event_radar review
   ```

8. 策略想法先登记，再验证：

   ```bash
   .venv/bin/python -m event_radar experiment-register ...
   .venv/bin/python -m event_radar experiment-run <experiment_id> --from-outcomes
   .venv/bin/python -m event_radar validation-report
   ```

### 4.3 为什么“没有机会”也是系统价值

熬鹰式机会不是每天都有。系统如果每天都硬凑一个 setup，就会把噪音交易包装成纪律。

本项目在 2026-12-12 的多次实测中，最高 Aoying 分数约 45，全部 ignore；regime 为 neutral_range、size x0.4；日报结论是 watchlist only。按 PM 目的，这正是系统应该给出的答案：

- 热点存在（META、AVGO、MON、DYM attention 高）；
- 但事件要么方向未定，要么已 priced-in，要么 crowded trap；
- 没有足够赔率，就不写票据、不追、不把邮箱 setup 塞进系统。

长期存活来自少犯大错；大结果来自少数高质量凸性机会。系统同时服务这两件事。

---

## 5. 项目已完成项

### 5.1 Hyperliquid lab 基础

- [x] Paper/testnet/live 三种模式骨架
- [x] Hyperliquid public market data、WebSocket、candles
- [x] 价格/数量 rounding 修复：最多 5 位有效数字、资产小数位、$10 最小名义金额
- [x] Live 硬风控：确认短语、默认 $100 单笔、$500 仓位、$50 日亏损 halt、1x leverage
- [x] Agent wallet 设计、dead man's switch、逐轮对账、reduce-only IOC 平仓
- [x] Market maker baseline：双边报价、inventory skew、requote threshold
- [x] 数据收集与回测骨架
- [x] Docker/Gluetun per-app VPN 示例与 Railway 配置示例
- [x] 第三方 starter-bots 审计：referral code、key handling、rounding bug
- [x] 未下真实订单、未使用真实私钥

### 5.2 事件雷达基础

- [x] Point-in-time SQLite event store
- [x] Fed/EIA RSS、CNBC/MarketWatch/CoinDesk 新闻 RSS
- [x] 新闻近重复聚类、标题实体匹配、普通标题降噪
- [x] Hyperliquid funding/OI market snapshot
- [x] Manual event、JSONL import
- [x] X/news webhook receiver：token 保护、payload 规范化、作者可信度先验
- [x] Legacy explainable scoring 与 staleness decay
- [x] Routine Fed release 不误判为 rates event

### 5.3 一手源与日历

- [x] SEC EDGAR 8-K/10-Q/10-K ingest
- [x] SEC 8-K item 标签、surprise/direction priors
- [x] Nasdaq earnings calendar
- [x] Nasdaq macro calendar
- [x] Fed FOMC calendar
- [x] Binance/OKX listing/delisting announcements
- [x] Hyperliquid universe snapshot diff
- [x] Calendar 与 occurred events 分表存储

### 5.4 价格、反应与定位数据

- [x] Equity minute price source：Yahoo 默认，Alpaca/Polygon 可选
- [x] Yahoo cumulative volume 双计修复、周末零量 placeholder 修复
- [x] Post-event price reactions：1/5/15/60/240/1440 分钟、MFE/MAE 风格 runup/drawdown、volume ratio、priced-in estimate
- [x] Nasdaq option-chain snapshots：P/C、premium proxy、unusual volume/OI、OI/volume diff
- [x] Nasdaq short interest、days to cover
- [x] FINRA Reg SHO short volume
- [x] Positioning noise gate：OI 与 premium 门槛，避免小 OI 噪音事件

### 5.5 熬鹰主线

- [x] `AOYING_SYSTEM.md` 设计原则与路线图
- [x] Default universe 重构为传导节点，crypto beta 动态发现
- [x] Attention radar：事件注意力 + Hyperliquid 全市场热度 + equity volume heat
- [x] Aoying event scoring：buckets、blockers、persistence、priced-in、freshness
- [x] Transmission chains：多跳、符号、quiet second-order discovery
- [x] Regime/liquidity：label、fit、size multiplier、playbooks
- [x] Crowded/forced-flow：fuel vs trap
- [x] Ticket auto-draft：ignore 拒绝、draft_research、机械 levels 不可直接批准
- [x] Watch integrated Aoying daily report
- [x] Execution preflight checklist：PASS/WARN/BLOCK
- [x] Liquidation/basis：Hyperliquid basis + OKX liquidation/basis/funding/OI
- [x] Derivatives 接入日报与 preflight
- [x] 本地一键运行脚本 `scripts/run_aoying.sh`
- [x] 每日自动跑 `scripts/daily_aoying.sh` + launchd 模板（工作日 08:00/17:30）+ `AUTOMATION.md`；单实例锁、日志轮转、X 抓取仅在 token 配置时运行
- [x] `AGENTS.md`：其他 agent 的 how-to-run 与硬边界

### 5.6 票据、复盘与验证

- [x] Trade ticket model 与 approval gates
- [x] Sizing from invalidation distance、notional cap
- [x] Ticket outcome backfill：status、R、MFE/MAE、slippage、mistakes、lesson
- [x] Outcome review aggregates
- [x] Strategy validation registry：pre-registration、trial count、Bonferroni、bootstrap、walk-forward、parameter perturbation、promotion gates
- [x] 第一个试验 `event-ticket/pullback-reclaim-v1` 已在云端主库登记
- [x] 风险预算 v1 定版并写入系统（2026-12-14 PM 批准原样）：base 0.25%、单票/cluster 0.50%、open/日亏 1.00%、周亏 2.00%、satellite 5.00%、notional 20%、最低 1.5R、连亏 4 笔暂停；ticket/draft/preflight 全部读 `risk_budget.json`
- [x] Sample library / outcome 样本积累：pending queue、completeness、process 与 closed 分离、30-closed 进度、JSONL/CSV 导出；日报 action queue 带 pending 回填提醒
- [x] 第一张真实票据 outcome 回填（process 样本，pass rule worked）；closed eligible 0/30，如实显示

### 5.7 X 关注源

- [x] `X_SOURCE.md` 三条路线：home timeline OAuth、watchlist API、webhook
- [x] `x-status`：不泄露 secret 的配置状态
- [x] `x-accounts`：watchlist 账号增删查
- [x] `x-fetch --mode watchlist`：公开账号 timeline + since_id 增量
- [x] `x-fetch --mode home`：Following reverse-chronological timeline
- [x] OAuth PKCE login：localhost callback、state 校验、code 立即换 token
- [x] Refresh flow：rotating refresh token 立即保存，home fetch 自动 refresh
- [x] Token 本地 chmod 600 存储，不进 GitHub
- [x] Watchlist 名单 v1 定版（2026-12-15 PM 确认）：18 个账号写入 `DEFAULT_WATCH_ACCOUNTS` 默认值 + credibility prior（一手 0.90–0.97 / 快讯 0.68–0.85 / 事件源头 0.72–0.88 / crypto 低权重 0.55–0.68）

### 5.8 工程与交付

- [x] GitHub 仓库 `fzheng/hyperliquid-lab`，public，`main` 分支
- [x] 每次 push 单独批准、manifest 排除 `.env`、远端 head 验证
- [x] PM 本地 Mac clone 路径与 SSH remote 约定
- [x] README、EVENT_RADAR、AOYING_SYSTEM、X_SOURCE、DESIGN、AUTOMATION、AGENTS 文档
- [x] 33 个事件雷达单元测试通过（2026-12-15）
- [x] `full` 一键运行端到端实测通过

### 5.9 关键提交记录

| Commit | 内容 |
|---|---|
| `0200842` | Initial commit: Hyperliquid lab and event radar |
| `394b4e5` | SEC filings and earnings calendar |
| `f0e3011` | Post-event price reactions |
| `e6023a0` | Ticket outcome review |
| `62bd51f` | X and news event flow |
| `bb85888` | Macro calendar and exchange announcements |
| `5098679` | Equity minute price source |
| `bed92ec` | Watch alert dedupe and daily report |
| `0aac092` | Options and short positioning data |
| `aa1e20e` | Strategy validation registry |
| `cc68b3d` | Refactor around Aoying system universe |
| `55c9c3d` | Aoying attention radar |
| `0675df3` | Aoying event scoring model |
| `bf01306` | Transmission, regime, and equity heat |
| `9601416` | Crowded flow and ticket auto-draft |
| `eed9071` | Integrated Aoying daily report |
| `49e927b` | Execution preflight checklist |
| `f5ca3b8` | Liquidation and basis data |
| `1f8dfd5` | Local Aoying runner |
| `17cdca9` | X source and derivatives integration |
| `39f6dc5` | X OAuth refresh flow |
| `1199c96` | Add DESIGN.md |
| `a6d339b` | Add risk budget v1 |
| `f19c2ef` | Add sample library and outcome accumulation |
| `98b3d94` | Add X watchlist v1 and daily automation |

---

## 6. 项目未完成项

### 6.1 需要 PM 提供输入才能完成

- [ ] **X Developer app 配置**：`X_CLIENT_ID`、confidential client 的 `X_CLIENT_SECRET`、callback URL、API credits/access。没有这些，OAuth/home timeline 不能真实拉取。
- [ ] **本地 Mac full 运行确认**：云端等价 full 已跑通；PM 本地 `git pull && ./scripts/run_aoying.sh full --open` 是否跑通、报告是否符合预期，尚未确认。
- [ ] **作者可信度调参**：v1 prior 已设；后续按真实抓取质量用 `data/author_credibility.json` 微调。
- [ ] **Stable core 与生活现金边界**：satellite 风险预算 v1 已定版；stable core 配置与生活现金隔离仍需 PM 定版。
- [x] ~~AVGO 票据 target 决策~~：2026-12-14 已按 pass 规则回填 not_triggered 关闭，旧 levels 作废，不补造 target。

### 6.2 数据层未完成

- [ ] X home/watchlist 真实数据接入验证：需要 token 后实测 rate limit、成本、字段完整性。
- [ ] 每 6 小时 X + 日报调度：OAuth refresh 已具备，但调度、去重、摘要格式、失败告警、成本上限未定版。
- [ ] 更可靠的股票分钟线：Yahoo 非官方；Alpaca/Polygon 需要 key。
- [ ] 期权流真实买卖方向：当前只有 chain snapshot 与 premium proxy，不能识别 buyer/seller、open/close、dealer hedge。
- [ ] 全市场 liquidation levels：当前只有 OKX recent executed liquidations；剩余强平簇需要更完整数据源或自建估算。
- [ ] Spot/perp basis 全市场：当前是 HL mark/oracle 与 OKX mark/index，不是完整现货-永续套利基差。
- [ ] BLS/Coinbase/Binance/Bybit 等被 block 数据源的替代方案。
- [ ] 新闻全文与一手源自动核对：当前新闻以标题为主，重大事件仍需人工核对 primary source。
- [ ] On-chain 数据：大额转账、交易所流入流出、稳定币流动、解锁日历未接入。

### 6.3 分析层未完成

- [ ] Attention/Aoying 评分校准：当前权重是先验，需要用 outcome 数据校准，而不是凭感觉调参。
- [ ] Priced-in 估计改进：当前是 heuristic，需要结合事件前价格、期权 IV、funding、basis、新闻扩散速度。
- [ ] Transmission graph 扩展：更多行业链、供应链、指数权重、ETF 流、相关性动态更新。
- [ ] Regime 模型验证：label 与 size multiplier 需要用历史事件结果验证。
- [ ] Crowded 模型校准：fuel/trap 阈值需要 outcome 数据支持。
- [ ] Derivatives cascade 阈值校准：cascade ≥60/75 是先验门槛，需要真实事件复盘。
- [ ] 事件持续性分类改进：sustainable vs one-off 目前靠关键词与来源类型。
- [ ] 多语言/中文社交源：熬鹰式事件常先在中文社区扩散，当前未系统接入。

### 6.4 决策与执行层未完成

- [ ] 票据样本积累：当前真实票据太少，expectancy 不能当 edge。
- [ ] 本地 validation registry 登记：本地 Mac 需要自己的 experiment registration。
- [ ] 成本模型定版：fees、spread、slippage、funding、borrow、tax 需要进入 validation。
- [ ] Paper/shadow trading 流程：用真实事件流模拟票据执行与滑点。
- [ ] 小额 live 执行适配器：只有在验证、preflight、人工批准、硬上限都齐备后才考虑。
- [ ] 组合层风险：跨票据相关性、总 delta、总 vega、保证金、强平距离未统一管理。
- [ ] 账户状态同步：Robinhood/Fidelity/IBKR/Hyperliquid 持仓与票据 cluster 风险未自动对账。

### 6.5 产品与工程未完成

- [ ] Web UI / dashboard：当前是 CLI + Markdown 报告。
- [ ] 告警渠道定版：JSONL/webhook 已有，Telegram/邮件/手机推送未定。
- [ ] 调度守护进程：每日 launchd 模板已备（待 PM 本地安装确认）；watch 长驻守护与失败告警未定版。
- [ ] 数据库备份与迁移：SQLite 本地文件，备份、恢复、schema migration 策略未写。
- [ ] 云端与本地 DB 同步策略：代码同步，数据不同步；是否需要同步、如何避免冲突未定。
- [ ] 成本监控：X API、数据源 API、LLM 调用成本上限与告警未接入。
- [ ] 安全审计：token 存储、webhook 暴露、第三方依赖、供应链风险需要定期复查。
- [ ] 文档持续更新：每次新增模块后同步 README/EVENT_RADAR/AOYING_SYSTEM/DESIGN。

### 6.6 研究问题未完成

- [ ] 熬鹰方法的可迁移部分到底有多大 edge？需要用本系统自己的票据样本回答，不能靠访谈叙事。
- [ ] 热点事件的半衰期分布：不同事件类型多久 priced-in？
- [ ] 二阶资产是否真的比一阶资产赔率更好？需要系统记录 discovery → outcome。
- [ ] Crowded fuel/trap 是否能预测 squeeze/反转？需要样本外验证。
- [ ] Regime size multiplier 是否改善 drawdown-adjusted return？
- [ ] AI 在事件分类、传导映射、反方论证上是否比规则系统更好？需要 A/B 与 trial registry。

---

## 7. 路线图建议

### P0：先让系统每天能用

1. PM 本地 `git pull` 后装 launchd 每日自动跑，确认日报可读、速度可接受。
2. 配 X Developer token，实测 `x-fetch --mode watchlist`（名单已定版 18 个）。
3. 每张候选票据都记录 outcome，包括 skipped/not_triggered；pending queue 清零为常态。

### P1：积累样本与校准

1. 本地登记 validation experiment。
2. 积累至少 30 张闭环票据后再谈 expectancy。
3. 用 outcome 校准 attention/aoying/crowded/regime 阈值。
4. 把成本模型补进 validation。

### P2：自动化但不失控

1. 每 6 小时 X Following 时间线摘要（需 home timeline 实测成功后才建调度），带成本上限和失败告警。
2. Watch 守护进程与手机告警。
3. Paper/shadow execution。
4. 组合层风险与账户对账。

### P3：小额实盘验证

只有同时满足以下条件才考虑：

- 策略通过 validation promotion gates；
- preflight 长期稳定；
- 人工批准流程不被绕过；
- 单笔、单日、总回撤硬上限；
- 执行适配器可审计、可 kill、可对账；
- PM 明确批准每一步。

---

## 8. 设计原则总结

1. **热点优先，setup 其次。**
2. **注意力是线索，不是信号。**
3. **二阶资产优先于追一阶。**
4. **谁被迫交易，比谁看多看空更重要。**
5. **Regime 决定仓位，不决定幻想。**
6. **没有 trigger/invalidation/target/risk，就没有票据。**
7. **缺 target 就 BLOCK，不编目标价。**
8. **自动草稿不能自动批准。**
9. **Preflight 是纪律门，不是下单按钮。**
10. **先登记试验，再看结果；先复盘流程，再谈 edge。**
11. **没有机会时，watchlist only 是正确输出。**
12. **Token、私钥、数据库不进 GitHub。**
13. **每次 push 单独批准。**
14. **邮箱 setup 不能定义系统。**

---

## 9. 相关文档

- `README.md`：项目入口与命令
- `AOYING_SYSTEM.md`：熬鹰系统原则与路线图
- `EVENT_RADAR.md`：事件雷达模块与命令细节
- `X_SOURCE.md`：X 关注源三条路线与 OAuth 配置
- `AUTOMATION.md`：每日自动跑（launchd/cron）
- `AGENTS.md`：其他 agent 的 how-to-run 与硬边界
- `scripts/run_aoying.sh` / `scripts/daily_aoying.sh`：本地一键与每日运行
- `tests/test_event_radar.py`：事件雷达单元测试

---

## 10. 附录：风险预算 / 样本库 / 每日自动跑细节

风险预算 v1 已写入 `risk_budget.json`：base ticket 0.25%、单票上限 0.50%、cluster 0.50%、总 open risk 1.00%、日亏停 1.00%、周亏停 2.00%、satellite drawdown 停/复盘 5.00%、单票 notional 上限 20%、最低 RR 1.5R、偏好 RR 2.0R、连亏 4 笔暂停。查看：`.venv/bin/python -m event_radar risk-budget --equity 100000`。本地覆盖可放 `data/risk_budget.json` 或用 `AOYING_RISK_BUDGET` 指定路径。

### Sample library / outcome 样本积累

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

### 每日自动跑

`scripts/daily_aoying.sh` 一次运行完成 ingest + derivatives + watch 告警 + 日报 + 样本导出，
macOS launchd 模板在 `scripts/com.fzheng.aoying-daily.plist`（工作日 08:00 / 17:30），
说明见 `AUTOMATION.md`。自动化只产出报告和告警，不下单。

