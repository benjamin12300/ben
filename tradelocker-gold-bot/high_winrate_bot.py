import backtrader as bt


class HighWinRateGold(bt.Strategy):
    """
    High Win Rate Gold - trend-filtered RSI pullback, for TradeLocker Studio (Bot Studio).

    Idea: buy short-term dips inside an uptrend (and sell short-term spikes inside a
    downtrend), then take a SMALL profit quickly. A small target is reached often, so
    the win rate is high, but each loss is much larger than each win (wide stop).
    No win rate is guaranteed. Test on the demo account first.

    Rules (all checked on CLOSED bars only, orders go in at the next bar):
      Trend    close above EMA(100) = uptrend, close below EMA(100) = downtrend
      Entry    LONG  when uptrend   and RSI(3) < 10  (sharp dip)
               SHORT when downtrend and RSI(3) > 90  (sharp spike)
      Target   take profit when a bar CLOSES 0.4 x ATR(14) in profit
      Stop     stop loss when a bar trades 8 x ATR(14) against the entry
      Time     close the trade after 48 bars if neither target nor stop was hit
      One trade at a time. Made for XAUUSD on the 1 hour chart.
    """

    params = {
        # ----- TradeLocker Studio sizer -----
        "sizer": "FixedLotSizer",
        "sizer_lots": 0.01,
        # ----- Trend and entry -----
        "ema_len": 100,
        "rsi_len": 3,
        "rsi_buy_below": 10,
        "rsi_sell_above": 90,
        "atr_len": 14,
        "allow_long": True,
        "allow_short": True,
        # ----- Exits -----
        "tp_atr": 0.4,  # take profit distance = tp_atr x ATR (small target = high win rate)
        "sl_atr": 8.0,  # stop loss distance = sl_atr x ATR (wide stop = rare but big losses)
        "max_bars": 48,  # time exit: close the trade after this many bars
        # ----- Filters -----
        "warmup_bars": 250,  # no trades until this many bars of history exist
        "start_hour": 0,  # only enter when the bar hour (data time) is >= start_hour ...
        "end_hour": 24,  # ... and < end_hour. 0 and 24 = trade all day
        "verbose": False,
    }

    def __init__(self):
        self.ema = bt.indicators.EMA(self.data.close, period=self.p.ema_len)
        self.rsi = bt.indicators.RSI(self.data.close, period=self.p.rsi_len)
        self.atr = bt.indicators.ATR(self.data, period=self.p.atr_len)

        self.order = None
        self.entry_dir = 0
        self.entry_bar = 0
        self.sig_atr = 0.0
        self.sl_price = None
        self.tp_price = None

    def log(self, txt):
        if self.p.verbose:
            print(self.data.datetime.datetime(0).isoformat() + "  " + txt)

    def notify_order(self, order):
        if order.status in [order.Submitted, order.Accepted]:
            return
        if order.status == order.Completed:
            if self.position.size != 0 and self.entry_dir != 0:
                fill = order.executed.price
                dist_sl = self.p.sl_atr * self.sig_atr
                dist_tp = self.p.tp_atr * self.sig_atr
                if self.entry_dir == 1:
                    self.sl_price = fill - dist_sl
                    self.tp_price = fill + dist_tp
                else:
                    self.sl_price = fill + dist_sl
                    self.tp_price = fill - dist_tp
                self.entry_bar = len(self)
                self.log("FILLED dir=" + str(self.entry_dir) + " price=" + str(round(fill, 2)) +
                         " SL=" + str(round(self.sl_price, 2)) + " TP=" + str(round(self.tp_price, 2)))
        elif order.status in [order.Canceled, order.Margin, order.Rejected]:
            self.log("ORDER FAILED status=" + order.getstatusname())
        self.order = None
        if self.position.size == 0:
            self.entry_dir = 0
            self.sl_price = None
            self.tp_price = None

    def hour_ok(self):
        h = self.data.datetime.datetime(0).hour
        if self.p.start_hour < self.p.end_hour:
            return h >= self.p.start_hour and h < self.p.end_hour
        return h >= self.p.start_hour or h < self.p.end_hour

    def manage_open_trade(self):
        high = self.data.high[0]
        low = self.data.low[0]
        close = self.data.close[0]
        held = len(self) - self.entry_bar + 1
        reason = ""
        if self.position.size > 0:
            if low <= self.sl_price:
                reason = "STOP"
            elif close >= self.tp_price:
                reason = "TARGET"
        else:
            if high >= self.sl_price:
                reason = "STOP"
            elif close <= self.tp_price:
                reason = "TARGET"
        if reason == "" and held >= self.p.max_bars:
            reason = "TIME"
        if reason != "":
            self.log("EXIT " + reason)
            self.order = self.close()

    def next(self):
        if self.order is not None:
            return
        if self.position.size != 0:
            if self.sl_price is not None and self.tp_price is not None:
                self.manage_open_trade()
            return
        if len(self) < self.p.warmup_bars:
            return
        if not self.hour_ok():
            return

        close = self.data.close[0]
        rsi = self.rsi[0]
        up = close > self.ema[0]
        down = close < self.ema[0]

        if self.p.allow_long and up and rsi < self.p.rsi_buy_below:
            self.sig_atr = self.atr[0]
            self.entry_dir = 1
            self.order = self.buy()
            self.log("ENTER LONG rsi=" + str(round(rsi, 1)))
        elif self.p.allow_short and down and rsi > self.p.rsi_sell_above:
            self.sig_atr = self.atr[0]
            self.entry_dir = -1
            self.order = self.sell()
            self.log("ENTER SHORT rsi=" + str(round(rsi, 1)))

    def stop(self):
        self.log("High Win Rate Gold stopped. Final portfolio value: " + str(round(self.broker.getvalue(), 2)))
