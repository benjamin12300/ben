"""Donchian breakout strategy: pure functions shared by the live bot and the backtest.

Rules (evaluated on CLOSED candles only):
  * Channel = highest high / lowest low of the previous `lookback` bars (signal bar excluded).
  * LONG  when the signal bar CLOSES above the channel high.
  * SHORT when the signal bar CLOSES below the channel low.
  * Stop-loss: atr mode  -> entry -/+ atr_multiple * ATR(atr_period)
               channel   -> the opposite side of the channel (skipped if too tight/wide in ATRs)
  * Take-profit: entry +/- r_multiple * stop distance.
  * One position at a time; optional UTC session filter on entries.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from .config import StrategyCfg


@dataclass(frozen=True)
class Signal:
    side: str            # "buy" | "sell"
    bar_time: pd.Timestamp
    close: float
    channel_high: float
    channel_low: float
    atr: float


@dataclass(frozen=True)
class TradePlan:
    side: str
    entry: float
    stop: float
    take_profit: float
    stop_distance: float


def add_indicators(df: pd.DataFrame, cfg: StrategyCfg) -> pd.DataFrame:
    """df needs columns open/high/low/close with a (UTC) DatetimeIndex. Returns a copy with
    atr, chan_high, chan_low columns. chan_* exclude the current bar (no look-ahead)."""
    out = df.copy()
    prev_close = out["close"].shift(1)
    tr = pd.concat(
        [out["high"] - out["low"], (out["high"] - prev_close).abs(), (out["low"] - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    # Wilder's smoothing
    out["atr"] = tr.ewm(alpha=1.0 / cfg.atr_period, adjust=False, min_periods=cfg.atr_period).mean()
    out["chan_high"] = out["high"].rolling(cfg.lookback).max().shift(1)
    out["chan_low"] = out["low"].rolling(cfg.lookback).min().shift(1)
    return out


def in_session(ts: pd.Timestamp, cfg: StrategyCfg) -> bool:
    sf = cfg.session_filter
    if not sf.enabled:
        return True
    h = ts.hour
    if sf.start_hour_utc <= sf.end_hour_utc:
        return sf.start_hour_utc <= h < sf.end_hour_utc
    return h >= sf.start_hour_utc or h < sf.end_hour_utc  # window wraps midnight


def signal_from_row(ts: pd.Timestamp, row: pd.Series, cfg: StrategyCfg) -> Optional[Signal]:
    if any(pd.isna(row[k]) for k in ("atr", "chan_high", "chan_low", "close")) or row["atr"] <= 0:
        return None
    if not in_session(ts, cfg):
        return None
    if row["close"] > row["chan_high"]:
        side = "buy"
    elif row["close"] < row["chan_low"]:
        side = "sell"
    else:
        return None
    return Signal(side, ts, float(row["close"]), float(row["chan_high"]), float(row["chan_low"]), float(row["atr"]))


def latest_signal(df_closed: pd.DataFrame, cfg: StrategyCfg) -> Optional[Signal]:
    """Signal on the last row of a frame that contains only closed candles."""
    ind = add_indicators(df_closed, cfg)
    return signal_from_row(ind.index[-1], ind.iloc[-1], cfg)


def build_plan(sig: Signal, entry: float, cfg: StrategyCfg) -> Optional[TradePlan]:
    """Turn a signal + actual/expected entry price into SL/TP. None => skip the trade."""
    if cfg.stop_mode == "atr":
        dist = cfg.atr_multiple * sig.atr
    else:
        dist = entry - sig.channel_low if sig.side == "buy" else sig.channel_high - entry
        if not (cfg.min_stop_atr * sig.atr <= dist <= cfg.max_stop_atr * sig.atr):
            return None
    if not np.isfinite(dist) or dist <= 0:
        return None
    if sig.side == "buy":
        stop, tp = entry - dist, entry + cfg.r_multiple * dist
    else:
        stop, tp = entry + dist, entry - cfg.r_multiple * dist
    return TradePlan(sig.side, entry, stop, tp, dist)
