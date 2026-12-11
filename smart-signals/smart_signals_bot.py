import backtrader as bt


class SmartSignalsStrategy(bt.Strategy):
    """
    Smart Signals - Python / Backtrader port of the Pine v5 "Smart Signals" indicator,
    for TradeLocker Studio (Bot Studio).

    Signals (evaluated only on CLOSED bars, so they never repaint):
      BUY / SELL     SuperTrend-style ATR trailing stop flips (default ATR 10 x 3.0)
      L-BUY / L-SELL Liquidity sweep of a COMPLETED Asia (19:00-03:00 New York) or London
                     (03:00-08:00 New York) high/low: the bar wicks through the level and
                     closes back inside, in the trend direction, once per level.
    Trading: one position at a time, ATR stop loss, take profit = RR x stop distance.
    No win rate is claimed. Test on the demo account first.
    """

    params = {
        # ----- TradeLocker Studio sizer (docs: tradelocker.com/how-to/use-a-bot-sizer) -----
        "sizer": "FixedLotSizer",
        "sizer_lots": 0.01,
        # ----- BUY / SELL (SuperTrend) -----
        "trade_buysell": True,
        "atr_len": 10,
        "atr_mult": 3.0,
        # ----- Liquidity BUY / SELL -----
        "trade_liquidity": True,
        "liq_filter": "SuperTrend",  # "SuperTrend", "EMA 200", "SuperTrend or EMA 200", "SuperTrend and EMA 200"
        "ema_len": 200,
        # ----- Sessions (hours, in the session timezone) -----
        "tz_mode": "NY",  # "NY" = New York with automatic daylight saving, "UTC", or "FIXED"
        "fixed_offset_hours": 0,  # only used when tz_mode is "FIXED" (hours to ADD to bar time)
        "asia_start": 19,
        "asia_end": 3,
        "london_start": 3,
        "london_end": 8,
        # ----- Trade direction and exits -----
        "allow_long": True,
        "allow_short": True,
        "opposite_action": "reverse",  # "reverse", "close" or "ignore" on an opposite signal
        "use_sl_tp": True,
        "sl_atr_mult": 1.5,  # stop loss distance = sl_atr_mult x ATR
        "rr": 2.0,  # take profit distance = rr x stop distance
        "use_bracket": False,  # True = send stop/limit bracket orders (test in backtest first)
        "pending_bars": 3,  # a queued reversal entry is dropped after this many bars
        "verbose": True,
    }

    def __init__(self):
        self.atr = bt.indicators.ATR(self.data, period=self.p.atr_len)
        self.ema = bt.indicators.EMA(self.data.close, period=self.p.ema_len)

        # SuperTrend state
        self.st_trend = 1
        self.prev_lo = None
        self.prev_hi = None

        # Session state (Asia / London)
        self.asia_in_prev = False
        self.asia_hi = None
        self.asia_lo = None
        self.asia_ready = False
        self.asia_hi_used = False
        self.asia_lo_used = False
        self.lon_in_prev = False
        self.lon_hi = None
        self.lon_lo = None
        self.lon_ready = False
        self.lon_hi_used = False
        self.lon_lo_used = False

        # Order / trade state
        self.main_order = None
        self.bracket_orders = []
        self.want = 0  # queued entry direction: 1 long, -1 short, 0 none
        self.want_age = 0
        self.want_atr = 0.0
        self.entry_dir = 0
        self.sl_price = None
        self.tp_price = None
        self.sig_atr = 0.0
        self.last_signal = ""

    # ------------------------------------------------------------------ helpers
    def log(self, txt):
        if self.p.verbose:
            print(self.data.datetime.datetime(0).isoformat() + "  " + txt)

    def ny_offset_hours(self, dt):
        # US daylight saving: starts 2nd Sunday of March 02:00 local (07:00 UTC),
        # ends 1st Sunday of November 02:00 local (06:00 UTC). dt is naive UTC.
        m1 = dt.replace(month=3, day=1, hour=7, minute=0, second=0, microsecond=0)
        first_sun_mar = 1 + (6 - m1.weekday()) % 7
        dst_start = m1.replace(day=first_sun_mar + 7)
        n1 = dt.replace(month=11, day=1, hour=6, minute=0, second=0, microsecond=0)
        first_sun_nov = 1 + (6 - n1.weekday()) % 7
        dst_end = n1.replace(day=first_sun_nov)
        if dst_start <= dt < dst_end:
            return -4
        return -5

    def local_minute_of_day(self, dt):
        if self.p.tz_mode == "NY":
            off = self.ny_offset_hours(dt)
        elif self.p.tz_mode == "FIXED":
            off = self.p.fixed_offset_hours
        else:
            off = 0
        total = dt.hour * 60 + dt.minute + int(off * 60)
        return total % 1440

    def in_session(self, minute_of_day, start_hour, end_hour):
        s = start_hour * 60
        e = end_hour * 60
        if s < e:
            return minute_of_day >= s and minute_of_day < e
        return minute_of_day >= s or minute_of_day < e

    # --------------------------------------------------------- signal calculation
    def supertrend_flip(self, high, low, close, prev_close):
        atr = self.atr[0]
        src = (high + low) / 2.0
        band_lo = src - self.p.atr_mult * atr
        band_hi = src + self.p.atr_mult * atr
        prev_lo = self.prev_lo if self.prev_lo is not None else band_lo
        prev_hi = self.prev_hi if self.prev_hi is not None else band_hi
        if prev_close is not None and prev_close > prev_lo:
            band_lo = max(band_lo, prev_lo)
        if prev_close is not None and prev_close < prev_hi:
            band_hi = min(band_hi, prev_hi)
        old_trend = self.st_trend
        if self.st_trend == -1 and close > prev_hi:
            self.st_trend = 1
        elif self.st_trend == 1 and close < prev_lo:
            self.st_trend = -1
        self.prev_lo = band_lo
        self.prev_hi = band_hi
        raw_buy = self.st_trend == 1 and old_trend == -1
        raw_sell = self.st_trend == -1 and old_trend == 1
        return raw_buy, raw_sell

    def update_sessions(self, high, low, minute_of_day):
        in_asia = self.in_session(minute_of_day, self.p.asia_start, self.p.asia_end)
        in_lon = self.in_session(minute_of_day, self.p.london_start, self.p.london_end)

        if in_asia:
            if not self.asia_in_prev or self.asia_hi is None:
                self.asia_hi = high
                self.asia_lo = low
                self.asia_ready = False
                self.asia_hi_used = False
                self.asia_lo_used = False
            else:
                self.asia_hi = max(self.asia_hi, high)
                self.asia_lo = min(self.asia_lo, low)
        elif self.asia_in_prev and self.asia_hi is not None:
            self.asia_ready = True
        self.asia_in_prev = in_asia

        if in_lon:
            if not self.lon_in_prev or self.lon_hi is None:
                self.lon_hi = high
                self.lon_lo = low
                self.lon_ready = False
                self.lon_hi_used = False
                self.lon_lo_used = False
            else:
                self.lon_hi = max(self.lon_hi, high)
                self.lon_lo = min(self.lon_lo, low)
        elif self.lon_in_prev and self.lon_hi is not None:
            self.lon_ready = True
        self.lon_in_prev = in_lon

    def liquidity_signals(self, high, low, close):
        bull_st = self.st_trend == 1
        bear_st = self.st_trend == -1
        bull_ema = close > self.ema[0]
        bear_ema = close < self.ema[0]
        flt = self.p.liq_filter
        if flt == "EMA 200":
            trend_up = bull_ema
            trend_down = bear_ema
        elif flt == "SuperTrend or EMA 200":
            trend_up = bull_st or bull_ema
            trend_down = bear_st or bear_ema
        elif flt == "SuperTrend and EMA 200":
            trend_up = bull_st and bull_ema
            trend_down = bear_st and bear_ema
        else:
            trend_up = bull_st
            trend_down = bear_st

        sweep_asia_lo = self.asia_ready and (not self.asia_lo_used) and low < self.asia_lo and close > self.asia_lo
        sweep_lon_lo = self.lon_ready and (not self.lon_lo_used) and low < self.lon_lo and close > self.lon_lo
        sweep_asia_hi = self.asia_ready and (not self.asia_hi_used) and high > self.asia_hi and close < self.asia_hi
        sweep_lon_hi = self.lon_ready and (not self.lon_hi_used) and high > self.lon_hi and close < self.lon_hi

        liq_buy = (sweep_asia_lo or sweep_lon_lo) and trend_up
        liq_sell = (sweep_asia_hi or sweep_lon_hi) and trend_down

        # every swept level is used up, whether or not the trend filter allowed a signal
        if sweep_asia_lo:
            self.asia_lo_used = True
        if sweep_lon_lo:
            self.lon_lo_used = True
        if sweep_asia_hi:
            self.asia_hi_used = True
        if sweep_lon_hi:
            self.lon_hi_used = True
        return liq_buy, liq_sell

    # --------------------------------------------------------------- order logic
    def notify_order(self, order):
        if order.status in [order.Submitted, order.Accepted]:
            return
        if self.main_order is not None and order.ref == self.main_order.ref:
            if order.status == order.Completed:
                if self.position.size != 0 and self.entry_dir != 0 and order.isbuy() == (self.entry_dir == 1):
                    fill = order.executed.price
                    dist = self.p.sl_atr_mult * self.sig_atr
                    if self.entry_dir == 1:
                        self.sl_price = fill - dist
                        self.tp_price = fill + self.p.rr * dist
                    else:
                        self.sl_price = fill + dist
                        self.tp_price = fill - self.p.rr * dist
                    self.log("FILLED dir=" + str(self.entry_dir) + " price=" + str(round(fill, 3)) +
                             " SL=" + str(round(self.sl_price, 3)) + " TP=" + str(round(self.tp_price, 3)))
            elif order.status in [order.Canceled, order.Margin, order.Rejected]:
                self.log("ORDER FAILED status=" + order.getstatusname())
            self.main_order = None
        if self.position.size == 0 and self.main_order is None:
            self.entry_dir = 0

    def cancel_brackets(self):
        for o in self.bracket_orders:
            if o is not None and o.alive():
                self.cancel(o)
        self.bracket_orders = []

    def open_trade(self, direction, atr):
        self.sig_atr = atr
        self.entry_dir = direction
        if self.p.use_sl_tp and self.p.use_bracket:
            close = self.data.close[0]
            dist = self.p.sl_atr_mult * atr
            if direction == 1:
                orders = self.buy_bracket(exectype=bt.Order.Market, price=close,
                                          stopprice=close - dist, limitprice=close + self.p.rr * dist)
            else:
                orders = self.sell_bracket(exectype=bt.Order.Market, price=close,
                                           stopprice=close + dist, limitprice=close - self.p.rr * dist)
            self.main_order = orders[0]
            self.bracket_orders = [orders[1], orders[2]]
        elif direction == 1:
            self.main_order = self.buy()
        else:
            self.main_order = self.sell()
        self.log("ENTER " + ("LONG" if direction == 1 else "SHORT") + " (" + self.last_signal + ")")

    def manage_exits(self):
        if not self.p.use_sl_tp or self.p.use_bracket:
            return False
        if self.sl_price is None or self.tp_price is None or self.position.size == 0:
            return False
        high = self.data.high[0]
        low = self.data.low[0]
        hit = ""
        if self.position.size > 0:
            if low <= self.sl_price:
                hit = "SL"
            elif high >= self.tp_price:
                hit = "TP"
        else:
            if high >= self.sl_price:
                hit = "SL"
            elif low <= self.tp_price:
                hit = "TP"
        if hit != "":
            self.log("EXIT " + hit)
            self.main_order = self.close()
            self.sl_price = None
            self.tp_price = None
            return True
        return False

    def next(self):
        dt = self.data.datetime.datetime(0)
        high = self.data.high[0]
        low = self.data.low[0]
        close = self.data.close[0]
        prev_close = self.data.close[-1] if len(self.data) > 1 else None
        atr = self.atr[0]

        # 1) update indicators / session state on every closed bar
        raw_buy, raw_sell = self.supertrend_flip(high, low, close, prev_close)
        self.update_sessions(high, low, self.local_minute_of_day(dt))
        liq_buy, liq_sell = self.liquidity_signals(high, low, close)

        go_long = (self.p.trade_buysell and raw_buy) or (self.p.trade_liquidity and liq_buy)
        go_short = (self.p.trade_buysell and raw_sell) or (self.p.trade_liquidity and liq_sell)
        if go_long and go_short:
            go_long = False
            go_short = False
        if go_long:
            self.last_signal = "BUY" if (self.p.trade_buysell and raw_buy) else "L-BUY"
        if go_short:
            self.last_signal = "SELL" if (self.p.trade_buysell and raw_sell) else "L-SELL"

        # 2) wait while an entry / exit order is still working
        if self.main_order is not None:
            return

        # 3) stop loss / take profit (bar high and low, stop checked first)
        if self.manage_exits():
            return

        # 4) queue the new signal
        direction = 0
        if go_long and self.p.allow_long:
            direction = 1
        if go_short and self.p.allow_short:
            direction = -1
        pos = 0
        if self.position.size > 0:
            pos = 1
        elif self.position.size < 0:
            pos = -1

        if direction != 0:
            if pos == 0:
                self.want = direction
                self.want_atr = atr
                self.want_age = 0
            elif pos != direction:
                self.log("OPPOSITE SIGNAL " + self.last_signal)
                if self.p.opposite_action == "reverse":
                    self.want = direction
                    self.want_atr = atr
                    self.want_age = 0
                    self.cancel_brackets()
                    self.main_order = self.close()
                    self.sl_price = None
                    self.tp_price = None
                    return
                if self.p.opposite_action == "close":
                    self.want = 0
                    self.cancel_brackets()
                    self.main_order = self.close()
                    self.sl_price = None
                    self.tp_price = None
                    return
            # same direction as the open position: do nothing (one position at a time)

        # 5) enter if flat and something is queued
        if pos == 0 and self.want != 0:
            if self.want_age <= self.p.pending_bars:
                self.open_trade(self.want, self.want_atr)
            self.want = 0
        elif self.want != 0:
            self.want_age += 1
            if self.want_age > self.p.pending_bars:
                self.want = 0

    def stop(self):
        self.log("Smart Signals stopped. Final portfolio value: " + str(round(self.broker.getvalue(), 2)))
