"""Config loading + validation. Credentials are env-only (see kalshi_client.Credentials)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml


class ConfigError(ValueError):
    pass


@dataclass
class StrategyCfg:
    min_price: float = 0.90
    max_price: float = 0.97
    max_minutes_to_close: float = 60
    min_minutes_to_close: float = 2
    min_volume: float = 100
    min_volume_24h: float = 0
    min_open_interest: float = 0
    max_spread: float = 0.03
    min_ask_depth: float = 25
    min_edge_after_fees: float = 0.0
    category_allow: list = field(default_factory=list)
    category_deny: list = field(default_factory=list)
    series_deny: list = field(default_factory=list)
    exclude_multivariate: bool = True


@dataclass
class RiskCfg:
    per_trade_pct: float = 2.0
    max_total_exposure_pct: float = 20.0
    max_positions: int = 5
    max_daily_loss_pct: float = 5.0
    max_contracts_per_trade: int = 500
    one_position_per_event: bool = True


@dataclass
class BotCfg:
    dry_run: bool = True
    paper_balance: float = 1000.0
    poll_seconds: int = 60
    time_in_force: str = "immediate_or_cancel"
    max_orders_per_scan: int = 3
    fee_rate: float = 0.07
    log_file: str = "logs/bot.log"
    state_file: str = "state/state.json"
    decisions_file: str = "logs/decisions.jsonl"


@dataclass
class Config:
    strategy: StrategyCfg = field(default_factory=StrategyCfg)
    risk: RiskCfg = field(default_factory=RiskCfg)
    bot: BotCfg = field(default_factory=BotCfg)


def _build(cls, data: Optional[dict[str, Any]], name: str):
    data = data or {}
    unknown = set(data) - set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
    if unknown:
        raise ConfigError(f"Unknown key(s) in '{name}': {sorted(unknown)}")
    return cls(**data)


def validate(cfg: Config) -> Config:
    s, r, b = cfg.strategy, cfg.risk, cfg.bot
    if not (0.5 < s.min_price <= s.max_price < 1.0):
        raise ConfigError("need 0.5 < strategy.min_price <= strategy.max_price < 1.0")
    if s.max_minutes_to_close <= 0 or s.min_minutes_to_close < 0 or s.min_minutes_to_close >= s.max_minutes_to_close:
        raise ConfigError("need 0 <= min_minutes_to_close < max_minutes_to_close")
    if s.max_spread <= 0:
        raise ConfigError("strategy.max_spread must be > 0")
    if not (0 < r.per_trade_pct <= 10):
        raise ConfigError("risk.per_trade_pct must be in (0, 10]")
    if not (0 < r.max_total_exposure_pct <= 100):
        raise ConfigError("risk.max_total_exposure_pct must be in (0, 100]")
    if r.per_trade_pct > r.max_total_exposure_pct:
        raise ConfigError("risk.per_trade_pct cannot exceed max_total_exposure_pct")
    if r.max_positions < 0 or r.max_contracts_per_trade < 1:
        raise ConfigError("risk.max_positions must be >= 0 and max_contracts_per_trade >= 1")
    if not (0 < r.max_daily_loss_pct <= 50):
        raise ConfigError("risk.max_daily_loss_pct must be in (0, 50]")
    if b.time_in_force not in ("immediate_or_cancel", "fill_or_kill", "good_till_canceled"):
        raise ConfigError("bot.time_in_force must be immediate_or_cancel | fill_or_kill | good_till_canceled")
    if b.poll_seconds < 10:
        raise ConfigError("bot.poll_seconds must be >= 10 (rate limits)")
    if b.paper_balance <= 0 or b.fee_rate < 0:
        raise ConfigError("bot.paper_balance must be > 0 and fee_rate >= 0")
    return cfg


def load_config(path: str | Path = "config.yaml") -> Config:
    raw = yaml.safe_load(Path(path).read_text()) or {}
    unknown = set(raw) - {"strategy", "risk", "bot"}
    if unknown:
        raise ConfigError(f"Unknown top-level key(s): {sorted(unknown)}")
    return validate(Config(
        strategy=_build(StrategyCfg, raw.get("strategy"), "strategy"),
        risk=_build(RiskCfg, raw.get("risk"), "risk"),
        bot=_build(BotCfg, raw.get("bot"), "bot"),
    ))
