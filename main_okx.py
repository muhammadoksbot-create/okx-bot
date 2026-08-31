from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import requests


# ============================================================
# AUTO TRADE V2 - NFI X7 FUTURES - 7X LIVE CANDIDATE
# ============================================================
#
# Based on the previously used NFI X7 F2 signal-fix bootstrap.
#
# LOCKED BEHAVIOR:
# - Bybit USDT linear perpetual futures
# - NFI X7 native LONG + SHORT signals
# - 7x isolated leverage
# - max 2 simultaneous positions
# - 30% total wallet allocation => ~15% margin per slot
# - DCA / rebuy / averaging / pyramiding disabled
# - exchange stoploss enabled, MarkPrice trigger
# - maximum hold 30 days
# - 10-pair universe used by the tested candidate
#
# SAFETY:
# - LIVE_ENABLE defaults to false.
# - Set LIVE_ENABLE=true only when you intentionally want real orders.
# ============================================================

VERSION = "AUTO_TRADE_NFI_X7_7X_LIVE_CANDIDATE_V2_LEVERAGE_GUARD"

PINNED_COMMIT = "d09bafb3089e669a2d52cfa944490c3a911d2d86"

NFI_URL = (
    "https://raw.githubusercontent.com/iterativv/NostalgiaForInfinity/"
    f"{PINNED_COMMIT}/NostalgiaForInfinityX7.py"
)

# Hash of the pinned source after startup_candle_count is corrected to 800.
EXPECTED_CORRECTED_SHA256 = (
    "8d6f1485aa4afcce82cec9b3516828a315642cca3370f41ce8512edaa7596477"
)

ROOT = Path(os.getenv("BOT_ROOT", "/freqtrade"))
USER_DATA = ROOT / "user_data"
STRATEGY_DIR = USER_DATA / "strategies"
LOG_DIR = USER_DATA / "logs"

NFI_FILE = STRATEGY_DIR / "NostalgiaForInfinityX7.py"
WRAPPER_FILE = STRATEGY_DIR / "NFIX7Futures7xLive.py"
CONFIG_FILE = USER_DATA / "config.json"

LEVERAGE = 7.0
MAX_OPEN_TRADES = 2
TRADABLE_BALANCE_RATIO = 0.30

PAIRS = [
    "BTC/USDT:USDT",
    "ETH/USDT:USDT",
    "SOL/USDT:USDT",
    "XRP/USDT:USDT",
    "DOGE/USDT:USDT",
    "ADA/USDT:USDT",
    "LINK/USDT:USDT",
    "LTC/USDT:USDT",
    "BCH/USDT:USDT",
    "DOT/USDT:USDT",
]


def log(message: str) -> None:
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{now}] [BOOT] {message}", flush=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get_secret(*names: str) -> str:
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value

    # Backward-compatible fallback for the user's old deployment.
    # Environment variables still take priority.
    try:
        from config_okx import API_KEY as file_api_key
        from config_okx import SECRET_KEY as file_secret_key

        mapping = {
            "API_KEY": str(file_api_key or ""),
            "BYBIT_API_KEY": str(file_api_key or ""),
            "SECRET_KEY": str(file_secret_key or ""),
            "BYBIT_API_SECRET": str(file_secret_key or ""),
        }

        for name in names:
            value = mapping.get(name, "").strip()
            if value:
                return value
    except Exception:
        pass

    return ""


def download_corrected_nfi() -> None:
    STRATEGY_DIR.mkdir(parents=True, exist_ok=True)

    if NFI_FILE.exists():
        existing_hash = sha256_bytes(NFI_FILE.read_bytes())
        if existing_hash == EXPECTED_CORRECTED_SHA256:
            log("Pinned corrected NFI source already present")
            return

    last_error: Exception | None = None

    for attempt in range(1, 4):
        try:
            log(f"Downloading pinned NFI source: attempt {attempt}/3")
            response = requests.get(NFI_URL, timeout=45)
            response.raise_for_status()
            source = response.text

            source, replacements = re.subn(
                r"startup_candle_count(?:\s*:\s*int)?\s*=\s*\d+",
                "startup_candle_count: int = 800",
                source,
                count=1,
            )

            if replacements != 1:
                raise RuntimeError(
                    "Could not lock startup_candle_count to 800"
                )

            encoded = source.encode("utf-8")
            actual_hash = sha256_bytes(encoded)

            if actual_hash != EXPECTED_CORRECTED_SHA256:
                raise RuntimeError(
                    "Pinned NFI hash mismatch after correction: "
                    f"{actual_hash}"
                )

            NFI_FILE.write_bytes(encoded)
            log(f"NFI source verified: {actual_hash}")
            return

        except Exception as exc:
            last_error = exc
            log(f"NFI download failed: {exc}")
            if attempt < 3:
                time.sleep(3 * attempt)

    raise RuntimeError(
        f"Unable to prepare NFI source: {last_error}"
    )


WRAPPER_SOURCE = r"""
import logging
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd
from freqtrade.persistence import Trade
from NostalgiaForInfinityX7 import NostalgiaForInfinityX7

logger = logging.getLogger(__name__)


class NFIX7Futures7xLive(NostalgiaForInfinityX7):

    INTERFACE_VERSION = 3

    FORCE_7X_PAIRS = {
        "BTC/USDT:USDT",
        "ETH/USDT:USDT",
        "SOL/USDT:USDT",
        "XRP/USDT:USDT",
        "DOGE/USDT:USDT",
        "ADA/USDT:USDT",
        "LINK/USDT:USDT",
        "LTC/USDT:USDT",
        "BCH/USDT:USDT",
        "DOT/USDT:USDT",
    }

    startup_candle_count = 800

    # Stop behavior used by the tested NFI forward wrapper.
    stoploss = -0.50
    trailing_stop = False
    use_custom_stoploss = False

    # Native futures LONG + SHORT.
    can_short = True

    # Keep the parent feature flag available for its internal signal logic,
    # but hard-block every extra position adjustment below.
    grinding_enable = True
    position_adjustment_enable = False
    max_entry_position_adjustment = 0

    # 7x candidate.
    futures_mode_leverage = 7.0
    futures_mode_leverage_rebuy_mode = 7.0
    futures_mode_leverage_grind_mode = 7.0

    # Portfolio cap remains controlled by config max_open_trades=2.
    futures_max_open_trades_long = 2
    futures_max_open_trades_short = 2

    def __init__(self, config: dict) -> None:
        super().__init__(config)

        # Parent NFI may alter settings at runtime.
        # Re-lock only the candidate controls.
        self.startup_candle_count = 800
        self.can_short = True

        self.grinding_enable = True
        self.position_adjustment_enable = False
        self.max_entry_position_adjustment = 0

        self.futures_mode_leverage = 7.0
        self.futures_mode_leverage_rebuy_mode = 7.0
        self.futures_mode_leverage_grind_mode = 7.0

        self.futures_max_open_trades_long = 2
        self.futures_max_open_trades_short = 2

        self.stoploss = -0.50
        self.trailing_stop = False

    def bot_start(self, **kwargs) -> None:
        # Bybit/Freqtrade can occasionally report max_leverage=1 for a pair
        # even when the contract supports much more. The live XRP trade
        # showed exactly this mismatch while ADA correctly opened at 7x.
        parent_bot_start = getattr(super(), "bot_start", None)
        if callable(parent_bot_start):
            parent_bot_start(**kwargs)

        exchange = getattr(getattr(self, "dp", None), "_exchange", None)
        if exchange is None:
            logger.warning("7X_GUARD: exchange object unavailable at bot_start")
            return

        original = getattr(exchange, "get_max_leverage", None)
        if not callable(original):
            logger.warning("7X_GUARD: exchange.get_max_leverage unavailable")
            return

        if getattr(exchange, "_nfi_x7_floor_patch", False):
            return

        forced_pairs = set(self.FORCE_7X_PAIRS)

        def get_max_leverage_with_7x_floor(pair, *args, **kwargs):
            reported = float(original(pair, *args, **kwargs))
            if pair in forced_pairs and reported < 7.0:
                logger.warning(
                    "7X_GUARD: %s reported max_leverage=%s; using 7.0 floor",
                    pair,
                    reported,
                )
                return 7.0
            return reported

        exchange.get_max_leverage = get_max_leverage_with_7x_floor
        exchange._nfi_x7_floor_patch = True
        logger.info("7X_GUARD: max-leverage floor enabled for 10 locked pairs")

    @property
    def protections(self):
        # NFI timeframe = 5m.
        # 48 candles = 4h, 288 candles = 24h.
        return [
            {
                "method": "CooldownPeriod",
                "stop_duration_candles": 48,
            },
            {
                "method": "StoplossGuard",
                "lookback_period_candles": 288,
                "trade_limit": 3,
                "stop_duration_candles": 288,
                "required_profit": 0.0,
                "only_per_pair": False,
                "only_per_side": False,
            },
            {
                "method": "MaxDrawdown",
                "calculation_mode": "equity",
                "lookback_period_candles": 288,
                "trade_limit": 2,
                "stop_duration_candles": 288,
                "max_allowed_drawdown": 0.08,
            },
        ]

    def populate_entry_trend(self, dataframe: pd.DataFrame, metadata: dict) -> pd.DataFrame:
        # Call parent to compute signals without mutation.
        dataframe = super().populate_entry_trend(dataframe, metadata)
        
        # Diagnostic: log latest enter_long/enter_short signals.
        try:
            pair = metadata.get("pair", "?")
            if dataframe is None or dataframe.empty:
                return dataframe
            
            row = dataframe.iloc[-1]
            
            def _flag(value):
                try:
                    if value is None:
                        return 0
                    if isinstance(value, float) and value != value:
                        return 0
                    return 1 if bool(value) else 0
                except Exception:
                    return 0
            
            long_signal = _flag(row.get("enter_long", 0))
            short_signal = _flag(row.get("enter_short", 0))
            candle = row.get("date", "?")
            close = row.get("close", "?")
            tag = row.get("enter_tag", "")
            
            print(
                f"SIGNAL_AUDIT pair={pair} candle={candle} close={close} "
                f"long={long_signal} short={short_signal} tag={tag}",
                flush=True,
            )
        except Exception as exc:
            pair = metadata.get("pair", "?")
            print(f"SIGNAL_AUDIT_ERROR pair={pair} err={exc}", flush=True)
        
        return dataframe

    def custom_stake_amount(
        self,
        pair: str,
        current_time: datetime,
        current_rate: float,
        proposed_stake: float,
        min_stake: Optional[float],
        max_stake: float,
        leverage: float,
        entry_tag: Optional[str],
        side: str,
        **kwargs,
    ) -> float:
        # Config makes only 30% of wallet tradable.
        # With two slots this targets about 15% wallet margin per slot.
        stake = min(float(proposed_stake), float(max_stake))

        if min_stake is not None:
            stake = min(
                float(max_stake),
                max(stake, float(min_stake)),
            )

        return stake

    def leverage(
        self,
        pair: str,
        current_time: datetime,
        current_rate: float,
        proposed_leverage: float,
        max_leverage: float,
        entry_tag: Optional[str],
        side: str,
        **kwargs,
    ) -> float:
        reported_max = float(max_leverage)

        logger.info(
            "LEVERAGE_DECISION pair=%s side=%s tag=%s proposed=%s max=%s requested=7.0",
            pair,
            side,
            entry_tag,
            proposed_leverage,
            reported_max,
        )

        return 7.0

    def adjust_trade_position(
        self,
        trade: Trade,
        current_time: datetime,
        current_rate: float,
        current_profit: float,
        min_stake: Optional[float],
        max_stake: float,
        current_entry_rate: float,
        current_exit_rate: float,
        current_entry_profit: float,
        current_exit_profit: float,
        **kwargs,
    ):
        # Absolute lock:
        # no DCA, no rebuy, no averaging, no pyramiding.
        return None

    def custom_exit(
        self,
        pair: str,
        trade: Trade,
        current_time: datetime,
        current_rate: float,
        current_profit: float,
        **kwargs,
    ):
        if current_time - trade.open_date_utc >= timedelta(days=30):
            return "max_hold_30d"

        return super().custom_exit(
            pair=pair,
            trade=trade,
            current_time=current_time,
            current_rate=current_rate,
            current_profit=current_profit,
            **kwargs,
        )

    def confirm_trade_exit(
        self,
        pair: str,
        trade: Trade,
        order_type: str,
        amount: float,
        rate: float,
        time_in_force: str,
        exit_reason: str,
        current_time: datetime,
        **kwargs,
    ) -> bool:
        # Never allow original NFI confirmation logic to block hard exits.
        if exit_reason in {
            "stop_loss",
            "stoploss_on_exchange",
            "trailing_stop_loss",
            "liquidation",
            "emergency_exit",
        }:
            remove_target = getattr(self, "_remove_profit_target", None)
            if callable(remove_target):
                remove_target(pair)
            return True

        return super().confirm_trade_exit(
            pair=pair,
            trade=trade,
            order_type=order_type,
            amount=amount,
            rate=rate,
            time_in_force=time_in_force,
            exit_reason=exit_reason,
            current_time=current_time,
            **kwargs,
        )
"""


def write_wrapper() -> None:
    STRATEGY_DIR.mkdir(parents=True, exist_ok=True)
    WRAPPER_FILE.write_text(WRAPPER_SOURCE, encoding="utf-8")
    log("7x long+short wrapper written")


def write_config(live_enabled: bool) -> None:
    api_key = get_secret("BYBIT_API_KEY", "API_KEY")
    api_secret = get_secret("BYBIT_API_SECRET", "SECRET_KEY")

    telegram_token = os.getenv("TELEGRAM_TOKEN", "").strip()
    chat_id = os.getenv("CHAT_ID", "").strip()

    if live_enabled and (not api_key or not api_secret):
        raise RuntimeError(
            "LIVE_ENABLE=true but Bybit API key or secret is missing. "
            "Existing API_KEY / SECRET_KEY variables are supported."
        )

    config = {
        "$schema": "https://schema.freqtrade.io/schema.json",
        "bot_name": VERSION,
        "dry_run": not live_enabled,
        "dry_run_wallet": float(os.getenv("DRY_RUN_WALLET", "21")),

        "trading_mode": "futures",
        "margin_mode": "isolated",
        "liquidation_buffer": 0.08,

        "max_open_trades": MAX_OPEN_TRADES,
        "stake_currency": "USDT",
        "stake_amount": "unlimited",

        # 30% total wallet margin across max 2 slots.
        "tradable_balance_ratio": TRADABLE_BALANCE_RATIO,

        "fiat_display_currency": "USD",
        "timeframe": "5m",

        "use_exit_signal": True,
        "exit_profit_only": False,
        "ignore_roi_if_entry_signal": True,

        "force_entry_enable": False,
        "initial_state": "running",
        "cancel_open_orders_on_exit": True,

        "db_url": "sqlite:////freqtrade/user_data/tradesv3.sqlite",

        "exchange": {
            "name": "bybit",
            "key": api_key,
            "secret": api_secret,
            "ccxt_config": {
                "enableRateLimit": True,
                "options": {
                    "defaultType": "swap",
                    "defaultSettle": "USDT",
                },
            },
            "ccxt_async_config": {
                "enableRateLimit": True,
                "options": {
                    "defaultType": "swap",
                    "defaultSettle": "USDT",
                },
            },
            "pair_whitelist": PAIRS,
            "pair_blacklist": [
                ".*(BULL|BEAR|UP|DOWN|3L|3S|5L|5S)/.*"
            ],
        },

        "pairlists": [
            {"method": "StaticPairList"}
        ],

        "entry_pricing": {
            "price_side": "other",
            "use_order_book": True,
            "order_book_top": 1,
            "price_last_balance": 0.0,
            "check_depth_of_market": {
                "enabled": False,
                "bids_to_ask_delta": 1,
            },
        },

        "exit_pricing": {
            "price_side": "other",
            "use_order_book": True,
            "order_book_top": 1,
            "price_last_balance": 0.0,
        },

        "order_types": {
            "entry": "market",
            "exit": "market",
            "emergency_exit": "market",
            "force_entry": "market",
            "force_exit": "market",
            "stoploss": "market",
            "stoploss_on_exchange": True,
            "stoploss_on_exchange_interval": 60,
        },

        "stoploss_price_type": "mark",

        "order_time_in_force": {
            "entry": "IOC",
            "exit": "IOC",
        },

        "unfilledtimeout": {
            "entry": 1,
            "exit": 1,
            "exit_timeout_count": 0,
            "unit": "minutes",
        },

        "telegram": {
            "enabled": bool(telegram_token and chat_id),
            "token": telegram_token,
            "chat_id": chat_id,
            "reload": True,
            "balance_dust_level": 0.01,
        },

        "api_server": {
            "enabled": False,
            "listen_ip_address": "0.0.0.0",
            "listen_port": 8080,
            "verbosity": "error",
            "enable_openapi": False,
            "jwt_secret_key": "",
            "ws_token": "",
            "CORS_origins": [],
            "username": "",
            "password": "",
        },

        "internals": {
            "process_throttle_secs": 5,
            "heartbeat_interval": 60,
        },
    }

    CONFIG_FILE.write_text(
        json.dumps(config, indent=2),
        encoding="utf-8",
    )

    log(
        f"Config written: live={live_enabled}, "
        f"pairs={len(PAIRS)}, leverage={LEVERAGE}x"
    )


def static_verify(live_enabled: bool) -> None:
    nfi_hash = sha256_bytes(NFI_FILE.read_bytes())

    if nfi_hash != EXPECTED_CORRECTED_SHA256:
        raise RuntimeError(
            "NFI source verification failed: "
            f"{nfi_hash}"
        )

    config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))

    assert config["trading_mode"] == "futures"
    assert config["margin_mode"] == "isolated"
    assert config["max_open_trades"] == 2
    assert config["tradable_balance_ratio"] == 0.30
    assert config["dry_run"] is (not live_enabled)
    assert config["entry_pricing"]["price_side"] == "other"
    assert config["exit_pricing"]["price_side"] == "other"
    assert config["order_types"]["stoploss_on_exchange"] is True
    assert config["stoploss_price_type"] == "mark"
    assert len(config["exchange"]["pair_whitelist"]) == 10

    wrapper = WRAPPER_FILE.read_text(encoding="utf-8")

    required = [
        "class NFIX7Futures7xLive",
        "startup_candle_count = 800",
        "can_short = True",
        "grinding_enable = True",
        "position_adjustment_enable = False",
        "max_entry_position_adjustment = 0",
        "futures_mode_leverage = 7.0",
        "futures_max_open_trades_long = 2",
        "futures_max_open_trades_short = 2",
        "return 7.0",
        "7X_GUARD: max-leverage floor enabled for 10 locked pairs",
        "LEVERAGE_DECISION pair=%s",
        "return None",
    ]

    for token in required:
        if token not in wrapper:
            raise RuntimeError(
                f"Wrapper verification failed: {token}"
            )

    forbidden = [
        'dataframe.loc[:, "enter_short"] = 0',
        "self.can_short = False",
        "can_short = False",
        "return min(5.0, float(max_leverage))",
        "return min(7.0, float(max_leverage))",
    ]

    for token in forbidden:
        if token in wrapper:
            raise RuntimeError(
                f"Forbidden/old behavior still present: {token}"
            )

    log("STATIC VERIFY PASS")
    log(
        "7x isolated | LONG+SHORT | max 2 positions | "
        "~15% wallet margin/slot | no DCA/rebuy/pyramiding | "
        "MarkPrice exchange SL enabled"
    )


def start_freqtrade() -> None:
    command = [
        "freqtrade",
        "trade",
        "--config",
        str(CONFIG_FILE),
        "--strategy",
        "NFIX7Futures7xLive",
        "--strategy-path",
        str(STRATEGY_DIR),
        "--logfile",
        str(LOG_DIR / "freqtrade.log"),
    ]

    live_enabled = (
        os.getenv("LIVE_ENABLE", "false").strip().lower() == "true"
    )

    log(
        "Starting Freqtrade in "
        + ("LIVE REAL-MONEY MODE" if live_enabled else "DRY-RUN MODE")
    )

    os.execvp(command[0], command)


def main() -> None:
    USER_DATA.mkdir(parents=True, exist_ok=True)
    STRATEGY_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    live_enabled = (
        os.getenv("LIVE_ENABLE", "false").strip().lower() == "true"
    )

    log(f"Version: {VERSION}")
    log(f"LIVE_ENABLE={live_enabled}")

    download_corrected_nfi()
    write_wrapper()
    write_config(live_enabled)
    static_verify(live_enabled)
    start_freqtrade()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"FATAL: {exc}")
        raise
