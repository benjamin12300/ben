from datetime import datetime, timezone

import numpy as np
import pandas as pd

from bot.sizing import InstrumentSpec

SPEC = InstrumentSpec(contract_size=100, lot_step=0.01, min_lot=0.01, max_lot=50)


def make_bars(n=80, start="2026-01-05 00:00", freq="1h", base=3000.0, seed=1, last_breakout=None):
    """Quiet range-bound bars; optionally force the final bar to break out ('up'|'down')."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    close = base + np.cumsum(rng.normal(0, 0.3, n)) * 0.2
    high, low = close + 1.0, close - 1.0
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}, index=idx)
    if last_breakout:
        k = df.index[-1]
        ch_hi, ch_lo = df["high"].iloc[-21:-1].max(), df["low"].iloc[-21:-1].min()
        if last_breakout == "up":
            df.loc[k, ["close", "high"]] = [ch_hi + 3, ch_hi + 3.5]
        else:
            df.loc[k, ["close", "low"]] = [ch_lo - 3, ch_lo - 3.5]
    return df


class FakeBroker:
    def __init__(self, bars, balance=10000.0, equity=None, bid=None, ask=None, spec=SPEC):
        self._bars, self.balance, self.equity = bars, balance, equity if equity is not None else balance
        last = bars.iloc[-1].close
        self.bid_, self.ask_ = (bid if bid is not None else last - 0.15), (ask if ask is not None else last + 0.15)
        self._spec = spec
        self.orders, self.positions = [], 0

    def account(self): return self.balance, self.equity
    def open_position_count(self): return self.positions
    def bars(self, n, now): return self._bars
    def quote(self): return self.bid_, self.ask_
    def spec(self): return self._spec

    def place_market(self, side, lots, sl, tp):
        self.orders.append((side, lots, sl, tp))
        self.positions += 1
        return str(len(self.orders))


def now_after(df, seconds=10):
    return (df.index[-1] + pd.Timedelta(hours=1) + pd.Timedelta(seconds=seconds)).to_pydatetime()
