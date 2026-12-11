"""Config loading + validation. Credentials are env-only (see tl_client.Credentials)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

TIMEFRAME_SECONDS = {
    "1m": 60, "5m": 300, "15m": 900, "30m": 1800,
    "1H": 3600, "4H": 14400, "1D": 86400,
}
MAX_OPEN_POSITIONS_HARD_CAP = 1


class ConfigError(ValueError):
    pass


@dataclass
class SessionFilter:
    enabled: bool = False
    start_hour_utc: int = 7
    end_hour_utc: int = 20


@dataclass
class StrategyCfg:
    lookback: int = 20
    atr_period: int = 14
    stop_mode: str = "atr"
    atr_multiple: float = 1.5
    r_multiple: float = 2.0
    min_stop_atr: float = 0.5
    max_stop_atr: float = 3.0
    session_filter: SessionFilter = field(default_factory=SessionFilter)


@dataclass
class RiskCfg:
    risk_pct: float = 1.0
    max_daily_loss_pct: float = 3.0
    max_open_positions: int = 1
    max_lots: float = 1.0
    contract_size_override: Optional[float] = None
    lot_step_override: Optional[float] = None
    min_lot_override: Optional[float] = None


@dataclass
class BotCfg:
    dry_run: bool = True
    poll_seconds: int = 30
    max_spread: float = 1.0
    max_chase_atr: float = 0.5
    wake_jump_seconds: int = 60
    strategy_id: str = "dc-breakout"
    log_file: str = "logs/bot.log"
    state_file: str = "state/state.json"


@dataclass
class BacktestCfg:
    source: str = "yfinance"
    yf_ticker: str = "GC=F"
    yf_period: str = "730d"
    initial_balance: float = 10000.0
    spread: float = 0.30
    contract_size: float = 100.0
    lot_step: float = 0.01
    min_lot: float = 0.01


@dataclass
class Config:
    symbol: str = "XAUUSD"
    timeframe: str = "1H"
    strategy: StrategyCfg = field(default_factory=StrategyCfg)
    risk: RiskCfg = field(default_factory=RiskCfg)
    bot: BotCfg = field(default_factory=BotCfg)
    backtest: BacktestCfg = field(default_factory=BacktestCfg)

    @property
    def timeframe_seconds(self) -> int:
        return TIMEFRAME_SECONDS[self.timeframe]

    @property
    def effective_max_positions(self) -> int:
        return max(0, min(self.risk.max_open_positions, MAX_OPEN_POSITIONS_HARD_CAP))


def _build(cls, data: Optional[dict[str, Any]], name: str):
    data = data or {}
    valid = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
    unknown = set(data) - valid
    if unknown:
        raise ConfigError(f"Unknown key(s) in '{name}': {sorted(unknown)}")
    return cls(**data)


def validate(cfg: Config) -> Config:
    s, r = cfg.strategy, cfg.risk
    if cfg.timeframe not in TIMEFRAME_SECONDS:
        raise ConfigError(f"timeframe must be one of {list(TIMEFRAME_SECONDS)}")
    if s.lookback < 2 or s.atr_period < 2:
        raise ConfigError("lookback and atr_period must be >= 2")
    if s.stop_mode not in ("atr", "channel"):
        raise ConfigError("strategy.stop_mode must be 'atr' or 'channel'")
    if s.atr_multiple <= 0 or s.r_multiple <= 0:
        raise ConfigError("atr_multiple and r_multiple must be > 0")
    if not (0 < r.risk_pct <= 5):
        raise ConfigError("risk.risk_pct must be in (0, 5]")
    if not (0 < r.max_daily_loss_pct <= 20):
        raise ConfigError("risk.max_daily_loss_pct must be in (0, 20]")
    if r.max_lots <= 0:
        raise ConfigError("risk.max_lots must be > 0")
    sf = s.session_filter
    if not (0 <= sf.start_hour_utc <= 23 and 1 <= sf.end_hour_utc <= 24):
        raise ConfigError("session_filter hours out of range")
    if len(cfg.bot.strategy_id) > 31:
        raise ConfigError("bot.strategy_id must be <= 31 chars (TradeLocker limit)")
    if cfg.bot.max_chase_atr <= 0:
        raise ConfigError("bot.max_chase_atr must be > 0")
    if cfg.bot.wake_jump_seconds < 1:
        raise ConfigError("bot.wake_jump_seconds must be >= 1")
    if cfg.bot.poll_seconds < 1:
        raise ConfigError("bot.poll_seconds must be >= 1")
    return cfg


def load_config(path: str | Path = "config.yaml") -> Config:
    raw = yaml.safe_load(Path(path).read_text()) or {}
    allowed = {"symbol", "timeframe", "strategy", "risk", "bot", "backtest"}
    unknown = set(raw) - allowed
    if unknown:
        raise ConfigError(f"Unknown top-level key(s): {sorted(unknown)}")
    strat_raw = dict(raw.get("strategy") or {})
    sf = _build(SessionFilter, strat_raw.pop("session_filter", None), "strategy.session_filter")
    strategy = _build(StrategyCfg, strat_raw, "strategy")
    strategy.session_filter = sf
    bot_raw = dict(raw.get("bot") or {})
    bot_raw.pop("max_signal_age_seconds", None)  # replaced by max_chase_atr
    cfg = Config(
        symbol=raw.get("symbol", "XAUUSD"),
        timeframe=raw.get("timeframe", "1H"),
        strategy=strategy,
        risk=_build(RiskCfg, raw.get("risk"), "risk"),
        bot=_build(BotCfg, bot_raw, "bot"),
        backtest=_build(BacktestCfg, raw.get("backtest"), "backtest"),
    )
    return validate(cfg)
