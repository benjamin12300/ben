import backtrader as bt

# =====================================================================================
#  ADAPTIVE AI GOLD BOT  -  for TradeLocker Bot Studio (Python + Backtrader)
# =====================================================================================
#  README (plain English)
#  ----------------------
#  WHAT IT DOES
#    "AI" here means the bot adapts to the market by itself using plain maths. There are
#    no outside services, no internet calls and no machine-learning libraries.
#    1) It reads the market REGIME on every closed bar (ADX + efficiency ratio + where the
#       ATR sits versus its own recent history):
#         TREND   = clean directional move   -> trades WITH the trend (default: a close
#                   that breaks the last 20-bar high/low; "Pullback" style is available)
#         RANGE   = choppy sideways market   -> optional mean-reversion, OFF by default
#                   because it did not backtest well
#         DEAD / TOO HOT / UNCLEAR           -> stands aside, no trade
#    2) It only enters when a CONFLUENCE SCORE (max 7) passes a threshold. Each signal adds
#       a point: EMA stack, long-EMA trend filter + slope, MACD momentum, RSI recovery, a
#       confirming candle, ADX strength, trend efficiency. Longs must be above the 200 EMA,
#       shorts below it, and shorts need 2 extra points (they backtested worse).
#    3) It ADAPTS: after losing trades it raises the score it needs and cuts position size
#       (x0.5 after 2 losses in a row, x0.25 after 3). After 4 losses in a row it pauses for
#       12 hours. It tracks trend and range trades separately and switches a mode off for
#       48 hours if its last 8 trades lost 3R or more. Penalties fade while it sits out,
#       so it can never lock itself out for good.
#    4) RISK: every trade has an ATR-based stop loss and take profit, risk-% position
#       sizing, a move to breakeven at +1R, a trailing stop, one position at a time, a max
#       of 3 trades per day, a 2% daily loss cap, a 60-minute cooldown after a loss, an
#       optional London / New York session filter (off: it backtested worse) and a
#       flat-before-the-weekend rule (Friday 21:00 UTC).
#
#  HOW TO PASTE IT INTO BOT STUDIO
#    1) In TradeLocker open Bot Studio and create a new bot (Python / Backtrader).
#    2) Select everything in this file (Ctrl+A), copy it, and paste it over the editor's
#       whole code box so nothing old is left behind. Save it.
#    3) Pick the gold symbol (XAUUSD) and the M15 chart (it also runs on other timeframes).
#    4) Run the BACKTEST first, then a DEMO account for a while. Only then think about
#       live, and only with money you can afford to lose.
#    The file imports only "backtrader". The class name is AdaptiveAIGoldStrategy.
#
#  KEY SETTINGS (all are in the params block just below, each has a comment)
#    risk_pct           % of account risked per trade if the stop is hit (default 1.0)
#                       Small account? Gold's stop can be wide, so the lot may round below
#                       0.01 and the trade is skipped. Lower the stop (sl_atr), raise
#                       risk_pct, or set min_lot_fallback True (risks MORE than risk_pct).
#    contract_size      units per 1.00 lot. XAUUSD is usually 100 oz. CHECK YOUR SYMBOL.
#    base_threshold     confluence score needed to enter (higher = fewer, pickier trades)
#    sl_atr / tp_r      stop distance in ATRs (2.0) / take profit in R, multiples of the stop (3.0)
#    max_trades_per_day, daily_loss_pct, cooldown_minutes   the safety brakes
#    entry_style        "Breakout" (default), "Pullback" or "Both"
#    allow_long / allow_short   turn a direction off (e.g. allow_short False = long only)
#    session_mode       "Off" (default), "London", "NewYork" or "London+NY" (hours are UTC)
#    range_mode         "Off" (default) or "MeanReversion" to also trade sideways markets
#    use_bracket        False = the bot watches closed bars and exits with market orders
#                       (breakeven + trailing work). True = broker-side stop/limit orders
#                       (breakeven + trailing are then off). Test whichever you use.
#
#  HONEST NOTES
#    Results from a backtest are history only and do not predict future results. No profit
#    or win rate is promised. Spread, slippage, swaps and fills differ on a real account.
#    Stops and targets are checked on CLOSED bars and exit at the next bar's open, so real
#    fills can be worse than the stop or target price. Not financial advice.
# =====================================================================================


class AdaptiveAIGoldStrategy(bt.Strategy):
    params = {
        # ----- Position sizing -----
        "size_mode": "risk",  # "risk" = risk_pct of equity per trade, "sizer" = Studio bot sizer
        "risk_pct": 1.0,  # % of equity risked if the stop is hit (size_mode "risk")
        "contract_size": 100.0,  # units per 1.00 lot (XAUUSD = 100 oz). Check your TradeLocker symbol!
        "min_lot": 0.01,
        "lot_step": 0.01,
        "max_lot": 5.0,
        "min_lot_fallback": False,  # True = trade min_lot even if it risks more than risk_pct
        # ----- TradeLocker Studio sizer (used when size_mode = "sizer") -----
        "sizer": "FixedLotSizer",
        "sizer_lots": 0.01,
        # ----- Direction and timeframe -----
        "allow_long": True,
        "allow_short": True,
        "tf_minutes_override": 0,  # 0 = detect the chart timeframe, else minutes (e.g. 15)
        "warmup_bars": 260,  # no trades until this many bars of history exist
        # ----- Indicators -----
        "ema_fast": 9,
        "ema_mid": 21,
        "ema_slow": 50,
        "ema_trend": 200,  # long EMA = higher-timeframe-style trend filter
        "atr_len": 14,
        "adx_len": 14,
        "rsi_len": 14,
        "macd_fast": 12,
        "macd_slow": 26,
        "macd_signal": 9,
        "bb_len": 20,
        "bb_dev": 2.0,
        "er_len": 14,  # efficiency ratio lookback (1.0 = straight line, 0 = pure noise)
        "atr_pct_lookback": 200,  # bars used to rank the current ATR (volatility percentile)
        # ----- Regime detection -----
        "adx_trend": 20.0,  # ADX at or above this (and ER ok) = TREND
        "er_trend": 0.25,  # efficiency ratio at or above this = trending
        "adx_range": 18.0,  # ADX below this and ER below er_range = RANGE
        "er_range": 0.25,
        "dead_atr_pct": 10.0,  # ATR percentile below this = dead market, stand aside
        "hot_atr_pct": 95.0,  # ATR percentile above this = too volatile, stand aside
        # ----- Trend entry style -----
        "entry_style": "Breakout",  # "Pullback", "Breakout" or "Both"
        "breakout_len": 20,  # Breakout: close must beat the high/low of the previous N bars
        # ----- Trend pullback entry -----
        "pullback_bars": 6,  # price must have dipped to the mid EMA zone within this many bars
        "pullback_tol_atr": 0.4,  # how close to the mid EMA counts as "touched" (x ATR)
        "max_extension_atr": 2.5,  # skip if price is more than this many ATR away from the mid EMA
        "rsi_long_min": 42.0,  # RSI window for a healthy long pullback resumption
        "rsi_long_max": 68.0,
        "rsi_short_min": 32.0,
        "rsi_short_max": 58.0,
        # ----- Range (mean reversion) entry, only if range_mode = "MeanReversion" -----
        "range_mode": "Off",  # "Off" or "MeanReversion"
        "range_rsi_low": 32.0,
        "range_rsi_high": 68.0,
        "range_threshold": 4,  # score needed (max 5) in a range
        "range_sl_atr": 1.2,
        "range_tp_r": 1.2,
        # ----- Confluence score -----
        "htf_gate": True,  # hard rule: longs only above the long EMA, shorts only below it
        "short_extra_score": 2,  # extra score points shorts need on top of the threshold (shorts lost in the 2024-26 gold uptrend test)
        "base_threshold": 4,  # score needed in a trend (max 7). Raised automatically after losses
        # ----- Adaptive behaviour -----
        "adapt_enabled": True,
        "adapt_window": 10,  # recent trades remembered
        "adapt_max_extra": 2,  # most points the threshold can be raised by
        "adapt_decay_hours": 24,  # every this many hours without a trade removes 1 point of the raise
        "adapt_size_cut_2": 0.5,  # size multiplier after 2 losses in a row
        "adapt_size_cut_3": 0.25,  # size multiplier after 3 or more losses in a row
        "pause_after_losses": 4,  # pause trading after this many losses in a row ...
        "pause_hours": 12,  # ... for this many hours, then the streak resets
        "mode_window": 8,  # trades per mode (trend/range) looked at
        "mode_disable_r": -3.0,  # switch a mode off if its last trades sum below this many R
        "mode_disable_hours": 48,  # ... for this long, then it gets a fresh start
        # ----- Stop, target, breakeven, trailing -----
        "sl_atr": 2.0,  # stop loss distance = sl_atr x ATR
        "tp_r": 3.0,  # take profit = tp_r x stop distance
        "use_bracket": False,  # True = broker-side stop/limit orders (no breakeven / trailing)
        "be_enabled": True,
        "be_trigger_r": 1.0,  # move the stop to breakeven after this many R of profit
        "be_offset_r": 0.05,  # ... plus this many R beyond entry to cover costs
        "trail_enabled": True,
        "trail_start_r": 1.5,  # trailing starts after this many R of profit
        "trail_atr": 2.5,  # trailing distance = trail_atr x ATR
        "max_hold_hours": 0,  # close a stale trade after this many hours (0 = off)
        # ----- Trade limits and safety -----
        "max_trades_per_day": 3,
        "daily_loss_pct": 2.0,  # stop trading for the day if equity falls this % from the day's start
        "flatten_on_daily_cap": True,  # also close the open trade when the daily cap is hit
        "cooldown_minutes": 60,  # wait this long after a LOSING trade before a new entry
        # ----- Session filter (times are UTC; data_utc_offset shifts them if your data is not UTC) -----
        "session_mode": "Off",  # "Off", "London", "NewYork" or "London+NY"
        "data_utc_offset": 0,  # hours your chart data time is ahead of UTC
        "london_start": 7,
        "london_end": 16,
        "ny_start": 12,
        "ny_end": 21,
        "friday_flat_hour": 21,  # Friday at/after this UTC hour: close trades, no new ones (24 = off)
        "verbose": False,
    }

    # ------------------------------------------------------------------ setup
    def __init__(self):
        p = self.p
        self.tf_sec = self.detect_tf_seconds()
        self.bars_per_hour = max(1.0, 3600.0 / float(self.tf_sec))

        self.ema_f = bt.indicators.EMA(self.data.close, period=p.ema_fast)
        self.ema_m = bt.indicators.EMA(self.data.close, period=p.ema_mid)
        self.ema_s = bt.indicators.EMA(self.data.close, period=p.ema_slow)
        self.ema_t = bt.indicators.EMA(self.data.close, period=p.ema_trend)
        self.atr = bt.indicators.ATR(self.data, period=p.atr_len)
        self.adx = bt.indicators.AverageDirectionalMovementIndex(self.data, period=p.adx_len)
        self.di = bt.indicators.DirectionalIndicator(self.data, period=p.adx_len)
        self.rsi = bt.indicators.RSI(self.data.close, period=p.rsi_len)
        self.macd = bt.indicators.MACD(self.data.close, period_me1=p.macd_fast,
                                       period_me2=p.macd_slow, period_signal=p.macd_signal)
        self.bb = bt.indicators.BollingerBands(self.data.close, period=p.bb_len, devfactor=p.bb_dev)

        self.min_bars = max(int(p.warmup_bars), int(p.atr_pct_lookback) + int(p.atr_len) + 5,
                            int(p.ema_trend) + 15)

        # order / trade state
        self.order = None
        self.bracket_orders = []
        self.entry_dir = 0
        self.entry_mode = ""
        self.entry_price = None
        self.entry_bar = 0
        self.entry_atr = 0.0
        self.entry_risk_cash = 0.0
        self.dist = 0.0
        self.pending_dist = 0.0
        self.pending_tp_r = 0.0
        self.tp_r_used = 0.0
        self.sl_price = None
        self.tp_price = None
        self.best_price = None
        self.be_done = False
        self.size_mult = 1.0
        self.pending_mult = 1.0

        # day / safety state
        self.day = None
        self.day_start_equity = None
        self.trades_today = 0
        self.day_blocked = False
        self.cooldown_until_bar = 0
        self.pause_until_bar = 0

        # adaptive memory
        self.recent_r = []
        self.loss_streak = 0
        self.mode_r = {"trend": [], "range": []}
        self.mode_off_until = {"trend": 0, "range": 0}
        self.last_regime = ""
        self.last_score = 0
        self.last_close_bar = 0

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
                return max(1, comp)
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
        return 900  # unknown: assume 15 minutes

    def hours_to_bars(self, hours):
        return int(hours * self.bars_per_hour + 0.5)

    def pos_size(self):
        size = self.position.size
        if abs(size) < 1e-9:
            return 0.0
        return size

    def round_lots(self, lots):
        step = self.p.lot_step
        if step <= 0:
            return lots
        return round(int(lots / step + 1e-9) * step, 8)

    def calc_lots(self, dist, mult):
        p = self.p
        equity = self.broker.getvalue()
        risk_cash = equity * p.risk_pct / 100.0 * mult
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

    # --------------------------------------------------------- market reading
    def efficiency_ratio(self):
        n = int(self.p.er_len)
        c = self.data.close
        net = abs(c[0] - c[-n])
        path = 0.0
        for i in range(n):
            path += abs(c[-i] - c[-i - 1])
        if path <= 0:
            return 0.0
        return net / path

    def atr_percentile(self):
        n = int(self.p.atr_pct_lookback)
        cur = self.atr[0]
        below = 0
        for i in range(1, n + 1):
            if self.atr[-i] < cur:
                below += 1
        return 100.0 * below / n

    def classify_regime(self, er, atr_pct):
        p = self.p
        if atr_pct < p.dead_atr_pct:
            return "DEAD"
        if atr_pct > p.hot_atr_pct:
            return "HOT"
        adx = self.adx.adx[0]
        if adx >= p.adx_trend and er >= p.er_trend:
            return "TREND"
        if adx < p.adx_range and er < p.er_range:
            return "RANGE"
        return "UNCLEAR"

    def current_threshold(self, base):
        """Adaptive: the score needed rises after losing streaks / a negative recent window."""
        p = self.p
        if not p.adapt_enabled:
            return base
        extra = 0
        if self.loss_streak >= 2:
            extra += 1
        if self.loss_streak >= 4:
            extra += 1
        if len(self.recent_r) >= 6 and sum(self.recent_r) < 0:
            extra += 1
        extra = min(extra, int(p.adapt_max_extra))
        # the penalty fades while the bot sits out, so it can never lock itself out for good
        if p.adapt_decay_hours > 0:
            quiet_bars = len(self) - self.last_close_bar
            extra -= int(quiet_bars / float(self.hours_to_bars(p.adapt_decay_hours)))
        return base + max(0, extra)

    def current_size_mult(self):
        p = self.p
        if not p.adapt_enabled:
            return 1.0
        if self.loss_streak >= 3:
            return p.adapt_size_cut_3
        if self.loss_streak >= 2:
            return p.adapt_size_cut_2
        return 1.0

    def mode_allowed(self, mode):
        if not self.p.adapt_enabled:
            return True
        return len(self) >= self.mode_off_until[mode]

    # --------------------------------------------------------- scoring
    def score_trend(self, d, er):
        """Confluence score (max 7) for a trend-pullback entry in direction d."""
        p = self.p
        close = self.data.close[0]
        opn = self.data.open[0]
        high = self.data.high[0]
        low = self.data.low[0]
        rng = high - low
        score = 0
        # 1) EMA stack fully aligned (required by the caller, still scores)
        if d == 1 and self.ema_f[0] > self.ema_m[0] > self.ema_s[0]:
            score += 1
        elif d == -1 and self.ema_f[0] < self.ema_m[0] < self.ema_s[0]:
            score += 1
        # 2) long EMA trend filter: price on the right side AND long EMA sloping the right way
        slope = self.ema_t[0] - self.ema_t[-10]
        if (d == 1 and close > self.ema_t[0] and slope > 0) or (d == -1 and close < self.ema_t[0] and slope < 0):
            score += 1
        # 3) MACD momentum: histogram on the right side and improving
        h0 = self.macd.macd[0] - self.macd.signal[0]
        h1 = self.macd.macd[-1] - self.macd.signal[-1]
        if (d == 1 and h0 > 0 and h0 > h1) or (d == -1 and h0 < 0 and h0 < h1):
            score += 1
        # 4) RSI in a healthy window and turning back with the trend
        r0 = self.rsi[0]
        r1 = self.rsi[-1]
        if d == 1 and p.rsi_long_min <= r0 <= p.rsi_long_max and r0 > r1:
            score += 1
        elif d == -1 and p.rsi_short_min <= r0 <= p.rsi_short_max and r0 < r1:
            score += 1
        # 5) confirming candle: right colour, decent body, closes in the strong end
        if rng > 0:
            body = abs(close - opn)
            if d == 1 and close > opn and body >= 0.4 * rng and (close - low) >= 0.6 * rng:
                score += 1
            elif d == -1 and close < opn and body >= 0.4 * rng and (high - close) >= 0.6 * rng:
                score += 1
        # 6) ADX rising with the right DI on top
        adx_up = self.adx.adx[0] > self.adx.adx[-3]
        if d == 1 and adx_up and self.di.plusDI[0] > self.di.minusDI[0]:
            score += 1
        elif d == -1 and adx_up and self.di.minusDI[0] > self.di.plusDI[0]:
            score += 1
        # 7) very clean trend (high efficiency ratio)
        if er >= p.er_trend + 0.1:
            score += 1
        return score

    def trend_signal(self, er):
        """Returns (direction, score) or (0, 0). Pullback to the mid EMA, then resume."""
        p = self.p
        atr = self.atr[0]
        close = self.data.close[0]
        if self.ema_f[0] > self.ema_m[0] > self.ema_s[0] and p.allow_long:
            d = 1
        elif self.ema_f[0] < self.ema_m[0] < self.ema_s[0] and p.allow_short:
            d = -1
        else:
            return 0, 0
        if p.htf_gate and ((d == 1 and close < self.ema_t[0]) or (d == -1 and close > self.ema_t[0])):
            return 0, 0
        style = p.entry_style
        if style in ("Pullback", "Both") and self.pullback_ok(d, atr, close):
            return d, self.score_trend(d, er)
        if style in ("Breakout", "Both") and self.breakout_ok(d, atr, close):
            return d, self.score_trend(d, er)
        return 0, 0

    def pullback_ok(self, d, atr, close):
        """Price dipped to the mid EMA zone recently and has now resumed in the trend direction."""
        p = self.p
        touched = False
        for i in range(int(p.pullback_bars)):
            if d == 1 and self.data.low[-i] <= self.ema_m[-i] + p.pullback_tol_atr * atr:
                touched = True
                break
            if d == -1 and self.data.high[-i] >= self.ema_m[-i] - p.pullback_tol_atr * atr:
                touched = True
                break
        if not touched:
            return False
        if d == 1 and close <= self.ema_f[0]:
            return False
        if d == -1 and close >= self.ema_f[0]:
            return False
        if abs(close - self.ema_m[0]) > p.max_extension_atr * atr:
            return False
        return True

    def breakout_ok(self, d, atr, close):
        """Close pushes beyond the previous N-bar extreme, in the trend direction."""
        n = int(self.p.breakout_len)
        if d == 1:
            level = self.data.high[-1]
            for i in range(2, n + 1):
                if self.data.high[-i] > level:
                    level = self.data.high[-i]
            return close > level
        level = self.data.low[-1]
        for i in range(2, n + 1):
            if self.data.low[-i] < level:
                level = self.data.low[-i]
        return close < level

    def range_signal(self, er):
        """Mean reversion from the Bollinger bands. Returns (direction, score)."""
        p = self.p
        atr = self.atr[0]
        close = self.data.close[0]
        opn = self.data.open[0]
        high = self.data.high[0]
        low = self.data.low[0]
        rng = high - low
        bot = self.bb.bot[0]
        top = self.bb.top[0]
        mid = self.bb.mid[0]
        d = 0
        # gate: previous bar pierced a band and this bar closed back inside, in the reversal colour
        if p.allow_long and self.data.low[-1] <= self.bb.bot[-1] and close > bot and close > opn:
            d = 1
        elif p.allow_short and self.data.high[-1] >= self.bb.top[-1] and close < top and close < opn:
            d = -1
        if d == 0:
            return 0, 0
        score = 1  # the band reversal itself
        r0 = self.rsi[0]
        r1 = self.rsi[-1]
        rmin = min(r1, self.rsi[-2])
        rmax = max(r1, self.rsi[-2])
        if d == 1 and rmin <= p.range_rsi_low and r0 > r1:
            score += 1
        elif d == -1 and rmax >= p.range_rsi_high and r0 < r1:
            score += 1
        if rng > 0:
            if d == 1 and (min(close, opn) - low) >= 0.3 * rng:
                score += 1  # lower wick rejection
            elif d == -1 and (high - max(close, opn)) >= 0.3 * rng:
                score += 1
        if self.adx.adx[0] <= self.adx.adx[-3]:
            score += 1  # trend strength fading
        room = (mid - close) if d == 1 else (close - mid)
        if room >= 1.0 * atr:
            score += 1  # enough room back to the middle band
        return d, score

    # --------------------------------------------------------- gates
    def update_day(self, dt):
        d = dt.date()
        if d != self.day:
            self.day = d
            self.day_start_equity = self.broker.getvalue()
            self.trades_today = 0
            self.day_blocked = False

    def utc_hour(self, dt):
        return (dt.hour - int(self.p.data_utc_offset)) % 24

    def session_ok(self, dt):
        p = self.p
        mode = p.session_mode
        if mode == "Off":
            return True
        h = self.utc_hour(dt)
        in_london = p.london_start <= h < p.london_end
        in_ny = p.ny_start <= h < p.ny_end
        if mode == "London":
            return in_london
        if mode == "NewYork":
            return in_ny
        return in_london or in_ny

    def friday_flat_time(self, dt):
        if self.p.friday_flat_hour >= 24:
            return False
        # weekday uses the UTC-shifted time
        shifted = dt.hour - int(self.p.data_utc_offset)
        wd = dt.weekday()
        if shifted >= 24:
            wd = (wd + 1) % 7
        elif shifted < 0:
            wd = (wd - 1) % 7
        return wd == 4 and (shifted % 24) >= self.p.friday_flat_hour

    def check_daily_cap(self):
        if self.day_blocked:
            return True
        if self.p.daily_loss_pct <= 0 or not self.day_start_equity:
            return False
        eq = self.broker.getvalue()
        loss_pct = (self.day_start_equity - eq) / self.day_start_equity * 100.0
        if loss_pct >= self.p.daily_loss_pct:
            self.day_blocked = True
            self.log("DAILY LOSS CAP hit: " + str(round(loss_pct, 2)) + "%")
            return True
        return False

    # --------------------------------------------------------------- order logic
    def cancel_brackets(self):
        for o in self.bracket_orders:
            if o is not None and o.alive():
                self.cancel(o)
        self.bracket_orders = []

    def reset_trade(self):
        self.entry_dir = 0
        self.entry_price = None
        self.sl_price = None
        self.tp_price = None
        self.best_price = None
        self.be_done = False
        self.dist = 0.0
        # entry_mode and entry_risk_cash are kept: notify_trade reads them right after

    def notify_order(self, order):
        if order.status in [order.Submitted, order.Accepted]:
            return
        is_bracket_leg = order in self.bracket_orders
        if order.status == order.Completed:
            if self.pos_size() != 0 and self.entry_dir != 0 and self.entry_price is None:
                fill = order.executed.price
                d = self.entry_dir
                self.entry_price = fill
                self.entry_bar = len(self)
                self.dist = self.pending_dist
                self.tp_r_used = self.pending_tp_r
                self.sl_price = fill - d * self.dist
                self.tp_price = fill + d * self.tp_r_used * self.dist
                self.best_price = fill
                self.be_done = False
                self.size_mult = self.pending_mult
                self.entry_risk_cash = abs(order.executed.size) * self.dist * self.p.contract_size
                self.trades_today += 1
                self.log("FILLED " + ("LONG" if d == 1 else "SHORT") + " [" + self.entry_mode + "] price=" +
                         str(round(fill, 3)) + " lots=" + str(round(abs(order.executed.size), 4)) +
                         " SL=" + str(round(self.sl_price, 3)) + " TP=" + str(round(self.tp_price, 3)))
        elif order.status in [order.Canceled, order.Margin, order.Rejected]:
            if not is_bracket_leg:
                self.log("ORDER FAILED status=" + order.getstatusname())
        if not is_bracket_leg or order.status == order.Completed:
            if self.order is not None and order.ref == self.order.ref:
                self.order = None
        if self.pos_size() == 0 and self.order is None:
            # flat and nothing working: clear the trade plan
            self.cancel_brackets()
            self.reset_trade()

    def notify_trade(self, trade):
        if not trade.isclosed:
            return
        risk = self.entry_risk_cash
        if risk <= 0:
            return
        r = trade.pnlcomm / risk
        self.last_close_bar = len(self)
        mode = self.entry_mode if self.entry_mode in self.mode_r else "trend"
        self.recent_r.append(r)
        if len(self.recent_r) > self.p.adapt_window:
            self.recent_r.pop(0)
        self.mode_r[mode].append(r)
        if len(self.mode_r[mode]) > self.p.mode_window:
            self.mode_r[mode].pop(0)
        if r < 0:
            self.loss_streak += 1
            self.cooldown_until_bar = len(self) + self.hours_to_bars(self.p.cooldown_minutes / 60.0)
            if self.p.adapt_enabled and self.loss_streak >= self.p.pause_after_losses:
                self.pause_until_bar = len(self) + self.hours_to_bars(self.p.pause_hours)
                self.loss_streak = 0
                self.log("PAUSE after losing streak")
        else:
            self.loss_streak = 0
        if self.p.adapt_enabled and len(self.mode_r[mode]) >= self.p.mode_window and \
                sum(self.mode_r[mode]) <= self.p.mode_disable_r:
            self.mode_off_until[mode] = len(self) + self.hours_to_bars(self.p.mode_disable_hours)
            self.mode_r[mode] = []
            self.log("MODE " + mode + " switched off for a while")
        self.log("TRADE CLOSED [" + mode + "] R=" + str(round(r, 2)) + " net=" + str(round(trade.pnlcomm, 2)))

    def close_trade(self, why):
        self.log("EXIT (" + why + ")")
        self.cancel_brackets()
        self.order = self.close()

    def open_trade(self, direction, mode, dist, tp_r, mult):
        p = self.p
        if p.size_mode == "risk":
            lots = self.calc_lots(dist, mult)
            if lots <= 0:
                self.log("SKIP: risk of " + str(p.risk_pct) + "% is below the minimum lot size")
                return
        else:
            lots = None
        self.entry_dir = direction
        self.entry_mode = mode
        self.entry_price = None
        self.pending_dist = dist
        self.pending_tp_r = tp_r
        self.pending_mult = mult
        close = self.data.close[0]
        if p.use_bracket:
            stop = close - direction * dist
            limit = close + direction * tp_r * dist
            kw = {} if lots is None else {"size": lots}
            if direction == 1:
                orders = self.buy_bracket(exectype=bt.Order.Market, price=close, stopprice=stop, limitprice=limit, **kw)
            else:
                orders = self.sell_bracket(exectype=bt.Order.Market, price=close, stopprice=stop, limitprice=limit, **kw)
            self.order = orders[0]
            self.bracket_orders = [orders[1], orders[2]]
        elif lots is None:
            self.order = self.buy() if direction == 1 else self.sell()
        else:
            self.order = self.buy(size=lots) if direction == 1 else self.sell(size=lots)
        self.log("ENTER " + ("LONG" if direction == 1 else "SHORT") + " [" + mode + "] score=" + str(self.last_score) +
                 " stop dist=" + str(round(dist, 3)) + ("" if lots is None else " lots=" + str(lots)))

    def manage_open_trade(self, dt):
        """Stop, target, breakeven, trailing, time exit. Returns True if an exit was sent."""
        p = self.p
        if self.entry_dir == 0 or self.entry_price is None or self.sl_price is None:
            return False
        d = self.entry_dir
        high = self.data.high[0]
        low = self.data.low[0]
        close = self.data.close[0]
        if not p.use_bracket:
            # stop first when both are touched on the same bar (the cautious assumption)
            if (d == 1 and low <= self.sl_price) or (d == -1 and high >= self.sl_price):
                self.close_trade("BREAKEVEN/TRAIL STOP" if self.be_done else "STOP")
                return True
            if (d == 1 and high >= self.tp_price) or (d == -1 and low <= self.tp_price):
                self.close_trade("TARGET")
                return True
        if self.friday_flat_time(dt):
            self.close_trade("WEEKEND FLAT")
            return True
        if p.max_hold_hours > 0 and (len(self) - self.entry_bar) >= self.hours_to_bars(p.max_hold_hours):
            self.close_trade("MAX HOLD TIME")
            return True
        if self.check_daily_cap() and p.flatten_on_daily_cap:
            self.close_trade("DAILY LOSS CAP")
            return True
        if p.use_bracket:
            return False
        # update the stop for the NEXT bar using this bar's extremes
        if d == 1:
            self.best_price = max(self.best_price, high)
            moved = self.best_price - self.entry_price
        else:
            self.best_price = min(self.best_price, low)
            moved = self.entry_price - self.best_price
        r_now = moved / self.dist if self.dist > 0 else 0.0
        new_sl = self.sl_price
        if p.be_enabled and not self.be_done and r_now >= p.be_trigger_r:
            be = self.entry_price + d * p.be_offset_r * self.dist
            if (d == 1 and be > new_sl) or (d == -1 and be < new_sl):
                new_sl = be
            self.be_done = True
        if p.trail_enabled and r_now >= p.trail_start_r:
            trail = self.best_price - d * p.trail_atr * self.atr[0]
            if (d == 1 and trail > new_sl) or (d == -1 and trail < new_sl):
                new_sl = trail
                self.be_done = True
        if new_sl != self.sl_price:
            self.log("STOP moved " + str(round(self.sl_price, 3)) + " -> " + str(round(new_sl, 3)))
            self.sl_price = new_sl
        return False

    # -------------------------------------------------------------------- next
    def next(self):
        p = self.p
        dt = self.data.datetime.datetime(0)
        self.update_day(dt)
        if self.order is not None:
            return
        if self.pos_size() != 0:
            self.manage_open_trade(dt)
            return
        if self.entry_dir != 0:
            self.reset_trade()
        if len(self) < self.min_bars:
            return

        # ----- gates (cheap checks first) -----
        if self.check_daily_cap():
            return
        if self.trades_today >= p.max_trades_per_day:
            return
        if len(self) < self.cooldown_until_bar or len(self) < self.pause_until_bar:
            return
        if not self.session_ok(dt) or self.friday_flat_time(dt):
            return

        # ----- read the market -----
        atr = self.atr[0]
        if atr <= 0:
            return
        er = self.efficiency_ratio()
        atr_pct = self.atr_percentile()
        regime = self.classify_regime(er, atr_pct)
        self.last_regime = regime

        direction = 0
        score = 0
        mode = ""
        need = 0
        sl_atr = p.sl_atr
        tp_r = p.tp_r
        if regime == "TREND" and self.mode_allowed("trend"):
            direction, score = self.trend_signal(er)
            mode = "trend"
            need = self.current_threshold(p.base_threshold)
        elif regime == "RANGE" and p.range_mode == "MeanReversion" and self.mode_allowed("range"):
            direction, score = self.range_signal(er)
            mode = "range"
            need = self.current_threshold(p.range_threshold)
            sl_atr = p.range_sl_atr
            tp_r = p.range_tp_r
        if direction == -1 and mode == "trend":
            need += int(p.short_extra_score)
        if direction == 0 or score < need:
            return
        self.last_score = score
        self.open_trade(direction, mode, sl_atr * atr, tp_r, self.current_size_mult())

    def stop(self):
        self.log("Adaptive AI Gold bot stopped. Final portfolio value: " + str(round(self.broker.getvalue(), 2)))
