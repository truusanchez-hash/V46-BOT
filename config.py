"""Configuracion del bot (todo por variables de entorno)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass


def _s(name: str, default: str = "") -> str:
    v = os.getenv(name)
    return default if v is None or v.strip() == "" else v.strip()


def _b(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "y", "on", "si", "sí")


def _f(name: str, default: float) -> float:
    return float(_s(name, str(default)))


def _i(name: str, default: int) -> int:
    return int(float(_s(name, str(default))))


def _l(name: str, default: str) -> list[str]:
    return [x.strip() for x in _s(name, default).split(",") if x.strip()]


LONG_DEFAULT = (
    "Confirmed Bullish Breakout,Confirmed Bullish Retest,Confirmed Support Reaction,"
    "Confirmed Downside Liquidity Sweep,Confirmed Bullish RSI Divergence"
)
SHORT_DEFAULT = (
    "Confirmed Bearish Breakdown,Confirmed Bearish Retest,Confirmed Resistance Reaction,"
    "Confirmed Upside Liquidity Sweep,Confirmed Bearish RSI Divergence"
)


@dataclass
class Config:
    symbols: list[str] = field(default_factory=lambda: ["BTCUSDT"])
    timeframe: str = "15m"
    history_bars: int = 1200
    data_source: str = "binance"  # binance | bingx
    binance_market: str = "futures"  # futures | spot
    poll_grace_seconds: int = 3
    log_level: str = "INFO"

    telegram_token: str = ""
    chat_id: str = ""
    alert_selection: str = "All"
    send_startup: bool = True

    trading_enabled: bool = False
    dry_run: bool = True
    bingx_key: str = ""
    bingx_secret: str = ""
    bingx_base: str = "https://open-api.bingx.com"
    position_mode: str = "auto"  # auto | hedge | oneway
    margin_mode: str = "ISOLATED"
    leverage: int = 5
    risk_pct: float = 1.0
    sl_atr_mult: float = 1.5
    rr: float = 2.0
    max_margin_pct: float = 30.0
    max_open_positions: int = 3
    max_daily_trades: int = 10
    cooldown_bars: int = 8
    min_conf_long: float = 60.0
    min_conf_short: float = 40.0
    min_adx: float = 0.0
    paper_equity: float = 1000.0
    fee_pct: float = 0.05
    long_triggers: set = field(default_factory=set)
    short_triggers: set = field(default_factory=set)

    @classmethod
    def load(cls) -> "Config":
        c = cls()
        c.symbols = [s.upper().replace("-", "").replace("/", "") for s in _l("SYMBOLS", "BTCUSDT,ETHUSDT")]
        c.timeframe = _s("TIMEFRAME", "15m")
        c.history_bars = min(_i("HISTORY_BARS", 1200), 1400)
        c.data_source = _s("DATA_SOURCE", "binance").lower()
        c.binance_market = _s("BINANCE_MARKET", "futures").lower()
        c.poll_grace_seconds = _i("POLL_GRACE_SECONDS", 3)
        c.log_level = _s("LOG_LEVEL", "INFO").upper()
        c.telegram_token = _s("TELEGRAM_BOT_TOKEN")
        c.chat_id = _s("TELEGRAM_CHAT_ID")
        c.alert_selection = _s("ALERT_SELECTION", "All")
        c.send_startup = _b("SEND_STARTUP_MESSAGE", True)
        c.trading_enabled = _b("TRADING_ENABLED", False)
        c.dry_run = _b("DRY_RUN", True)
        c.bingx_key = _s("BINGX_API_KEY")
        c.bingx_secret = _s("BINGX_API_SECRET")
        c.bingx_base = _s("BINGX_BASE_URL", "https://open-api.bingx.com").rstrip("/")
        c.position_mode = _s("POSITION_MODE", "auto").lower()
        c.margin_mode = _s("MARGIN_MODE", "ISOLATED").upper()
        c.leverage = _i("LEVERAGE", 5)
        c.risk_pct = _f("RISK_PCT", 1.0)
        c.sl_atr_mult = _f("SL_ATR_MULT", 1.5)
        c.rr = _f("RR", 2.0)
        c.max_margin_pct = _f("MAX_MARGIN_PCT", 30.0)
        c.max_open_positions = _i("MAX_OPEN_POSITIONS", 3)
        c.max_daily_trades = _i("MAX_DAILY_TRADES", 10)
        c.cooldown_bars = _i("COOLDOWN_BARS", 8)
        c.min_conf_long = _f("MIN_CONFLUENCE_LONG", 60)
        c.min_conf_short = _f("MIN_CONFLUENCE_SHORT", 40)
        c.min_adx = _f("MIN_ADX", 0)
        c.paper_equity = _f("PAPER_EQUITY", 1000)
        c.fee_pct = _f("FEE_PCT", 0.05)
        c.long_triggers = set(_l("LONG_TRIGGERS", LONG_DEFAULT))
        c.short_triggers = set(_l("SHORT_TRIGGERS", SHORT_DEFAULT))
        return c

    @property
    def live(self) -> bool:
        """True solo si se van a enviar ordenes reales a BingX."""
        return self.trading_enabled and not self.dry_run and bool(self.bingx_key and self.bingx_secret)
