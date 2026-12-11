import backtrader as bt
import math

# =====================================================================================
#  NEXUS-STYLE STRUCTURE BOT  -  for TradeLocker Bot Studio (Python + Backtrader)
#  Original code. It is NOT the creator's "Nexus 20 ProFound Ultimate" indicator and does
#  not contain its code. It is an honest rebuild of the parts that are visible in the
#  TikTok videos: market structure (HH/HL/LH/LL, BOS, CHoCH), premium/discount zones,
#  a dotted ATR trailing line, "Close Through" confirmation, a stop beyond structure,
#  and a target of about 2R.
#
#  HOW IT TRADES (every decision is made on a CLOSED bar; orders fill at the next open)
#    1) Swing highs/lows = pivot points (pivot_len bars on each side). Each swing is
#       labelled HH / LH / HL / LL.
#    2) Structure break = a CLOSE through the last swing high (bullish) or swing low
#       (bearish). A break in the same direction as the current structure = BOS
#       (continuation). A break against it = CHoCH (change of character).
#    3) Entry modes:
#         "break"  : enter on the break bar close (the videos' "Instant Break").
#         "retest" : after a break, wait for price to come back to the broken level and
#                    close back on the break side, within retest_bars (the narration:
#                    "wait for retest ... enter"). A close back through the level by more
#                    than retest_fail_atr x ATR cancels the setup.
#    4) Which breaks: "bos", "choch" or "both".
#    5) Filters (each can be switched off):
#         trend_filter : only longs above EMA(ema_len), shorts below it
#                        (stands in for the "HTF Room / SMC Structure" bias)
#         pd_filter    : longs only in DISCOUNT (lower half of the swing range),
#                        shorts only in PREMIUM (upper half)
#         trail_filter : longs only when the ATR trailing line is bullish, shorts bearish
#         volume_filter: skip when volume < min_rvol x its average (needs real volume)
#         session      : only enter between session_start and session_end (data clock)
#    6) Stop: beyond the opposite swing (+ sl_buffer_atr x ATR), kept between
#       min_sl_atr and max_sl_atr x ATR. Target: tp_r x the stop distance (default 2R).
#    7) Size: risk_pct of equity if the stop is hit (default 1%).
#    8) Safety: one trade at a time, max_trades_per_day, daily_loss_pct (stop for the day
#       and optionally flatten), cooldown after a loss, optional breakeven / trailing.
#    9) Optional exit on an opposite structure break.
#
#  HONEST NOTES
#    Backtests are history only. No profit or win rate is promised. Spread, slippage,
#    swaps and real fills are not the same as a backtest. Not financial advice.
# =====================================================================================


class NexusStructureStrategy(bt.Strategy):
    params = {
        # ----- Position sizing -----
        "size_mode": "risk",        # "risk" = risk_pct of equity per trade, "sizer" = Studio bot sizer
        "risk_pct": 1.0,            # % of equity risked if the stop is hit
        "contract_size": 100.0,     # units per 1.00 lot (XAUUSD usually 100 oz). CHECK YOUR SYMBOL.
        "min_lot": 0.01,
        "lot_step": 0.01,
        "max_lot": 5.0,
        "min_lot_fallback": False,  # True = trade min_lot even if it risks more than risk_pct
        # ----- TradeLocker Studio sizer (used when size_mode = "sizer") -----
        "sizer": "FixedLotSizer",
        "sizer_lots": 0.01,
        # ----- Structure -----
        "pivot_len": 3,             # bars each side for a swing high/low
        "confirm_mode": "close",    # "close" = Close Through (videos), "wick" = high/low through
        "entry_mode": "retest",     # "break" (Instant Break) or "retest"
        "trade_breaks": "both",     # "bos", "choch" or "both"
        "retest_bars": 12,          # retest must happen within this many bars after the break
        "retest_tol_atr": 0.25,     # how close to the broken level counts as a retest (x ATR)
        "retest_fail_atr": 0.5,     # close back through the level by this much (x ATR) cancels it
        "allow_long": True,
        "allow_short": True,
        # ----- Filters -----
        "trend_filter": True,
        "ema_len": 200,
        "pd_filter": False,
        "pd_lookback": 50,          # swing range for premium/discount = highest/lowest of N bars
        "trail_filter": False,
        "trail_atr_len": 14,
        "trail_mult": 2.5,
        "volume_filter": False,
        "vol_len": 20,
        "min_rvol": 1.0,
        "use_session": False,
        "session_start": 7,         # hour, data clock (see session_utc_offset)
        "session_end": 17,
        "session_utc_offset": 0,    # hours to add to the data clock to get the session clock
        # ----- Stop and target -----
        "atr_len": 14,
        "sl_buffer_atr": 0.2,
        "min_sl_atr": 0.8,
        "max_sl_atr": 3.0,
        "tp_r": 2.0,
        "be_enabled": False,        # move stop to entry once price reaches be_trigger_r
        "be_trigger_r": 1.0,
        "trail_exit": False,        # trail the stop behind the ATR trailing line after +1R
        "max_hold_bars": 0,         # 0 = off
        "exit_on_opposite": False,  # close the trade on an opposite structure break
        # ----- Safety -----
        "max_trades_per_day": 3,
        "daily_loss_pct": 2.0,      # stop trading for the day if equity falls this % from day start
        "flatten_on_daily_cap": True,
        "cooldown_bars": 0,         # bars to wait after a losing trade
        "day_utc_offset": 0,        # hours to add to data clock to get the "day" clock
        "warmup_bars": 220,
        "verbose": False,
    }

    # ------------------------------------------------------------------ setup
    def __init__(self):
        p = self.p
        self.atr = bt.indicators.ATR(self.data, period=p.atr_len)
        self.ema = bt.indicators.EMA(self.data.close, period=p.ema_len)
        self.vol_avg = bt.indicators.SMA(self.data.volume, period=p.vol_len)

        # structure state
        self.last_sh = None
        self.last_sl = None
        self.prev_sh = None
        self.prev_sl = None
        self.sh_broken = True
        self.sl_broken = True
        self.structure = 0          # 1 bullish, -1 bearish
        self.last_label_h = ""
        self.last_label_l = ""

        # ATR trailing line state
        self.trail_dir = 0
        self.trail_up = None
        self.trail_dn = None

        # pending retest setup
        self.pending_dir = 0
        self.pending_level = None
        self.pending_bar = 0
        self.pending_swing = None

        # trade state
        self.order = None
        self.exit_order = None
        self.entry_dir = 0
        self.entry_price = None
        self.sl_price = None
        self.tp_price = None
        self.dist = 0.0
        self.pending_dist = 0.0
        self.entry_bar = 0
        self.be_done = False
        self.last_exit_bar = -10**9
        self.last_trade_won = True

        # day state
        self.day = None
        self.day_start_equity = None
        self.trades_today = 0
        self.day_blocked = False

    def log(self, txt):
        if self.p.verbose:
            print(self.data.datetime.datetime(0).isoformat() + "  " + txt)

    def pos_size(self):
        s = self.position.size
        return 0.0 if abs(s) < 1e-9 else s

    def round_lots(self, lots):
        step = self.p.lot_step
        if step <= 0:
            return lots
        return round(math.floor(lots / step + 1e-9) * step, 8)

    def calc_lots(self, dist):
        p = self.p
        if dist <= 0:
            return 0.0
        equity = self.broker.getvalue()
        lots = equity * p.risk_pct / 100.0 / (dist * p.contract_size)
        lots = self.round_lots(lots)
        lots = min(lots, p.max_lot)
        if lots < p.min_lot:
            return p.min_lot if p.min_lot_fallback else 0.0
        return lots

    # ------------------------------------------------------------- day / safety
    def shifted(self, dt, hours):
        import datetime as _dt
        return dt + _dt.timedelta(hours=hours)

    def update_day(self, dt):
        d = self.shifted(dt, self.p.day_utc_offset).date()
        if d != self.day:
            self.day = d
            self.day_start_equity = self.broker.getvalue()
            self.trades_today = 0
            self.day_blocked = False

    def check_daily_cap(self):
        if self.day_blocked:
            return True
        if self.p.daily_loss_pct <= 0 or not self.day_start_equity:
            return False
        eq = self.broker.getvalue()
        loss_pct = (self.day_start_equity - eq) / self.day_start_equity * 100.0
        if loss_pct >= self.p.daily_loss_pct:
            self.day_blocked = True
            self.log("DAILY LOSS LIMIT hit: %.2f%% - no new trades today" % loss_pct)
            return True
        return False

    def session_ok(self, dt):
        if not self.p.use_session:
            return True
        h = self.shifted(dt, self.p.session_utc_offset).hour
        s, e = self.p.session_start, self.p.session_end
        if s <= e:
            return s <= h < e
        return h >= s or h < e

    # -------------------------------------------------------------- structure
    def update_pivots(self):
        n = int(self.p.pivot_len)
        if len(self) < 2 * n + 1:
            return
        h = self.data.high
        l = self.data.low
        cand_h = h[-n]
        is_ph = all(cand_h > h[-n - k] for k in range(1, n + 1)) and all(cand_h >= h[-n + k] for k in range(1, n + 1))
        if is_ph:
            self.prev_sh = self.last_sh
            self.last_sh = cand_h
            self.sh_broken = False
            if self.prev_sh is not None:
                self.last_label_h = "HH" if cand_h > self.prev_sh else "LH"
        cand_l = l[-n]
        is_pl = all(cand_l < l[-n - k] for k in range(1, n + 1)) and all(cand_l <= l[-n + k] for k in range(1, n + 1))
        if is_pl:
            self.prev_sl = self.last_sl
            self.last_sl = cand_l
            self.sl_broken = False
            if self.prev_sl is not None:
                self.last_label_l = "HL" if cand_l > self.prev_sl else "LL"

    def detect_break(self):
        """Returns (direction, kind) where kind is 'BOS' or 'CHoCH', or (0, '')."""
        c = self.data.close[0]
        up_val = c if self.p.confirm_mode == "close" else self.data.high[0]
        dn_val = c if self.p.confirm_mode == "close" else self.data.low[0]
        if self.last_sh is not None and not self.sh_broken and up_val > self.last_sh:
            self.sh_broken = True
            kind = "CHoCH" if self.structure == -1 else "BOS"
            self.structure = 1
            return 1, kind
        if self.last_sl is not None and not self.sl_broken and dn_val < self.last_sl:
            self.sl_broken = True
            kind = "CHoCH" if self.structure == 1 else "BOS"
            self.structure = -1
            return -1, kind
        return 0, ""

    def update_trail(self):
        n = int(self.p.trail_atr_len)
        if len(self) < n + 2:
            return
        atr = self.atr[0]
        hl2 = (self.data.high[0] + self.data.low[0]) / 2.0
        up = hl2 - self.p.trail_mult * atr
        dn = hl2 + self.p.trail_mult * atr
        c1 = self.data.close[-1]
        if self.trail_up is None:
            self.trail_up, self.trail_dn, self.trail_dir = up, dn, 1
            return
        self.trail_up = max(up, self.trail_up) if c1 > self.trail_up else up
        self.trail_dn = min(dn, self.trail_dn) if c1 < self.trail_dn else dn
        c = self.data.close[0]
        if self.trail_dir == -1 and c > self.trail_dn:
            self.trail_dir = 1
        elif self.trail_dir == 1 and c < self.trail_up:
            self.trail_dir = -1

    # ---------------------------------------------------------------- filters
    def filters_ok(self, d, dt):
        p = self.p
        c = self.data.close[0]
        if d == 1 and not p.allow_long:
            return False
        if d == -1 and not p.allow_short:
            return False
        if p.trend_filter:
            if d == 1 and c <= self.ema[0]:
                return False
            if d == -1 and c >= self.ema[0]:
                return False
        if p.pd_filter:
            n = int(p.pd_lookback)
            hi = max(self.data.high[-i] for i in range(n))
            lo = min(self.data.low[-i] for i in range(n))
            mid = (hi + lo) / 2.0
            if d == 1 and c > mid:
                return False
            if d == -1 and c < mid:
                return False
        if p.trail_filter and self.trail_dir != 0 and self.trail_dir != d:
            return False
        if p.volume_filter:
            avg = self.vol_avg[0]
            if avg > 0 and self.data.volume[0] < p.min_rvol * avg:
                return False
        if not self.session_ok(dt):
            return False
        return True

    def break_allowed(self, kind):
        tb = self.p.trade_breaks
        return tb == "both" or (tb == "bos" and kind == "BOS") or (tb == "choch" and kind == "CHoCH")

    # -------------------------------------------------------------- orders
    def notify_order(self, order):
        if order.status in [order.Submitted, order.Accepted]:
            return
        if order.status == order.Completed:
            if self.pos_size() != 0 and self.entry_dir != 0 and self.entry_price is None:
                fill = order.executed.price
                d = self.entry_dir
                self.entry_price = fill
                self.entry_bar = len(self)
                self.dist = self.pending_dist
                self.sl_price = fill - d * self.dist
                self.tp_price = fill + d * self.p.tp_r * self.dist
                self.be_done = False
                self.log("FILLED %s price=%.3f size=%s SL=%.3f TP=%.3f" % (
                    "LONG" if d == 1 else "SHORT", fill, abs(order.executed.size), self.sl_price, self.tp_price))
        elif order.status in [order.Canceled, order.Margin, order.Rejected]:
            self.log("ORDER FAILED status=" + order.getstatusname())
            if self.order is not None and order.ref == self.order.ref and self.pos_size() == 0:
                self.trades_today = max(0, self.trades_today - 1)
                self.entry_dir = 0
        if self.order is not None and order.ref == self.order.ref:
            self.order = None
        if self.exit_order is not None and order.ref == self.exit_order.ref:
            self.exit_order = None

    def notify_trade(self, trade):
        if not trade.isclosed:
            return
        self.last_exit_bar = len(self)
        self.last_trade_won = trade.pnlcomm > 0
        self.log("TRADE CLOSED net=%.2f" % trade.pnlcomm)
        self.entry_dir = 0
        self.entry_price = None
        self.sl_price = None
        self.tp_price = None

    def close_trade(self, why):
        if self.exit_order is None and self.pos_size() != 0:
            self.log("EXIT (" + why + ")")
            self.exit_order = self.close()

    def open_trade(self, d, dist, why):
        if self.p.size_mode == "risk":
            lots = self.calc_lots(dist)
            if lots <= 0:
                self.log("SKIP: %.2f%% risk is below the minimum lot" % self.p.risk_pct)
                return
            size = lots
        else:
            size = None
        self.entry_dir = d
        self.entry_price = None
        self.pending_dist = dist
        if size is None:
            self.order = self.buy() if d == 1 else self.sell()
        else:
            self.order = self.buy(size=size) if d == 1 else self.sell(size=size)
        self.trades_today += 1
        self.log("ENTER %s (%s) stop dist=%.3f%s" % ("LONG" if d == 1 else "SHORT", why, dist,
                                                   "" if size is None else " lots=%.2f" % size))

    def stop_distance(self, d, atr):
        p = self.p
        c = self.data.close[0]
        if d == 1:
            ref = self.last_sl if self.last_sl is not None else c - 1.5 * atr
            dist = c - (ref - p.sl_buffer_atr * atr)
        else:
            ref = self.last_sh if self.last_sh is not None else c + 1.5 * atr
            dist = (ref + p.sl_buffer_atr * atr) - c
        dist = max(dist, p.min_sl_atr * atr)
        dist = min(dist, p.max_sl_atr * atr)
        return dist

    # --------------------------------------------------------- manage trade
    def manage_open_trade(self, brk_dir):
        p = self.p
        if self.entry_dir == 0 or self.entry_price is None or self.sl_price is None:
            return
        d = self.entry_dir
        hi, lo, c = self.data.high[0], self.data.low[0], self.data.close[0]
        # stop first if both stop and target are touched in the same bar (cautious)
        if (d == 1 and lo <= self.sl_price) or (d == -1 and hi >= self.sl_price):
            self.close_trade("STOP")
            return
        if (d == 1 and hi >= self.tp_price) or (d == -1 and lo <= self.tp_price):
            self.close_trade("TARGET")
            return
        if p.max_hold_bars > 0 and len(self) - self.entry_bar >= p.max_hold_bars:
            self.close_trade("MAX HOLD")
            return
        if p.exit_on_opposite and brk_dir == -d:
            self.close_trade("OPPOSITE BREAK")
            return
        if self.check_daily_cap() and p.flatten_on_daily_cap:
            self.close_trade("DAILY LOSS LIMIT")
            return
        # adjust stop for the NEXT bar
        atr = self.atr[0]
        new_sl = self.sl_price
        best = hi if d == 1 else lo
        r_now = (best - self.entry_price) * d / self.dist if self.dist > 0 else 0.0
        if p.be_enabled and not self.be_done and r_now >= p.be_trigger_r:
            new_sl = self.entry_price
            self.be_done = True
        if p.trail_exit and r_now >= 1.0 and self.trail_dir == d:
            tl = self.trail_up if d == 1 else self.trail_dn
            if tl is not None and (tl - new_sl) * d > 0:
                new_sl = tl
        if (new_sl - self.sl_price) * d > 0:
            self.log("STOP moved %.3f -> %.3f" % (self.sl_price, new_sl))
            self.sl_price = new_sl

    # ------------------------------------------------------------------- next
    def next(self):
        p = self.p
        dt = self.data.datetime.datetime(0)
        self.update_day(dt)
        self.update_pivots()
        self.update_trail()
        brk_dir, brk_kind = self.detect_break()
        atr = self.atr[0]

        if self.order is not None or self.exit_order is not None:
            return

        if self.pos_size() != 0:
            self.manage_open_trade(brk_dir)
            if brk_dir != 0:
                self.pending_dir = 0
            return

        if len(self) < p.warmup_bars or atr <= 0:
            return

        # ----- build / update setups from structure breaks -----
        signal = 0
        why = ""
        if brk_dir != 0 and self.break_allowed(brk_kind):
            if p.entry_mode == "break":
                signal, why = brk_dir, brk_kind + " break"
            else:
                self.pending_dir = brk_dir
                self.pending_level = self.last_sh if brk_dir == 1 else self.last_sl
                self.pending_bar = len(self)
                self.pending_swing = brk_kind
        elif brk_dir != 0:
            self.pending_dir = 0

        # ----- retest check -----
        if p.entry_mode == "retest" and self.pending_dir != 0 and signal == 0:
            d = self.pending_dir
            lvl = self.pending_level
            c, hi, lo = self.data.close[0], self.data.high[0], self.data.low[0]
            age = len(self) - self.pending_bar
            if age > p.retest_bars:
                self.pending_dir = 0
            elif age >= 1 and lvl is not None:
                failed = (c - lvl) * d < -p.retest_fail_atr * atr
                if failed:
                    self.pending_dir = 0
                else:
                    touched = (lo <= lvl + p.retest_tol_atr * atr) if d == 1 else (hi >= lvl - p.retest_tol_atr * atr)
                    held = (c > lvl) if d == 1 else (c < lvl)
                    if touched and held:
                        signal, why = d, (self.pending_swing or "") + " retest"
                        self.pending_dir = 0

        if signal == 0:
            return

        # ----- gates -----
        if self.check_daily_cap():
            return
        if self.trades_today >= p.max_trades_per_day:
            return
        if not self.last_trade_won and p.cooldown_bars > 0 and len(self) - self.last_exit_bar < p.cooldown_bars:
            return
        if not self.filters_ok(signal, dt):
            return
        self.open_trade(signal, self.stop_distance(signal, atr), why)
