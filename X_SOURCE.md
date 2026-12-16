# X 关注源接入方案

目标：把 X 上的热点事件喂进熬鹰系统，而不是抓取整个信息流做无差别摘要。
系统只保存规范化事件、作者、时间、链接、cashtag 和 public metrics，并做近重复过滤。

## 三条路线

### 1. Home / Following timeline（最贴近“关注时间线”）

- Endpoint：`GET /2/users/{id}/timelines/reverse_chronological`
- 必须是 OAuth 2.0 user-context token，不能用 app-only bearer。
- Scopes：`tweet.read users.read follows.read`；要长期运行再加 `offline.access` 拿 refresh token。
- `{id}` 必须是 token 所属用户自己的 id。
- 先在 X Developer Console 建 app，启用 OAuth 2.0，callback 填
  `http://127.0.0.1:8765/callback`，本地 `.env` 填：

```bash
X_CLIENT_ID=
X_CLIENT_SECRET=
X_REDIRECT_URI=http://127.0.0.1:8765/callback
```

- 本地授权（PKCE + localhost callback，token 存 `data/x_oauth.json`，chmod 600）：

```bash
.venv/bin/python -m event_radar x-auth-login
.venv/bin/python -m event_radar x-status
.venv/bin/python -m event_radar x-fetch --mode home --max-results 50
.venv/bin/python -m event_radar x-refresh
```

access token 约 2 小时过期；`x-fetch --mode home` 会在过期前自动 refresh。
refresh token 会轮换，系统每次 refresh 后立即保存新 token。授权 code 只有约 30 秒，
所以 callback 收到后会立刻换 token。

### 2. Watchlist accounts（推荐先落地）

只盯一小批高信噪比账号，例如交易所、项目方、宏观/市场记者、熬鹰式事件源。
这比 Following 全量更符合事件雷达：少而准、可控成本、可给作者可信度先验。

- Endpoint：`GET /2/users/by/username/{username}` + `GET /2/users/{id}/tweets`
- Token：app bearer 或 user token 均可读公开账号，实际可用性取决于 X API access/pricing。
- 本地 `.env`：

```bash
X_BEARER_TOKEN=
X_WATCH_ACCOUNTS=elonmusk,federalreserve,secgov
```

- 或用本地账号文件 `data/x_accounts.json`：

```bash
.venv/bin/python -m event_radar x-accounts --add elonmusk,federalreserve,secgov
.venv/bin/python -m event_radar x-accounts
.venv/bin/python -m event_radar x-fetch --mode watchlist --max-accounts 20 --max-results 20
```

系统会把每个账号的 `since_id` 存到 `data/x_state.json`，下次只拉新帖，避免重复读和重复计费。
`--no-state` 只用于调试。

### 3. Webhook / automation（已落地，零 API 成本兜底）

已有本地 receiver：

```bash
.venv/bin/python -m event_radar webhook --host 127.0.0.1 --port 8787
```

IFTTT / Zapier / Make / 自写脚本把帖子 POST 到 `/events`，带
`X-Event-Radar-Token` 或 `Authorization: Bearer ...`。
不要把 receiver 直接暴露公网；远程使用需要 TLS + reverse proxy + token。

## 成本与风控

- X API 现在偏 pay-per-usage / access 分层，价格和可用 endpoint 会变；上线前以 Developer Console 为准。
- 默认限制：watchlist 最多 20 个账号、每账号最多 20 条；用 `since_id` 增量拉取。
- 不要做无界 retry；401/403 先停下来查 token scope/access，429 按 rate limit 等待。
- Token 只放本地 `.env`，不进 GitHub、不发聊天、不写日志。
- X 帖子是注意力信号，不是事实证明；进入 ticket 前仍要一手来源确认。

## 推荐落地顺序

1. Watchlist v1 已定版（18 个账号，见下）；配好 token 后跑通 `x-fetch --mode watchlist`。
2. 给账号调 `data/author_credibility.json`，观察 attention/aoying-score 是否被噪音污染。
3. 如果确实需要 Following 全量，再做 OAuth PKCE + refresh，并把每 6 小时总结接到 `aoying-daily`。
4. Webhook 作为无 API 额度时的兜底。

## Watchlist 名单 v1（2026-12-15 Feng 确认）

18 个账号，写入 `DEFAULT_WATCH_ACCOUNTS`（无本地 `data/x_accounts.json` / `X_WATCH_ACCOUNTS` 时的默认），
credibility prior 在 `event_radar/newsflow.py`：

- 一手/官方（0.90–0.97）：federalreserve, secgov, BLS_gov, binance, okx, coinbase, HyperliquidX
- 快讯/宏观（0.68–0.85，需一手确认）：DeItaone, FirstSquawk, NickTimiraos, KobeissiLetter, tier10k
- 事件源头（0.72–0.88）：elonmusk, nvidia, sama
- Crypto 低权重（0.55–0.68，只看 attention）：thankUcrypto, WuBlockchain, unusual_whales

本地覆盖：`x-accounts --add/--remove` 写 `data/x_accounts.json`，或设 `X_WATCH_ACCOUNTS`。
抓取仍需 X Developer token；名单本身不等于已接通。

