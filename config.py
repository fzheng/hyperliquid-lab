"""所有可调参数。只认 testnet，代码里没有任何主网地址。"""
import os

from dotenv import load_dotenv

load_dotenv()

TESTNET_API_URL = "https://api.hyperliquid-testnet.xyz"
TESTNET_WS_URL = "wss://api.hyperliquid-testnet.xyz/ws"
# paper 模式读主网公开行情（只读，不下单、不登录）
MAINNET_API_URL = "https://api.hyperliquid.xyz"
MAINNET_WS_URL = "wss://api.hyperliquid.xyz/ws"

MODE = os.getenv("HL_MODE", "paper").lower()  # paper | testnet | live
COIN = os.getenv("HL_COIN", "BTC")
MAIN_ADDRESS = os.getenv("HL_MAIN_ADDRESS", "")
AGENT_PRIVATE_KEY = os.getenv("HL_AGENT_PRIVATE_KEY", "")

# ---- 主网实盘硬开关 ----
# live 模式必须显式设置 HL_LIVE_CONFIRM=I_UNDERSTAND_THE_RISK，否则拒绝启动。
# 这是有意的摩擦：真钱操作不应该因为一个默认参数就发生。
LIVE_CONFIRM = os.getenv("HL_LIVE_CONFIRM", "")
LIVE_CONFIRM_PHRASE = "I_UNDERSTAND_THE_RISK"
LEVERAGE = int(os.getenv("HL_LEVERAGE", "1"))  # 默认 1x，需要杠杆自己调
ALLOW_EXISTING_POSITION = os.getenv("HL_ALLOW_EXISTING_POSITION", "false").lower() == "true"
# live 模式用更紧的独立限额（即使上面通用限额被调大也不会影响实盘）
LIVE_MAX_NOTIONAL = float(os.getenv("HL_LIVE_MAX_NOTIONAL", "500"))
LIVE_MAX_ORDER_NOTIONAL = float(os.getenv("HL_LIVE_MAX_ORDER_NOTIONAL", "100"))
LIVE_DAILY_LOSS_LIMIT = float(os.getenv("HL_LIVE_DAILY_LOSS_LIMIT", "50"))
LIVE_TRADE_LOG = os.path.join(os.path.dirname(__file__), "data", "live_trades.csv")

# 风控（名义金额，单位 USDC；paper/testnet 都是 mock 资金概念）
MAX_NOTIONAL = float(os.getenv("HL_MAX_NOTIONAL", "1000"))  # 单币种最大持仓名义
MAX_ORDER_NOTIONAL = float(os.getenv("HL_MAX_ORDER_NOTIONAL", "200"))  # 单笔最大名义
DAILY_LOSS_LIMIT = float(os.getenv("HL_DAILY_LOSS_LIMIT", "100"))  # 日亏损熔断
POLL_INTERVAL_S = float(os.getenv("HL_POLL_INTERVAL_S", "5"))  # 主循环间隔
DMS_INTERVAL_S = int(os.getenv("HL_DMS_INTERVAL_S", "3600"))  # dead man's switch 重设间隔
KILL_SWITCH_FILE = os.path.join(os.path.dirname(__file__), "kill.switch")

# 策略参数（均线示例）
MA_FAST = int(os.getenv("HL_MA_FAST", "10"))
MA_SLOW = int(os.getenv("HL_MA_SLOW", "30"))

# 做市参数（--strategy mm），改编自 starter-bots 的 market_maker.py
MM_SPREAD_BPS = float(os.getenv("HL_MM_SPREAD_BPS", "10"))   # 总报价价差，单位 bps
MM_SKEW_BPS = float(os.getenv("HL_MM_SKEW_BPS", "5"))        # 满仓时的最大倾斜
MM_REQUOTE_BPS = float(os.getenv("HL_MM_REQUOTE_BPS", "2"))  # 报价移动超过它才撤单重挂
MM_ORDER_USD = float(os.getenv("HL_MM_ORDER_USD", "25"))     # 每边挂单名义（须 ≥ $10）
MM_MAX_POSITION_USD = float(os.getenv("HL_MM_MAX_POSITION_USD", "100"))  # 倾斜用的满仓名义
