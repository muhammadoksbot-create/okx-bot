from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

import requests


# ============================================================
# AUTO TRADE - NFI X7 FUTURES F2 FORWARD TEST
# ============================================================

PINNED_COMMIT = "d09bafb3089e669a2d52cfa944490c3a911d2d86"

NFI_URL = (
    "https://raw.githubusercontent.com/iterativv/NostalgiaForInfinity/"
    f"{PINNED_COMMIT}/NostalgiaForInfinityX7.py"
)

EXPECTED_CORRECTED_SHA256 = (
    "8d6f1485aa4afcce82cec9b3516828a315642cca3370f41ce8512edaa7596477"
)

ROOT = Path(os.getenv("BOT_ROOT", "/freqtrade"))
USER_DATA = ROOT / "user_data"
STRATEGY_DIR = USER_DATA / "strategies"
LOG_DIR = USER_DATA / "logs"

NFI_FILE = STRATEGY_DIR / "NostalgiaForInfinityX7.py"
WRAPPER_FILE = STRATEGY_DIR / "NFIX7FuturesF2Forward.py"
CONFIG_FILE = USER_DATA / "config.json"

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
    print(f"[BOOT] {message}", flush=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get_secret(*names: str) -> str:
    for name in names:
        value = os.getenv(name, "").strip()

        if value:
            return value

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
    STRATEGY_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    if NFI_FILE.exists():
        existing_hash = sha256_bytes(
            NFI_FILE.read_bytes()
        )

        if existing_hash == EXPECTED_CORRECTED_SHA256:
            log(
                "Pinned corrected NFI source already present"
            )
            return

    last_error: Exception | None = None

    for attempt in range(1, 4):
        try:
            log(
                f"Downloading pinned NFI source: "
                f"attempt {attempt}/3"
            )

            response = requests.get(
                NFI_URL,
                timeout=45,
            )

            response.raise_for_status()

            source = response.text

            source, replacements = re.subn(
                (
                    r"startup_candle_count"
                    r"(?:\s*:\s*int)?"
                    r"\s*=\s*\d+"
                ),
                "startup_candle_count: int = 800",
                source,
                count=1,
            )

            if replacements != 1:
                raise RuntimeError(
                    "Could not lock "
                    "startup_candle_count to 800"
                )

            encoded = source.encode("utf-8")
            actual_hash = sha256_bytes(encoded)

            if actual_hash != EXPECTED_CORRECTED_SHA256:
                raise RuntimeError(
                    "Pinned NFI hash mismatch "
                    "after correction: "
                    f"{actual_hash}"
                )

            NFI_FILE.write_bytes(encoded)

            log(
                f"NFI source verified: "
                f"{actual_hash}"
            )

            return

        except Exception as exc:
            last_error = exc

            log(
                f"NFI download failed: {exc}"
            )

            if attempt < 3:
                time.sleep(3 * attempt)

    raise RuntimeError(
        f"Unable to prepare NFI source: "
        f"{last_error}"
    )


WRAPPER_SOURCE = r"""
from datetime import datetime, timedelta
from typing import Optional

from pandas import DataFrame
from freqtrade.persistence import Trade

from NostalgiaForInfinityX7 import NostalgiaForInfinityX7


class NFIX7FuturesF2Forward(
    NostalgiaForInfinityX7
):

    INTERFACE_VERSION = 3

    # Corrected warm-up used by this strategy.
    startup_candle_count = 800

    # At 5x leverage:
    # -0.50 account-risk is approximately
    # a -10% adverse price movement before fees.
    stoploss = -0.50

    trailing_stop = False
    use_custom_stoploss = False

    # Keep initial NFI signals.
    # Disable every additional entry.
    grinding_enable = True
    position_adjustment_enable = False
    max_entry_position_adjustment = 0

    # Long-only.
    can_short = False

    futures_mode_leverage = 5.0
    futures_mode_leverage_rebuy_mode = 5.0
    futures_mode_leverage_grind_mode = 5.0

    futures_max_open_trades_long = 2
    futures_max_open_trades_short = 0

    def __init__(
        self,
        config: dict,
    ) -> None:

        super().__init__(config)

        self.startup_candle_count = 800

        self.can_short = False

        self.position_adjustment_enable = False
        self.max_entry_position_adjustment = 0

        self.futures_mode_leverage = 5.0
        self.futures_mode_leverage_rebuy_mode = 5.0
        self.futures_mode_leverage_grind_mode = 5.0

        self.stoploss = -0.50
        self.trailing_stop = False

    @property
    def protections(self):

        # 5-minute timeframe:
        # 48 candles = 4 hours
        # 288 candles = 24 hours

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

    def populate_entry_trend(
        self,
        dataframe: DataFrame,
        metadata: dict,
    ) -> DataFrame:

        dataframe = super().populate_entry_trend(
            dataframe,
            metadata,
        )

        # Long-only forward test.
        dataframe.loc[:, "enter_short"] = 0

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

        # Config allocates 30% total wallet
        # across maximum two positions.
        # Approximately 15% margin per position.

        stake = min(
            float(proposed_stake),
            float(max_stake),
        )

        if min_stake is not None:
            stake = min(
                float(max_stake),
                max(
                    stake,
                    float(min_stake),
                ),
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

        return min(
            5.0,
            float(max_leverage),
        )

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
        # no DCA
        # no rebuy
        # no grinding order
        # no averaging
        # no pyramiding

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

        if (
            current_time - trade.open_date_utc
            >= timedelta(days=30)
        ):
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

        # Stop-loss, emergency exit and liquidation
        # must never be rejected by original NFI logic.

        if exit_reason in {
            "stop_loss",
            "stoploss_on_exchange",
            "trailing_stop_loss",
            "liquidation",
            "emergency_exit",
        }:

            remove_target = getattr(
                self,
                "_remove_profit_target",
                None,
            )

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
    STRATEGY_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    WRAPPER_FILE.write_text(
        WRAPPER_SOURCE,
        encoding="utf-8",
    )

    log(
        "Futures F2 wrapper written"
    )


def write_config(
    live_enabled: bool,
) -> None:

    api_key = get_secret(
        "BYBIT_API_KEY",
        "API_KEY",
    )

    api_secret = get_secret(
        "BYBIT_API_SECRET",
        "SECRET_KEY",
    )

    telegram_token = os.getenv(
        "TELEGRAM_TOKEN",
        "",
    ).strip()

    chat_id = os.getenv(
        "CHAT_ID",
        "",
    ).strip()

    if live_enabled and (
        not api_key
        or not api_secret
    ):
        raise RuntimeError(
            "LIVE_ENABLE=true but Bybit "
            "API key or secret is missing. "
            "Existing API_KEY and SECRET_KEY "
            "variables are supported."
        )

    config = {
        "$schema": (
            "https://schema.freqtrade.io/"
            "schema.json"
        ),

        "bot_name": (
            "AUTO_TRADE_NFI_X7_"
            "FUTURES_F2_FORWARD"
        ),

        "dry_run": not live_enabled,

        "dry_run_wallet": float(
            os.getenv(
                "DRY_RUN_WALLET",
                "21",
            )
        ),

        "trading_mode": "futures",
        "margin_mode": "isolated",

        "liquidation_buffer": 0.08,

        "max_open_trades": 2,

        "stake_currency": "USDT",
        "stake_amount": "unlimited",

        # 30% total wallet margin
        # across maximum two positions.
        "tradable_balance_ratio": 0.30,

        "fiat_display_currency": "USD",

        "timeframe": "5m",

        "use_exit_signal": True,
        "exit_profit_only": False,
        "ignore_roi_if_entry_signal": True,

        "force_entry_enable": False,

        "initial_state": "running",

        "cancel_open_orders_on_exit": True,

        "db_url": (
            "sqlite:////freqtrade/"
            "user_data/tradesv3.sqlite"
        ),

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
                (
                    ".*(BULL|BEAR|UP|DOWN|"
                    "3L|3S|5L|5S)/.*"
                )
            ],
        },

        "pairlists": [
            {
                "method": "StaticPairList"
            }
        ],

        # Market entry orders require
        # price_side = other.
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

        # Market exit orders also use
        # price_side = other.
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
            "enabled": bool(
                telegram_token
                and chat_id
            ),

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
        json.dumps(
            config,
            indent=2,
        ),
        encoding="utf-8",
    )

    log(
        f"Config written: "
        f"live={live_enabled}, "
        f"pairs={len(PAIRS)}"
    )


def static_verify(
    live_enabled: bool,
) -> None:

    nfi_hash = sha256_bytes(
        NFI_FILE.read_bytes()
    )

    if (
        nfi_hash
        != EXPECTED_CORRECTED_SHA256
    ):
        raise RuntimeError(
            "NFI source verification failed: "
            f"{nfi_hash}"
        )

    config = json.loads(
        CONFIG_FILE.read_text(
            encoding="utf-8"
        )
    )

    assert (
        config["trading_mode"]
        == "futures"
    )

    assert (
        config["margin_mode"]
        == "isolated"
    )

    assert (
        config["max_open_trades"]
        == 2
    )

    assert (
        config["dry_run"]
        is not live_enabled
    )

    assert (
        config["entry_pricing"]
        ["price_side"]
        == "other"
    )

    assert (
        config["exit_pricing"]
        ["price_side"]
        == "other"
    )

    assert (
        config["order_types"]
        ["stoploss_on_exchange"]
        is True
    )

    assert (
        config["stoploss_price_type"]
        == "mark"
    )

    assert (
        len(
            config["exchange"]
            ["pair_whitelist"]
        )
        == 10
    )

    wrapper = WRAPPER_FILE.read_text(
        encoding="utf-8"
    )

    required = [
        (
            "startup_candle_count "
            "= 800"
        ),

        (
            "position_adjustment_enable "
            "= False"
        ),

        (
            "max_entry_position_adjustment "
            "= 0"
        ),

        (
            'dataframe.loc[:, '
            '"enter_short"] = 0'
        ),

        (
            "return min(\n"
            "            5.0"
        ),

        "return None",
    ]

    for token in required:
        if token not in wrapper:
            raise RuntimeError(
                "Wrapper verification failed: "
                f"{token}"
            )

    log(
        "STATIC VERIFY PASS"
    )

    log(
        "5x isolated | "
        "max 2 positions | "
        "approximately 15% margin "
        "per slot | "
        "DCA disabled | "
        "market pricing fixed"
    )


def start_freqtrade() -> None:

    command = [
        "freqtrade",
        "trade",

        "--config",
        str(CONFIG_FILE),

        "--strategy",
        "NFIX7FuturesF2Forward",

        "--strategy-path",
        str(STRATEGY_DIR),

        "--logfile",
        str(
            LOG_DIR
            / "freqtrade.log"
        ),
    ]

    log(
        "Starting Freqtrade"
    )

    os.execvp(
        command[0],
        command,
    )


def main() -> None:

    USER_DATA.mkdir(
        parents=True,
        exist_ok=True,
    )

    STRATEGY_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    LOG_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    # Safe default:
    # false means no real orders.

    live_enabled = (
        os.getenv(
            "LIVE_ENABLE",
            "false",
        )
        .strip()
        .lower()
        == "true"
    )

    download_corrected_nfi()

    write_wrapper()

    write_config(
        live_enabled
    )

    static_verify(
        live_enabled
    )

    start_freqtrade()


if __name__ == "__main__":

    try:
        main()

    except Exception as exc:

        log(
            f"FATAL: {exc}"
        )

        raise
