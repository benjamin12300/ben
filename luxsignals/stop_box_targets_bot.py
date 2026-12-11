import backtrader as bt


class StopBoxTargetsStrategy(bt.Strategy):
    """
    Signal Pro: Stop Box & Targets - Python / Backtrader companion to the Pine v5
    indicator of the same name, for TradeLocker Studio (Bot Studio).
    For education only. Not financial advice. Test on a demo account first.

    Signals (evaluated only on CLOSED bars, so they never repaint):
      BUY / SELL   ATR trailing-stop (SuperTrend-style) flip. Optional EMA trend filter.
    Trade plan for every signal:
      Stop         ATR stop (entry -/+ sl_mult x ATR) or swing low/high of the last N bars.
                   The distance is clamped between min_risk_atr and max_risk_atr (x ATR).
      Targets      up to 4, at R multiples of the stop distance (default 1R, 2R, 3R, 4R).
      Partials     a % of the position closes at each target reached (rescaled over the
                   targets in use, so 25/25/25/25 is an even split for any target count).
                   The last target closes whatever is left.
      Breakeven    optional: after TP1 the stop moves to the entry price.
      Exit         last target, stop, or opposite signal (reverse / close / ignore).
    Presets: "Auto" picks ATR length, multiplier and stop size from the chart timeframe,
             "Scalping" (fast, tight), "Swing" (slow, wide) or "Manual".
    Sizing: size_mode "risk" sizes each trade so that the stop loss risks risk_pct % of
            account equity. size_mode "sizer" uses the TradeLocker Studio bot sizer.
    How exits work: stops and targets are checked against each CLOSED bar's high and low
    (stop first when both are touched) and the exit order is sent as a market order that
    fills at the next bar's open, so real fills can differ from the target price.
    No win rate is claimed.
    """

    params = {
        # ----- Sizing -----
        "size_mode": "risk",  # "risk" = risk_pct of equity per trade, "sizer" = Studio bot sizer
        "risk_pct": 1.0,  # % of equity risked if the stop is hit (size_mode "risk")
        "contract_size": 100.0,  # units per 1.00 lot (XAUUSD = 100 oz). Check your TradeLocker symbol!
        "min_lot": 0.01,
        "lot_step": 0.01,
        "max_lot": 5.0,
        "min_lot_fallback": False,  # True = trade min_lot even if it risks more than risk_pct
        # ----- TradeLocker Studio sizer (docs: tradelocker.com/how-to/use-a-bot-sizer) -----
        "sizer": "FixedLotSizer",
        "sizer_lots": 0.01,
        # ----- Preset and signals -----
        "preset": "Auto",  # "Auto", "Scalping", "Swing" or "Manual"
        "tf_minutes_override": 0,  # 0 = detect the chart timeframe, else minutes (e.g. 240 for 4h)
        "manual_atr_len": 10,
        "manual_atr_mult": 3.0,
        "manual_sl_mult": 1.5,
        "trend_filter": "Off",  # "Off" or "EMA" (buys above the EMA, sells below it)
        "ema_len": 200,
        "allow_long": True,
        "allow_short": True,
        "opposite_action": "reverse",  # "reverse", "close" or "ignore" on an opposite flip
        "pending_bars": 3,  # a queued entry is dropped after this many bars
        # ----- Stop -----
        "stop_mode": "ATR",  # "ATR" or "Swing"
        "swing_len": 10,
        "swing_buffer_atr": 0.1,
        "min_risk_atr": 0.5,
        "max_risk_atr": 5.0,
        "be_after_tp1": False,
        # ----- Targets (R multiples) and % of the trade closed at each -----
        "num_targets": 4,  # 1 to 4
        "tp1_r": 1.0,
        "tp2_r": 2.0,
        "tp3_r": 3.0,
        "tp4_r": 4.0,
        "tp1_pct": 25.0,
        "tp2_pct": 25.0,
        "tp3_pct": 25.0,
        "tp4_pct": 25.0,
        "verbose": True,
    }

    # ------------------------------------------------------------------ setup
    def __init__(self):
        p = self.p
        self.n_tp = int(min(4, max(1, p.num_targets)))
        self.tf_sec = self.detect_tf_seconds()
        self.atr_len, self.atr_mult, self.sl_mult = self.resolve_preset()

        self.atr = bt.indicators.ATR(self.data, period=self.atr_len)
        self.ema = None
        if p.trend_filter == "EMA":
            self.ema = bt.indicators.EMA(self.data.close, period=p.ema_len)
        self.swing_lo = bt.indicators.Lowest(self.data.low, period=p.swing_len)
        self.swing_hi = bt.indicators.Highest(self.data.high, period=p.swing_len)

        r_all = [p.tp1_r, p.tp2_r, p.tp3_r, p.tp4_r]
        pct_all = [p.tp1_pct, p.tp2_pct, p.tp3_pct, p.tp4_pct]
        self.tp_r = [float(x) for x in r_all[:self.n_tp]]
        pct = [max(0.0, float(x)) for x in pct_all[:self.n_tp]]
        total_pct = sum(pct)
        if total_pct > 0:
            self.tp_frac = [x / total_pct for x in pct]
        else:
            self.tp_frac = [1.0 / self.n_tp] * self.n_tp

        # SuperTrend state
        self.st_trend = 1
        self.prev_lo = None
        self.prev_hi = None

        # Order / trade state
        self.work = {}  # ref -> order, orders that are still working
        self.entry_order = None
        self.want = 0  # queued entry direction: 1 long, -1 short, 0 none
        self.want_age = 0
        self.want_dist = 0.0
        self.entry_dir = 0
        self.entry_price = None
        self.dist = 0.0
        self.sl_price = None
        self.tp_prices = []
        self.next_tp = 0
        self.be_done = False
        self.total_size = 0.0
        self.remaining = 0.0
        self.carry = 0.0
        self.last_signal = ""

    # ------------------------------------------------------------------ helpers
    def log(self, txt):
        if self.p.verbose:
            print(self.data.datetime.datetime(0).isoformat() + "  " + txt)

    def detect_tf_seconds(self):
        if self.p.tf_minutes_override and self.p.tf_minutes_override > 0:
            return int(self.p.tf_minutes_override) * 60
        try:
            tf = self.data._timeframe
            comp = self.data._compression or 1
            if tf == bt.TimeFrame.Seconds:
                return comp
            if tf == bt.TimeFrame.Minutes:
                return comp * 60
            if tf == bt.TimeFrame.Days:
                return comp * 86400
            if tf == bt.TimeFrame.Weeks:
                return comp * 7 * 86400
            if tf == bt.TimeFrame.Months:
                return comp * 30 * 86400
        except Exception:
            pass
        return 3600  # unknown: assume 1 hour

    def resolve_preset(self):
        p = self.p
        if p.preset == "Scalping":
            return 7, 1.8, 1.0
        if p.preset == "Swing":
            return 14, 3.0, 2.0
        if p.preset == "Manual":
            return int(p.manual_atr_len), float(p.manual_atr_mult), float(p.manual_sl_mult)
        s = self.tf_sec  # Auto
        if s <= 300:
            return 7, 1.8, 1.0
        if s <= 900:
            return 8, 2.2, 1.2
        if s <= 3600:
            return 10, 2.6, 1.5
        if s <= 14400:
            return 10, 3.0, 1.8
        return 14, 3.5, 2.0

    def pos_size(self):
        # backtrader can leave float dust like 1e-17 after partial closes
        size = self.position.size
        if abs(size) < 1e-9:
            return 0.0
        return size

    def round_lots(self, lots):
        step = self.p.lot_step
        if step <= 0:
            return lots
        return round(int(lots / step + 1e-9) * step, 8)

    # --------------------------------------------------------- signal calculation
    def supertrend_flip(self, high, low, close, prev_close):
        atr = self.atr[0]
        src = (high + low) / 2.0
        band_lo = src - self.atr_mult * atr
        band_hi = src + self.atr_mult * atr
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

    def stop_distance(self, direction, close, atr):
        p = self.p
        if p.stop_mode == "Swing":
            if direction == 1:
                raw = close - (self.swing_lo[0] - p.swing_buffer_atr * atr)
            else:
                raw = (self.swing_hi[0] + p.swing_buffer_atr * atr) - close
        else:
            raw = self.sl_mult * atr
        return min(max(raw, p.min_risk_atr * atr), p.max_risk_atr * atr)

    def calc_lots(self, dist):
        p = self.p
        equity = self.broker.getvalue()
        risk_cash = equity * p.risk_pct / 100.0
        lots = risk_cash / (dist * p.contract_size)
        lots = self.round_lots(lots)
        if lots > p.max_lot:
            lots = p.max_lot
        if lots < p.min_lot:
            if p.min_lot_fallback:
                lots = p.min_lot
            else:
                return 0.0
        return lots

    # --------------------------------------------------------------- order logic
    def track(self, order):
        if order is not None:
            self.work[order.ref] = order
        return order

    def reset_trade(self):
        self.entry_dir = 0
        self.entry_price = None
        self.sl_price = None
        self.tp_prices = []
        self.next_tp = 0
        self.be_done = False
        self.total_size = 0.0
        self.remaining = 0.0
        self.carry = 0.0

    def notify_order(self, order):
        if order.status in [order.Submitted, order.Accepted]:
            return
        self.work.pop(order.ref, None)
        if self.entry_order is not None and order.ref == self.entry_order.ref:
            self.entry_order = None
            if order.status == order.Completed:
                fill = order.executed.price
                d = self.entry_dir
                self.entry_price = fill
                self.total_size = abs(order.executed.size)
                self.remaining = self.total_size
                self.carry = 0.0
                self.next_tp = 0
                self.be_done = False
                self.sl_price = fill - d * self.dist
                self.tp_prices = [fill + d * r * self.dist for r in self.tp_r]
                self.log("FILLED dir=" + str(d) + " price=" + str(round(fill, 3)) +
                         " lots=" + str(round(self.total_size, 4)) +
                         " SL=" + str(round(self.sl_price, 3)) +
                         " TPs=" + ",".join(str(round(x, 3)) for x in self.tp_prices))
            else:
                self.log("ENTRY FAILED status=" + order.getstatusname())
                self.reset_trade()
        elif order.status in [order.Canceled, order.Margin, order.Rejected]:
            self.log("ORDER FAILED status=" + order.getstatusname())
        if self.pos_size() == 0 and not self.work and self.entry_order is None:
            self.reset_trade()

    def part_size(self, idx):
        want = self.total_size * self.tp_frac[idx] + self.carry
        part = self.round_lots(want)
        if part < self.p.min_lot:
            self.carry = want
            return 0.0
        self.carry = want - part
        return part

    def reduce_position(self, lots):
        if self.entry_dir == 1:
            self.track(self.sell(size=lots))
        else:
            self.track(self.buy(size=lots))
        self.remaining = round(self.remaining - lots, 8)

    def close_all(self, why):
        self.log("CLOSE ALL (" + why + ")")
        if self.work and self.remaining > 0:
            # partial closes were sent on this same bar and have not filled yet, so
            # close() would still see the old size: close the planned remainder instead
            if self.entry_dir == 1:
                self.track(self.sell(size=self.remaining))
            else:
                self.track(self.buy(size=self.remaining))
        else:
            self.track(self.close())
        self.remaining = 0.0
        self.sl_price = None
        self.tp_prices = []

    def manage_trade(self):
        """Stop first, then targets in order. Returns True if an order was sent."""
        if self.pos_size() == 0 or self.entry_dir == 0 or self.sl_price is None:
            return False
        d = self.entry_dir
        high = self.data.high[0]
        low = self.data.low[0]
        stop_hit = (low <= self.sl_price) if d == 1 else (high >= self.sl_price)
        if stop_hit:
            self.close_all("STOP" if not self.be_done else "BREAKEVEN STOP")
            return True
        sent = False
        while self.next_tp < self.n_tp:
            i = self.next_tp
            tp = self.tp_prices[i]
            reached = (high >= tp) if d == 1 else (low <= tp)
            if not reached:
                break
            self.log("TP" + str(i + 1) + " reached @ " + str(round(tp, 3)))
            if i == self.n_tp - 1:
                self.close_all("LAST TARGET")
                return True
            part = self.part_size(i)
            if part > 0:
                if self.remaining - part < self.p.min_lot - 1e-9:
                    self.close_all("TP" + str(i + 1) + " (remainder below min lot)")
                    return True
                self.reduce_position(part)
                sent = True
            if i == 0 and self.p.be_after_tp1 and not self.be_done:
                self.sl_price = self.entry_price
                self.be_done = True
                self.log("STOP moved to breakeven " + str(round(self.sl_price, 3)))
            self.next_tp += 1
        return sent

    def open_trade(self, direction, dist):
        p = self.p
        if p.size_mode == "risk":
            lots = self.calc_lots(dist)
            if lots <= 0:
                self.log("SKIP: risk of " + str(p.risk_pct) + "% is below the minimum lot size")
                return
        else:
            lots = None
        self.entry_dir = direction
        self.dist = dist
        if lots is None:
            order = self.buy() if direction == 1 else self.sell()
        else:
            order = self.buy(size=lots) if direction == 1 else self.sell(size=lots)
        self.entry_order = self.track(order)
        self.log("ENTER " + ("LONG" if direction == 1 else "SHORT") + " (" + self.last_signal + ")" +
                 " stop dist=" + str(round(dist, 3)) + ("" if lots is None else " lots=" + str(lots)))

    # -------------------------------------------------------------------- next
    def next(self):
        p = self.p
        high = self.data.high[0]
        low = self.data.low[0]
        close = self.data.close[0]
        prev_close = self.data.close[-1] if len(self.data) > 1 else None
        atr = self.atr[0]

        # 1) signals on the closed bar
        raw_buy, raw_sell = self.supertrend_flip(high, low, close, prev_close)
        ema_up = True
        ema_down = True
        if self.ema is not None:
            ema_up = close > self.ema[0]
            ema_down = close < self.ema[0]
        go_long = raw_buy and p.allow_long and ema_up
        go_short = raw_sell and p.allow_short and ema_down

        pos = 0
        if self.pos_size() > 0:
            pos = 1
        elif self.pos_size() < 0:
            pos = -1
        busy = bool(self.work)

        # 2) queue the new signal (a signal in the same direction as an open trade is ignored)
        direction = 1 if go_long else (-1 if go_short else 0)
        if direction != 0 and direction != pos:
            self.last_signal = "BUY" if direction == 1 else "SELL"
            if pos == 0 or p.opposite_action == "reverse":
                self.want = direction
                self.want_dist = self.stop_distance(direction, close, atr)
                self.want_age = 0

        # 3) wait while any order is still working
        if busy:
            return

        # 3b) safety net: an open position with no trade plan is closed
        if pos != 0 and (self.entry_dir == 0 or self.sl_price is None):
            self.close_all("NO TRADE PLAN")
            return

        # 4) stop / targets / partial closes
        if self.manage_trade():
            return

        # 5) opposite flip against an open trade
        if pos != 0:
            opposite = (pos == 1 and raw_sell) or (pos == -1 and raw_buy)
            if opposite and p.opposite_action in ("reverse", "close"):
                self.close_all("OPPOSITE SIGNAL")
                if p.opposite_action == "close":
                    self.want = 0
                return

        # 6) enter if flat and something is queued
        if pos == 0 and self.entry_order is None and self.want != 0:
            if self.want_age <= p.pending_bars:
                self.open_trade(self.want, self.want_dist)
            self.want = 0
        elif self.want != 0:
            self.want_age += 1
            if self.want_age > p.pending_bars:
                self.want = 0

    def stop(self):
        self.log("Signal Pro bot stopped. Final portfolio value: " + str(round(self.broker.getvalue(), 2)))
