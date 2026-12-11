import json
import os
from pathlib import Path
from datetime import datetime, timezone

import pandas as pd
import pytest

from bot.config import ConfigError, load_config, validate, Config
from bot.risk import DailyLossGuard
from bot.runner import Bot, entry_still_valid
from bot.sizing import InstrumentSpec, compute_lots
from bot.strategy import add_indicators, build_plan, in_session, latest_signal
from tests.helpers import FakeBroker, SPEC, make_bars, now_after

ROOT = os.path.dirname(os.path.dirname(__file__))


@pytest.fixture
def cfg(tmp_path):
    c = load_config(os.path.join(ROOT, "config.yaml"))
    c.bot.state_file = str(tmp_path / "state.json")
    return c


# ---------------------------------------------------------------- sizing
def test_sizing_one_percent():
    # 10k balance, 1% = $100 risk; stop 10 USD * 100 oz = $1000 per lot -> 0.10 lots
    r = compute_lots(10_000, 1.0, 10.0, SPEC)
    assert r.lots == 0.10 and r.actual_risk == pytest.approx(100.0)


def test_sizing_rounds_down_to_lot_step():
    r = compute_lots(10_000, 1.0, 15.0, SPEC)  # raw 0.0667 -> 0.06
    assert r.lots == 0.06 and r.actual_risk <= r.risk_amount


def test_sizing_respects_lot_step_025():
    spec = InstrumentSpec(100, 0.25, 0.25, 10)
    assert compute_lots(100_000, 1.0, 10.0, spec).lots == 1.0
    assert compute_lots(100_000, 1.0, 11.0, spec).lots == 0.75


def test_sizing_below_min_lot_is_skipped():
    r = compute_lots(500, 1.0, 20.0, SPEC)  # $5 risk vs $2000/lot
    assert r.lots == 0.0 and "min lot" in r.reason


def test_sizing_caps():
    assert compute_lots(1_000_000, 1.0, 1.0, SPEC, max_lots_cap=2.0).lots == 2.0
    assert compute_lots(1_000_000, 1.0, 1.0, InstrumentSpec(100, 0.01, 0.01, 5)).lots == 5.0


# ---------------------------------------------------------------- strategy
def test_no_signal_in_range(cfg):
    assert latest_signal(make_bars(), cfg.strategy) is None


def test_long_and_short_breakout(cfg):
    up = latest_signal(make_bars(last_breakout="up"), cfg.strategy)
    dn = latest_signal(make_bars(last_breakout="down"), cfg.strategy)
    assert up.side == "buy" and dn.side == "sell"


def test_channel_excludes_current_bar(cfg):
    df = add_indicators(make_bars(last_breakout="up"), cfg.strategy)
    last = df.iloc[-1]
    assert last.chan_high < last.high  # breakout bar's own high is not part of its channel


def test_plan_atr_mode_rr(cfg):
    sig = latest_signal(make_bars(last_breakout="up"), cfg.strategy)
    p = build_plan(sig, 3010.0, cfg.strategy)
    assert p.stop_distance == pytest.approx(1.5 * sig.atr)
    assert p.stop == pytest.approx(3010 - p.stop_distance)
    assert p.take_profit == pytest.approx(3010 + 2 * p.stop_distance)
    s = latest_signal(make_bars(last_breakout="down"), cfg.strategy)
    q = build_plan(s, 3000.0, cfg.strategy)
    assert q.stop > 3000 > q.take_profit


def test_session_filter(cfg):
    cfg.strategy.session_filter.enabled = True
    assert in_session(pd.Timestamp("2026-01-05 10:00", tz="UTC"), cfg.strategy)
    assert not in_session(pd.Timestamp("2026-01-05 03:00", tz="UTC"), cfg.strategy)
    assert not in_session(pd.Timestamp("2026-01-05 20:00", tz="UTC"), cfg.strategy)  # end exclusive


# ---------------------------------------------------------------- risk guard
def test_daily_loss_guard_halts_and_persists(tmp_path):
    f = tmp_path / "s.json"
    t = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)
    g = DailyLossGuard(3.0, str(f))
    assert g.update(10_000, 10_000, t)
    assert g.update(10_000, 9_800, t)          # -2%
    assert not g.update(10_000, 9_690, t)      # -3.1%
    g2 = DailyLossGuard(3.0, str(f))           # restart: still halted, same day-start
    assert not g2.update(9_690, 9_690, t)
    assert g2.day_start_balance == 10_000
    assert g2.update(9_690, 9_690, datetime(2026, 1, 6, 0, 1, tzinfo=timezone.utc))  # new UTC day resets


# ---------------------------------------------------------------- config
def test_config_rejects_bad_values(cfg):
    cfg.risk.risk_pct = 50
    with pytest.raises(ConfigError):
        validate(cfg)


def test_max_positions_hard_cap(cfg):
    cfg.risk.max_open_positions = 5
    assert cfg.effective_max_positions == 1
    cfg.risk.max_open_positions = 0
    assert cfg.effective_max_positions == 0


# ---------------------------------------------------------------- bot logic
def test_dry_run_logs_signal_places_no_order(cfg, caplog):
    df = make_bars(last_breakout="up")
    b = FakeBroker(df)
    bot = Bot(cfg, b, dry_run=True)
    with caplog.at_level("INFO", logger="tlbot"):
        assert bot.step(now_after(df)) == "dry-run signal"
    assert b.orders == []
    assert "[DRY-RUN] SIGNAL" in caplog.text


def test_live_mode_places_one_order_with_1pct_risk(cfg):
    df = make_bars(last_breakout="up")
    b = FakeBroker(df)
    bot = Bot(cfg, b, dry_run=False)
    assert bot.step(now_after(df)) == "order placed"
    side, lots, sl, tp = b.orders[0]
    assert side == "buy" and 0 < lots <= cfg.risk.max_lots and sl < b.ask_ < tp
    risk = (b.ask_ - sl) * 100 * lots
    assert risk <= 100.0 + 1e-6 and risk > 100.0 * 0.8   # <= 1% of 10k, rounded down to lot step
    # next bar: position is open -> no second order
    df2 = pd.concat([df, df.iloc[[-1]].set_axis([df.index[-1] + pd.Timedelta(hours=1)])])
    b._bars = df2
    assert "position already open" in bot.step(now_after(df2))
    assert len(b.orders) == 1


def test_forming_bar_is_ignored(cfg):
    df = make_bars(last_breakout="up")
    bot = Bot(cfg, FakeBroker(df), dry_run=True)
    mid_bar = (df.index[-1] + pd.Timedelta(minutes=30)).to_pydatetime()  # last bar still forming
    assert bot.step(mid_bar) == "no signal"


def test_daily_loss_blocks_entry(cfg):
    df = make_bars(last_breakout="up")
    b = FakeBroker(df, balance=10_000, equity=9_600)  # -4% intraday
    bot = Bot(cfg, b, dry_run=False)
    assert bot.step(now_after(df)) == "halted: daily loss"
    assert b.orders == []


def test_late_entry_allowed_while_latest_bar_and_price_holds(cfg, caplog):
    """Bar closed well over the old 300s cutoff, but it is still the latest closed bar
    and price is still beyond the breakout and near the signal close -> enter.
    Stop/TP/size are taken from the current quote, not the signal close."""
    df = make_bars(last_breakout="up")
    sig = latest_signal(df, cfg.strategy)
    # modest drift still inside 0.5 ATR
    ask = sig.close + 0.20
    bid = ask - 0.30
    b = FakeBroker(df, bid=bid, ask=ask)
    late = (df.index[-1] + pd.Timedelta(hours=1, minutes=20)).to_pydatetime()
    with caplog.at_level("INFO", logger="tlbot"):
        assert Bot(cfg, b, dry_run=False).step(late) == "order placed"
    side, lots, sl, tp = b.orders[0]
    assert side == "buy"
    dist = cfg.strategy.atr_multiple * sig.atr
    assert sl == pytest.approx(ask - dist)
    assert tp == pytest.approx(ask + cfg.strategy.r_multiple * dist)
    risk = (ask - sl) * 100 * lots
    assert risk <= 100.0 + 1e-6 and risk > 100.0 * 0.8
    assert "Late entry" in caplog.text


def test_late_short_entry_allowed_while_price_holds(cfg):
    df = make_bars(last_breakout="down")
    sig = latest_signal(df, cfg.strategy)
    bid = sig.close - 0.20
    ask = bid + 0.30
    b = FakeBroker(df, bid=bid, ask=ask)
    late = (df.index[-1] + pd.Timedelta(hours=1, minutes=20)).to_pydatetime()
    assert Bot(cfg, b, dry_run=False).step(late) == "order placed"
    side, lots, sl, tp = b.orders[0]
    assert side == "sell"
    dist = cfg.strategy.atr_multiple * sig.atr
    assert sl == pytest.approx(bid + dist)
    assert tp == pytest.approx(bid - cfg.strategy.r_multiple * dist)
    risk = (sl - bid) * 100 * lots
    assert risk <= 100.0 + 1e-6 and risk > 100.0 * 0.8


def test_late_entry_skipped_if_price_left_breakout(cfg, caplog):
    df = make_bars(last_breakout="up")
    sig = latest_signal(df, cfg.strategy)
    mid = (sig.channel_high + sig.channel_low) / 2
    b = FakeBroker(df, bid=mid - 0.1, ask=mid + 0.1)
    late = (df.index[-1] + pd.Timedelta(hours=1, minutes=20)).to_pydatetime()
    with caplog.at_level("INFO", logger="tlbot"):
        assert Bot(cfg, b, dry_run=False).step(late) == "price left breakout"
    assert b.orders == []
    assert "no longer above breakout" in caplog.text


def test_late_entry_skipped_if_price_ran_away(cfg, caplog):
    df = make_bars(last_breakout="up")
    sig = latest_signal(df, cfg.strategy)
    ask = sig.close + sig.atr * 0.8  # beyond default 0.5×ATR chase
    b = FakeBroker(df, bid=ask - 0.2, ask=ask)
    late = (df.index[-1] + pd.Timedelta(hours=1, minutes=20)).to_pydatetime()
    with caplog.at_level("INFO", logger="tlbot"):
        assert Bot(cfg, b, dry_run=False).step(late) == "price ran away"
    assert b.orders == []
    assert "from signal close" in caplog.text and "ATR" in caplog.text


def test_missed_signal_not_taken_after_newer_bar_closes(cfg, caplog):
    """Like the missed 05:00 UTC bar: enough time has passed that a newer bar has
    closed, so the old breakout must not be taken even if the dataframe has no
    newer candle and price still looks good."""
    df = make_bars(last_breakout="up")
    b = FakeBroker(df)
    # signal bar open + 2h + 10s = next bar has closed
    late = (df.index[-1] + pd.Timedelta(hours=2, seconds=10)).to_pydatetime()
    with caplog.at_level("INFO", logger="tlbot"):
        assert Bot(cfg, b, dry_run=False).step(late) == "newer bar closed"
    assert b.orders == []
    assert "newer bar has closed" in caplog.text


def test_missed_signal_not_taken_when_next_bar_is_in_data(cfg):
    """After a pause, history includes the next (quiet) bar: evaluate that bar, not the old breakout."""
    df = make_bars(last_breakout="up")
    nxt = df.iloc[[-1]].copy()
    nxt.index = [df.index[-1] + pd.Timedelta(hours=1)]
    c = float(df.iloc[-1].close)
    nxt[["open", "high", "low", "close"]] = [c, c + 0.2, c - 0.2, c]
    df2 = pd.concat([df, nxt])
    b = FakeBroker(df2)
    now = (nxt.index[-1] + pd.Timedelta(hours=1, seconds=10)).to_pydatetime()
    assert Bot(cfg, b, dry_run=False).step(now) == "no signal"
    assert b.orders == []


def test_entry_still_valid_helper(cfg):
    df = make_bars(last_breakout="up")
    sig = latest_signal(df, cfg.strategy)
    just_after = (df.index[-1] + pd.Timedelta(hours=1, seconds=10)).to_pydatetime()
    ok, why = entry_still_valid(sig, sig.close + 0.1, just_after, 3600, 0.5)
    assert ok and why == "ok"
    too_late = (df.index[-1] + pd.Timedelta(hours=2, seconds=1)).to_pydatetime()
    ok, why = entry_still_valid(sig, sig.close + 0.1, too_late, 3600, 0.5)
    assert not ok and "newer bar has closed" in why


class _FakeClock:
    def __init__(self, t=1_000_000.0):
        self.t = t
        self.jumps = []

    def time(self):
        return self.t

    def sleep(self, s):
        extra = self.jumps.pop(0) if self.jumps else 0
        self.t += s + extra


def test_wake_from_pause_cuts_sleep_short(cfg, caplog):
    clock = _FakeClock()
    clock.jumps = [3600]  # first 5s slice actually lasts an hour (machine was paused)
    bot = Bot(cfg, FakeBroker(make_bars()), dry_run=True, time_fn=clock.time, sleeper=clock.sleep)
    with caplog.at_level("INFO", logger="tlbot"):
        assert bot._wait_for_next_poll(30) is True
    assert "pause/wake" in caplog.text and "re-checking immediately" in caplog.text
    # should not have continued sleeping the remaining 25s
    assert clock.t == pytest.approx(1_000_000.0 + 5.0 + 3600)


def test_normal_poll_sleep_is_not_a_wake(cfg):
    clock = _FakeClock()
    bot = Bot(cfg, FakeBroker(make_bars()), dry_run=True, time_fn=clock.time, sleeper=clock.sleep)
    assert bot._wait_for_next_poll(30) is False
    assert clock.t == pytest.approx(1_000_000.0 + 30.0)


def test_deprecated_max_signal_age_is_ignored(tmp_path, cfg):
    """Old configs that still have max_signal_age_seconds should load."""
    src = Path(os.path.join(ROOT, "config.yaml")).read_text()
    src = src.replace("max_chase_atr: 0.5", "max_chase_atr: 0.5\n  max_signal_age_seconds: 300")
    # easier: append is wrong; just write a minimal valid snippet via the loaded cfg path
    from bot.config import load_config
    p = tmp_path / "c.yaml"
    raw = Path(os.path.join(ROOT, "config.yaml")).read_text()
    raw += ""  # touch
    # inject the deprecated key under bot:
    raw = raw.replace("  max_chase_atr: 0.5", "  max_chase_atr: 0.5\n  max_signal_age_seconds: 300")
    p.write_text(raw)
    c = load_config(p)
    assert c.bot.max_chase_atr == 0.5
    assert not hasattr(c.bot, "max_signal_age_seconds") or not getattr(c.bot, "max_signal_age_seconds", None)


def test_wide_spread_blocks_entry(cfg):
    df = make_bars(last_breakout="up")
    last = df.iloc[-1].close
    b = FakeBroker(df, bid=last - 2, ask=last + 2)
    assert Bot(cfg, b, dry_run=False).step(now_after(df)) == "spread too wide"


def test_no_second_signal_while_virtual_dry_run_position(cfg, caplog):
    df = make_bars(last_breakout="up")
    b = FakeBroker(df)
    bot = Bot(cfg, b, dry_run=True)
    bot.step(now_after(df))
    nxt = df.iloc[[-1]].copy()
    nxt.index = [df.index[-1] + pd.Timedelta(hours=1)]
    c = float(df.iloc[-1].close)
    nxt[["open", "high", "low", "close"]] = [c, c + 0.2, c - 0.2, c]   # quiet bar: neither SL nor TP hit
    df2 = pd.concat([df, nxt])
    b._bars = df2
    assert bot.step(now_after(df2)) == "virtual position open"
    # a bar that runs through the target closes the virtual position
    t2 = nxt.copy(); t2.index = [nxt.index[-1] + pd.Timedelta(hours=1)]; t2[["high", "close"]] = [c + 500, c + 500]
    df3 = pd.concat([df2, t2]); b._bars = df3
    with caplog.at_level("INFO", logger="tlbot"):
        bot.step(now_after(df3))
    assert "closed at bar" in caplog.text and "TARGET" in caplog.text
