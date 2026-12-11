"""The bot loop. Broker access goes through a small interface so the same logic runs against
TradeLocker (LiveBroker) or an in-memory fake (tests / replay dry-run, no credentials needed)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional, Protocol

import pandas as pd

from .config import Config
from .risk import DailyLossGuard
from .sizing import InstrumentSpec, compute_lots
from .strategy import Signal, TradePlan, build_plan, latest_signal

log = logging.getLogger("tlbot")

# How often the poll-sleep checks the wall clock for a pause/wake jump.
_WAKE_CHECK_SECONDS = 5.0


class Broker(Protocol):
    def account(self) -> tuple[float, float]: ...                  # (balance, equity)
    def open_position_count(self) -> int: ...
    def bars(self, n: int, now: datetime) -> pd.DataFrame: ...     # recent bars, UTC index = bar OPEN time
    def quote(self) -> tuple[float, float]: ...                    # (bid, ask)
    def spec(self) -> InstrumentSpec: ...
    def place_market(self, side: str, lots: float, sl: float, tp: float) -> str: ...


class LiveBroker:
    """Adapter over TradeLockerClient for one instrument."""

    def __init__(self, client, cfg: Config):
        self.client, self.cfg = client, cfg
        self.instrument = client.find_instrument(cfg.symbol)
        self.instrument_id = int(self.instrument["tradableInstrumentId"])
        details = client.instrument_details(self.instrument)
        self._details = details
        spec = client.spec_from_details(details)
        r = cfg.risk
        self._spec = InstrumentSpec(
            contract_size=r.contract_size_override or spec.contract_size,
            lot_step=r.lot_step_override or spec.lot_step,
            min_lot=r.min_lot_override or spec.min_lot,
            max_lot=spec.max_lot,
        )
        log.info("Instrument %s id=%s | lotSize=%s lotStep=%s minLot=%s maxLot=%s tickSize=%s quoteCcy=%s status=%s",
                 cfg.symbol, self.instrument_id, spec.contract_size, spec.lot_step, spec.min_lot, spec.max_lot,
                 details.get("tickSize"), details.get("quotingCurrency"), details.get("symbolStatus"))
        qc, ac = details.get("quotingCurrency"), client.account_currency
        if qc and ac and qc != ac:
            raise RuntimeError(
                f"Quote currency {qc} != account currency {ac}: sizing assumes they match. Refusing to run.")

    def account(self):
        st = self.client.account_state()
        bal = float(st["balance"])
        return bal, bal + float(st.get("openNetPnL", 0.0) or 0.0)

    def open_position_count(self):
        return len(self.client.positions(self.instrument_id))

    def bars(self, n, now):
        tf = self.cfg.timeframe_seconds
        end = int(now.timestamp() * 1000)
        start = end - int(n * tf * 2.0 * 1000)  # x2 headroom for weekends/holidays
        return self.client.history(self.instrument, self.cfg.timeframe, start, end)

    def quote(self):
        q = self.client.quote(self.instrument)
        return q["bid"], q["ask"]

    def spec(self):
        return self._spec

    def place_market(self, side, lots, sl, tp):
        return self.client.place_market_order(self.instrument, side, lots, sl, tp, self.cfg.bot.strategy_id)


@dataclass
class VirtualPosition:
    side: str
    entry: float
    stop: float
    tp: float
    opened_after: pd.Timestamp


def entry_still_valid(
    sig: Signal,
    entry: float,
    now: datetime,
    timeframe_seconds: int,
    max_chase_atr: float,
) -> tuple[bool, str]:
    """Whether a late (or just-closed) breakout may still be taken at `entry`.

    Allowed only if all of:
      * the signal bar is still the most recent *closed* bar (no newer bar has closed)
      * current price is still beyond the breakout level
      * current price is within `max_chase_atr` × ATR of the signal close
    Returns (ok, reason). reason is 'ok' or a skip explanation.
    """
    now_ts = pd.Timestamp(now)
    if now_ts.tzinfo is None:
        now_ts = now_ts.tz_localize("UTC")
    bar_time = sig.bar_time
    if getattr(bar_time, "tzinfo", None) is None:
        bar_time = bar_time.tz_localize("UTC")
    elif now_ts.tzinfo is not None:
        now_ts = now_ts.tz_convert(bar_time.tz)
    bar_close = bar_time + pd.Timedelta(seconds=timeframe_seconds)
    next_close = bar_close + pd.Timedelta(seconds=timeframe_seconds)
    if now_ts >= next_close:
        return False, (
            f"newer bar has closed (signal bar ended {bar_close}; next bar would have ended {next_close})"
        )
    if sig.side == "buy":
        if entry <= sig.channel_high:
            return False, (
                f"price {entry:.2f} is no longer above breakout {sig.channel_high:.2f}"
            )
    else:
        if entry >= sig.channel_low:
            return False, (
                f"price {entry:.2f} is no longer below breakout {sig.channel_low:.2f}"
            )
    drift = abs(entry - sig.close)
    limit = max_chase_atr * sig.atr
    if drift > limit:
        return False, (
            f"price {entry:.2f} is {drift:.2f} from signal close {sig.close:.2f} "
            f"(> {max_chase_atr}×ATR={limit:.2f})"
        )
    return True, "ok"


class Bot:
    def __init__(
        self,
        cfg: Config,
        broker: Broker,
        dry_run: bool = True,
        guard: Optional[DailyLossGuard] = None,
        time_fn: Callable[[], float] = time.time,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        self.cfg, self.broker, self.dry_run = cfg, broker, dry_run
        self.guard = guard or DailyLossGuard(cfg.risk.max_daily_loss_pct, cfg.bot.state_file)
        self.last_bar: Optional[pd.Timestamp] = None
        self.virtual: Optional[VirtualPosition] = None  # dry-run bookkeeping so signals respect "1 position at a time"
        self._time = time_fn
        self._sleep = sleeper

    # --------------------------------------------------------------- helpers
    def _closed_bars(self, now: datetime) -> pd.DataFrame:
        s = self.cfg.strategy
        need = max(s.lookback, s.atr_period * 4) + 10
        df = self.broker.bars(need, now)
        if df.empty:
            return df
        tf = pd.Timedelta(seconds=self.cfg.timeframe_seconds)
        return df[df.index + tf <= pd.Timestamp(now)]  # drop the still-forming candle

    def _check_virtual(self, bars: pd.DataFrame) -> None:
        v = self.virtual
        if v is None:
            return
        for ts, b in bars[bars.index > v.opened_after].iterrows():
            hit_sl = b.low <= v.stop if v.side == "buy" else b.high >= v.stop
            hit_tp = b.high >= v.tp if v.side == "buy" else b.low <= v.tp
            if hit_sl or hit_tp:  # same-bar ambiguity -> assume stop first (conservative)
                log.info("[DRY-RUN] virtual %s closed at bar %s: %s", v.side, ts, "STOP" if hit_sl else "TARGET")
                self.virtual = None
                return

    def _wait_for_next_poll(self, seconds: float) -> bool:
        """Sleep up to `seconds`. Return True if a wall-clock jump (pause/wake) was detected,
        in which case the sleep is cut short so the next check runs immediately."""
        if seconds <= 0:
            return False
        threshold = float(self.cfg.bot.wake_jump_seconds)
        start = self._time()
        while True:
            now = self._time()
            elapsed = now - start
            if elapsed >= seconds:
                if elapsed > seconds + threshold:
                    log.info(
                        "Detected wall-clock jump of %.0fs after pause (expected ~%.0fs sleep); re-checking immediately",
                        elapsed, seconds,
                    )
                    return True
                return False
            remaining = seconds - elapsed
            slice_len = min(_WAKE_CHECK_SECONDS, remaining)
            before = self._time()
            self._sleep(slice_len)
            after = self._time()
            slept = after - before
            if slept > slice_len + threshold:
                log.info(
                    "Detected wall-clock jump of %.0fs (pause/wake, expected ~%.0fs slice); re-checking immediately",
                    slept, slice_len,
                )
                return True

    # --------------------------------------------------------------- one iteration
    def step(self, now: Optional[datetime] = None) -> str:
        now = now or datetime.now(timezone.utc)
        if self.cfg.effective_max_positions < 1:
            return "disabled (max_open_positions=0)"

        balance, equity = self.broker.account()
        allowed = self.guard.update(balance, equity, now)

        bars = self._closed_bars(now)
        if len(bars) < 2:
            return "no data"
        last_ts = bars.index[-1]
        if self.last_bar is not None and last_ts <= self.last_bar:
            return "waiting for next bar"
        self.last_bar = last_ts
        log.info("New closed bar %s close=%.2f | balance=%.2f equity=%.2f", last_ts, bars.iloc[-1].close, balance, equity)

        self._check_virtual(bars)
        if self.virtual is not None:
            return "virtual position open"

        open_n = self.broker.open_position_count()
        if open_n >= self.cfg.effective_max_positions:
            return f"position already open ({open_n})"

        sig = latest_signal(bars, self.cfg.strategy)
        if sig is None:
            return "no signal"

        if not allowed:
            log.warning("Signal %s ignored: DAILY LOSS LIMIT reached (equity %.2f <= limit %.2f). No new trades today.",
                        sig.side, equity, self.guard.limit_equity or 0)
            return "halted: daily loss"

        bid, ask = self.broker.quote()
        spread = ask - bid
        if spread > self.cfg.bot.max_spread:
            log.warning("Signal %s skipped: spread %.2f > max_spread %.2f", sig.side, spread, self.cfg.bot.max_spread)
            return "spread too wide"

        entry = ask if sig.side == "buy" else bid
        ok, why = entry_still_valid(
            sig, entry, now, self.cfg.timeframe_seconds, self.cfg.bot.max_chase_atr,
        )
        if not ok:
            log.info("Signal %s on %s ignored: %s", sig.side, sig.bar_time, why)
            if why.startswith("newer bar has closed"):
                return "newer bar closed"
            if "no longer" in why:
                return "price left breakout"
            return "price ran away"

        # SL / TP / size are always computed from the current quote so risk stays risk_pct.
        plan = build_plan(sig, entry, self.cfg.strategy)
        if plan is None:
            log.info("Signal %s skipped: stop distance outside allowed ATR range", sig.side)
            return "plan rejected"

        size = compute_lots(balance, self.cfg.risk.risk_pct, plan.stop_distance, self.broker.spec(),
                            self.cfg.risk.max_lots)
        if size.lots <= 0:
            log.warning("Signal %s skipped: sizing gave 0 lots (%s)", sig.side, size.reason)
            return "size zero"

        bar_close = sig.bar_time + pd.Timedelta(seconds=self.cfg.timeframe_seconds)
        age = (pd.Timestamp(now) - bar_close).total_seconds()
        desc = (f"{sig.side.upper()} {size.lots} lots @~{plan.entry:.2f} SL {plan.stop:.2f} TP {plan.take_profit:.2f} "
                f"(stop dist {plan.stop_distance:.2f}, risk ~{size.actual_risk:.2f} of {size.risk_amount:.2f} target, "
                f"ATR {sig.atr:.2f}, channel {sig.channel_low:.2f}-{sig.channel_high:.2f})")
        if age > 60:
            log.info(
                "Late entry on latest closed bar (closed %.0fs ago): price %.2f still beyond breakout and "
                "within %.2f of signal close %.2f (max chase %.2f×ATR=%.2f); SL/TP/size recalculated from current price",
                age, entry, abs(entry - sig.close), sig.close, self.cfg.bot.max_chase_atr,
                self.cfg.bot.max_chase_atr * sig.atr,
            )
        if self.dry_run:
            log.info("[DRY-RUN] SIGNAL -> would place %s", desc)
            self.virtual = VirtualPosition(plan.side, plan.entry, plan.stop, plan.take_profit, last_ts)
            return "dry-run signal"

        # Re-check right before sending (max 1 open position)
        if self.broker.open_position_count() >= self.cfg.effective_max_positions:
            return "position already open"
        order_id = self.broker.place_market(plan.side, size.lots, plan.stop, plan.take_profit)
        log.info("ORDER PLACED id=%s: %s", order_id, desc)
        return "order placed"

    def run_forever(self) -> None:
        log.info("Bot started: %s %s | dry_run=%s | risk %.2f%% | max daily loss %.2f%%", self.cfg.symbol,
                 self.cfg.timeframe, self.dry_run, self.cfg.risk.risk_pct, self.cfg.risk.max_daily_loss_pct)
        errors = 0
        while True:
            try:
                res = self.step()
                log.debug("step: %s", res)
                errors = 0
            except KeyboardInterrupt:
                log.info("Stopped by user")
                return
            except Exception as e:  # keep running through transient API problems; bail on persistent ones
                errors += 1
                log.error("step failed (%d in a row): %s", errors, e)
                if errors >= 10:
                    log.critical("Too many consecutive errors; exiting")
                    raise
            sleep_for = self.cfg.bot.poll_seconds * (1 if errors == 0 else min(errors, 6))
            self._wait_for_next_poll(sleep_for)
