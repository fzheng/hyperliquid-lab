# 熬鹰系统（Aoying-style trading system）

这不是邮箱扫描系统，也不是某几个 ticker 的 setup 集合。
目标是把熬鹰方法里可迁移的部分系统化：**热点事件、注意力、成交量/换手、传导链、流动性 regime、拥挤定位、快速失效、赔率优先、实际杠杆控制、凸性事件卫星仓**。

不可迁移的部分必须明确排除：债务状态下的风险偏好、不可复制的幸运窗口、把幸存者故事当收益承诺、用生活钱或借钱交易、事后挑最好看的试验。

## 1. 核心问题

系统每天只回答四个问题：

1. **哪里有热点事件？** 新闻、X、交易所公告、SEC、财报、宏观、链上/资金费率/OI、期权/做空定位。
2. **注意力是否正在形成？** 成交量、换手、价格反应、社交/新闻重复出现、跨市场同步异动。
3. **谁被强制交易？** 追涨 FOMO、空头回补、期权对冲、指数/上币/下币、清算、融资盘、做市商对冲。
4. **赔率是否值得下注？** 触发、失效、目标、时间止损、最大亏损预算先写清楚；没有失效点就没有交易。

## 2. Universe 不是 watchlist setup

默认 universe 是**事件传导节点**，不是推荐名单：

- Crypto majors：BTC、ETH、SOL、HYPE、XRP、DOGE。用于判断 regime、流动性和 beta。
- Crypto event beta：由交易所上币/下币、Hyperliquid universe diff、funding/OI 异常、新闻/X 热点动态发现，不预设小币名单。
- US equity event nodes：NVDA、AVGO、MU、SNDK、TSLA、COIN、MSTR、META、MSFT、AMZN、GOOGL、PLTR 等。它们是 AI/半导体、crypto beta、平台和注意力传导节点；出现在这里不等于有 setup。
- Macro nodes：FED、CPI、PPI、PCE、NFP、利率、美元、黄金、长债。用于判断风险偏好和流动性方向。

邮箱里的 UW scan、盘前计划、个股 setup 只能作为**外部输入之一**，不能定义 universe、评分权重或路线图。

## 3. 事件评分（熬鹰版）

事件分数应由这些因子组成，而不是由“某只股票今天被邮件提到”决定：

- **Credibility**：一手来源优先。SEC、交易所、公司、Fed、EIA 高于转述新闻和社交帖。
- **Surprise**：是否超出预期、是否改变现金流/供给/需求/监管/上市状态。
- **Attention velocity**：新闻/X 重复、成交量放大、换手上升、价格开始脱离噪音。
- **Transmission**：直接受影响资产、二阶受益/受损、跨市场映射是否清晰。
- **Liquidity**：能不能进出，价差和深度是否支持计划仓位。
- **Crowded positioning**：funding、OI、期权 volume/OI、short interest、short volume 是否形成燃料或陷阱。
- **Priced-in**：价格是否已经提前反应，追进去还剩多少赔率。
- **Regime fit**：当前是趋势、震荡、事件驱动、流动性枯竭还是风险收缩。regime 不对时降仓或不做。

高分只代表“值得写票据”，不代表自动开仓。

## 4. 交易票据

每张票据必须写：

- thesis：事件为什么会持续或为什么会反转
- forced flow：谁会被迫买/卖
- trigger：什么价格/时间/成交量条件确认
- invalidation：什么事实或价格证明错了
- target：目标在哪里，reward/risk 是否至少 1.5R
- time stop：多久不走就退出
- max risk：单笔最大亏损占 equity 百分比
- unknowns：还不知道什么，哪些数据不能识别方向

没有 trigger / invalidation / target 的票据只能观察，不能批准。

## 5. 仓位和杠杆

熬鹰可迁移的仓位原则：

- 看**实际杠杆**，不看截图名义杠杆。账户里留现金、逐步建仓、盈利后降杠杆，都会改变真实风险。
- 杠杆越低，越敢拿住盈利、越敢砍亏损；杠杆高到影响判断时，系统已经失效。
- 凸性事件仓是卫星仓，有预先定义的亏损预算；稳定核心和生活现金分开。
- 单笔风险、单事件簇风险、单日亏损、连续亏损停手机制都必须在开仓前写好。
- 不用生活钱，不借钱，不因为回本压力改止损。

## 6. AI 的角色

AI 负责：

- 收集、去重、聚类事件
- 识别实体和传导链
- 估计 priced-in 和注意力速度
- 生成票据草稿和反方理由
- 登记试验、计算验证指标、复盘错误标签
- 监控失效条件和风险预算

AI 不负责：

- 把自然语言判断直接变成无约束下单
- 预测价格并包装成确定性
- 事后改写事件时间、评分或试验记录
- 用邮箱 setup 替代系统设计

确定性程序负责风控门槛；人负责是否下注、仓位预算和停止。

## 7. 验证

每个策略 family 先登记再运行：

- hypothesis 和 kill criteria 先写
- family 试验数进入多重检验分母
- point-in-time 数据、成本、滑点、funding 必须计入
- walk-forward / OOS expectancy 必须为正
- 参数扰动不能只有孤峰
- bootstrap CI、t-stat、max drawdown R 一起看

少数几笔盈利不是 edge。系统先找流程漏洞，再谈放大。

## 8. 当前代码映射

- `event_radar/`：事件存储、评分、传导、票据、outcome、验证登记
- `event_radar/universe.py`：熬鹰系统默认 universe
- `event_radar/attention.py`：热点/注意力/换手雷达（事件速度与来源广度 0-60 + Hyperliquid 全市场热度 + 股票成交量热度 0-40；无市场数据时标 unknown，不当作零热度）
- `event_radar/derivatives.py`：liquidation / basis（Hyperliquid mark-oracle basis + OKX mark-index basis、funding、OI、recent liquidation orders；cascade score）
- `event_radar/preflight.py`：执行前风控检查清单（ticket discipline、human levels、RR、price location、regime、Aoying、crowded trap、cluster risk、daily loss、calendar；PASS/WARN/BLOCK）
- `event_radar/aoying_daily.py`：watch 整合日报（action queue、regime、attention、Aoying scores、crowded、quiet transmission、calendar、tickets）
- `event_radar/draft.py`：票据自动草稿（Aoying+transmission+crowded+regime 合成，机械占位 levels，强制 draft_research，人工确认结构位后才能 approve）
- `event_radar/crowded.py`：crowded/forced-flow 识别（crypto funding/turnover/move；equity options premium skew、short days-to-cover、FINRA ratio、volume ratio；fuel vs trap）
- `event_radar/regime.py`：regime/liquidity 判断（risk score、liquidity、trend、crowding、event friendliness、size multiplier、playbooks；`aoying-score` 默认自动接入）
- `event_radar/transmission.py`：多跳传导图和二阶资产发现（path/channel/sign/lag，discovery score 奖励强传导+流动性+注意力形成，惩罚 already hot）
- `event_radar/aoying.py`：熬鹰事件评分模型（credibility/surprise/attention/transmission/liquidity/crowded forced flow/regime/persistence，priced-in 惩罚，输出 ticket_candidate/watch/fade_or_trap_watch/ignore 和 blockers）
- `event_radar/positioning.py`：期权/OI/short 定位证据
- `event_radar/validation.py`：试验登记和 promotion gates
- `hyperliquid-lab` 主项目：paper/live 骨架、风控、数据收集；live 仍需显式确认和硬护栏

## 9. 路线图原则

后续功能按这个顺序判断价值：

1. 热点/注意力/成交量雷达（v1 已落地：`attention` 命令；股票侧成交量热度已接：equity event/index nodes 的 session dollar volume、volume ratio、move、range）
2. 熬鹰事件评分模型（v1 已落地：`aoying-score` 命令）
3. 传导链和二阶资产发现（v1 已落地：`transmission` / `transmission-event` 命令）
4. regime / liquidity 判断（v1 已落地：`regime` 命令）
5. 定位拥挤和强制流识别
6. 票据、outcome、验证闭环
7. 执行和风控自动化

任何新功能如果只是服务某个邮箱 setup，而不是服务上面七项，就不进主线。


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

## 每日自动跑

`scripts/daily_aoying.sh` 一次运行完成 ingest + derivatives + watch 告警 + 日报 + 样本导出，
macOS launchd 模板在 `scripts/com.fzheng.aoying-daily.plist`（工作日 08:00 / 17:30），
说明见 `AUTOMATION.md`。自动化只产出报告和告警，不下单。

