"""Live port of AdaptiveAIGoldStrategy (tradelocker-botstudio/adaptive_ai_gold_bot.py).

Same parameters, same regime / confluence / adaptive rules. Backtrader's bar counters
(cooldown_until_bar, pause_until_bar, mode_off_until, last_close_bar) are converted to
wall-clock times using the bar length (M15 => 4 bars per hour), so behaviour is the same.
Everything here is pure logic: no network calls."""
import math
import numpy as np
import indicators as ta

# Copied 1:1 from AdaptiveAIGoldStrategy.params (tests/test_params.py checks they match).
PARAMS = {
    "size_mode": "risk", "risk_pct": 1.0, "contract_size": 100.0, "min_lot": 0.01,
    "lot_step": 0.01, "max_lot": 5.0, "min_lot_fallback": False, "sizer": "FixedLotSizer",
    "sizer_lots": 0.01, "allow_long": True, "allow_short": True, "tf_minutes_override": 0,
    "warmup_bars": 260, "ema_fast": 9, "ema_mid": 21, "ema_slow": 50, "ema_trend": 200,
    "atr_len": 14, "adx_len": 14, "rsi_len": 14, "macd_fast": 12, "macd_slow": 26,
    "macd_signal": 9, "bb_len": 20, "bb_dev": 2.0, "er_len": 14, "atr_pct_lookback": 200,
    "adx_trend": 20.0, "er_trend": 0.25, "adx_range": 18.0, "er_range": 0.25,
    "dead_atr_pct": 10.0, "hot_atr_pct": 95.0, "entry_style": "Breakout", "breakout_len": 20,
    "pullback_bars": 6, "pullback_tol_atr": 0.4, "max_extension_atr": 2.5,
    "rsi_long_min": 42.0, "rsi_long_max": 68.0, "rsi_short_min": 32.0, "rsi_short_max": 58.0,
    "range_mode": "Off", "range_rsi_low": 32.0, "range_rsi_high": 68.0, "range_threshold": 4,
    "range_sl_atr": 1.2, "range_tp_r": 1.2, "htf_gate": True, "short_extra_score": 2,
    "base_threshold": 4, "adapt_enabled": True, "adapt_window": 10, "adapt_max_extra": 2,
    "adapt_decay_hours": 24, "adapt_size_cut_2": 0.5, "adapt_size_cut_3": 0.25,
    "pause_after_losses": 4, "pause_hours": 12, "mode_window": 8, "mode_disable_r": -3.0,
    "mode_disable_hours": 48, "sl_atr": 2.0, "tp_r": 3.0, "use_bracket": False,
    "be_enabled": True, "be_trigger_r": 1.0, "be_offset_r": 0.05, "trail_enabled": True,
    "trail_start_r": 1.5, "trail_atr": 2.5, "max_hold_hours": 0, "max_trades_per_day": 3,
    "daily_loss_pct": 2.0, "flatten_on_daily_cap": True, "cooldown_minutes": 60,
    "session_mode": "Off", "data_utc_offset": 0, "london_start": 7, "london_end": 16,
    "ny_start": 12, "ny_end": 21, "friday_flat_hour": 21, "verbose": False,
}


def compute_indicators(o, h, l, c, p=PARAMS):
    o, h, l, c = (np.asarray(x, dtype=float) for x in (o, h, l, c))
    pdi, mdi, adx = ta.directional(h, l, c, p["adx_len"])
    m, s = ta.macd(c, p["macd_fast"], p["macd_slow"], p["macd_signal"])
    top, mid, bot = ta.bollinger(c, p["bb_len"], p["bb_dev"])
    return {
        "open": o, "high": h, "low": l, "close": c,
        "ema_f": ta.ema(c, p["ema_fast"]), "ema_m": ta.ema(c, p["ema_mid"]),
        "ema_s": ta.ema(c, p["ema_slow"]), "ema_t": ta.ema(c, p["ema_trend"]),
        "atr": ta.atr(h, l, c, p["atr_len"]), "adx": adx, "pdi": pdi, "mdi": mdi,
        "rsi": ta.rsi(c, p["rsi_len"]), "macd": m, "macd_sig": s,
        "bb_top": top, "bb_mid": mid, "bb_bot": bot,
    }


def new_state():
    return {
        "day": None, "day_start_equity": None, "trades_today": 0, "day_blocked": False,
        "cooldown_until": 0.0, "pause_until": 0.0,
        "recent_r": [], "loss_streak": 0, "mode_r": {"trend": [], "range": []},
        "mode_off_until": {"trend": 0.0, "range": 0.0}, "last_close_time": None,
        "trade": None,  # open trade plan, see Core.on_filled
    }


class Core:
    """Evaluate one CLOSED bar at index i (default: last). Times are UTC epoch seconds."""

    def __init__(self, state=None, params=None, tf_minutes=15):
        self.p = dict(PARAMS)
        if params:
            self.p.update(params)
        self.st = state if state is not None else new_state()
        self.tf_sec = tf_minutes * 60
        self.bars_per_hour = max(1.0, 3600.0 / self.tf_sec)
        p = self.p
        self.min_bars = max(int(p["warmup_bars"]), int(p["atr_pct_lookback"]) + int(p["atr_len"]) + 5,
                            int(p["ema_trend"]) + 15)

    # ---- helpers (same maths as the Backtrader version) ----
    def hours_to_bars(self, hours):
        return int(hours * self.bars_per_hour + 0.5)

    def bars_to_sec(self, bars):
        return bars * self.tf_sec

    def round_lots(self, lots, step):
        if step <= 0:
            return lots
        return round(int(lots / step + 1e-9) * step, 8)

    def calc_lots(self, balance, dist, mult, contract_size, lot_step, min_lot, max_lot):
        p = self.p
        risk_cash = balance * p["risk_pct"] / 100.0 * mult
        lots = risk_cash / (dist * contract_size)
        lots = self.round_lots(lots, lot_step)
        if lots > max_lot:
            lots = self.round_lots(max_lot, lot_step)
        if lots < min_lot - 1e-9:
            return 0.0, risk_cash
        return lots, risk_cash

    def efficiency_ratio(self, I, i):
        n = int(self.p["er_len"])
        c = I["close"]
        net = abs(c[i] - c[i - n])
        path = 0.0
        for k in range(n):
            path += abs(c[i - k] - c[i - k - 1])
        return 0.0 if path <= 0 else net / path

    def atr_percentile(self, I, i):
        n = int(self.p["atr_pct_lookback"])
        a = I["atr"]
        cur = a[i]
        below = sum(1 for k in range(1, n + 1) if a[i - k] < cur)
        return 100.0 * below / n

    def classify_regime(self, I, i, er, atr_pct):
        p = self.p
        if atr_pct < p["dead_atr_pct"]:
            return "DEAD"
        if atr_pct > p["hot_atr_pct"]:
            return "HOT"
        adx = I["adx"][i]
        if adx >= p["adx_trend"] and er >= p["er_trend"]:
            return "TREND"
        if adx < p["adx_range"] and er < p["er_range"]:
            return "RANGE"
        return "UNCLEAR"

    def current_threshold(self, base, now):
        p, st = self.p, self.st
        if not p["adapt_enabled"]:
            return base
        extra = 0
        if st["loss_streak"] >= 2:
            extra += 1
        if st["loss_streak"] >= 4:
            extra += 1
        if len(st["recent_r"]) >= 6 and sum(st["recent_r"]) < 0:
            extra += 1
        extra = min(extra, int(p["adapt_max_extra"]))
        if p["adapt_decay_hours"] > 0:
            last = st["last_close_time"]
            quiet_bars = 10 ** 9 if last is None else int((now - last) // self.tf_sec)
            extra -= int(quiet_bars / float(self.hours_to_bars(p["adapt_decay_hours"])))
        return base + max(0, extra)

    def current_size_mult(self):
        p, st = self.p, self.st
        if not p["adapt_enabled"]:
            return 1.0
        if st["loss_streak"] >= 3:
            return p["adapt_size_cut_3"]
        if st["loss_streak"] >= 2:
            return p["adapt_size_cut_2"]
        return 1.0

    def mode_allowed(self, mode, now):
        if not self.p["adapt_enabled"]:
            return True
        return now >= self.st["mode_off_until"][mode]

    # ---- scoring ----
    def score_trend(self, I, i, d, er):
        p = self.p
        close, opn, high, low = I["close"][i], I["open"][i], I["high"][i], I["low"][i]
        rng = high - low
        ef, em, es, et = I["ema_f"], I["ema_m"], I["ema_s"], I["ema_t"]
        score = 0
        if d == 1 and ef[i] > em[i] > es[i]:
            score += 1
        elif d == -1 and ef[i] < em[i] < es[i]:
            score += 1
        slope = et[i] - et[i - 10]
        if (d == 1 and close > et[i] and slope > 0) or (d == -1 and close < et[i] and slope < 0):
            score += 1
        h0 = I["macd"][i] - I["macd_sig"][i]
        h1 = I["macd"][i - 1] - I["macd_sig"][i - 1]
        if (d == 1 and h0 > 0 and h0 > h1) or (d == -1 and h0 < 0 and h0 < h1):
            score += 1
        r0, r1 = I["rsi"][i], I["rsi"][i - 1]
        if d == 1 and p["rsi_long_min"] <= r0 <= p["rsi_long_max"] and r0 > r1:
            score += 1
        elif d == -1 and p["rsi_short_min"] <= r0 <= p["rsi_short_max"] and r0 < r1:
            score += 1
        if rng > 0:
            body = abs(close - opn)
            if d == 1 and close > opn and body >= 0.4 * rng and (close - low) >= 0.6 * rng:
                score += 1
            elif d == -1 and close < opn and body >= 0.4 * rng and (high - close) >= 0.6 * rng:
                score += 1
        adx_up = I["adx"][i] > I["adx"][i - 3]
        if d == 1 and adx_up and I["pdi"][i] > I["mdi"][i]:
            score += 1
        elif d == -1 and adx_up and I["mdi"][i] > I["pdi"][i]:
            score += 1
        if er >= p["er_trend"] + 0.1:
            score += 1
        return score

    def trend_signal(self, I, i, er):
        p = self.p
        a = I["atr"][i]
        close = I["close"][i]
        ef, em, es, et = I["ema_f"], I["ema_m"], I["ema_s"], I["ema_t"]
        if ef[i] > em[i] > es[i] and p["allow_long"]:
            d = 1
        elif ef[i] < em[i] < es[i] and p["allow_short"]:
            d = -1
        else:
            return 0, 0
        if p["htf_gate"] and ((d == 1 and close < et[i]) or (d == -1 and close > et[i])):
            return 0, 0
        style = p["entry_style"]
        if style in ("Pullback", "Both") and self.pullback_ok(I, i, d, a, close):
            return d, self.score_trend(I, i, d, er)
        if style in ("Breakout", "Both") and self.breakout_ok(I, i, d, close):
            return d, self.score_trend(I, i, d, er)
        return 0, 0

    def pullback_ok(self, I, i, d, a, close):
        p = self.p
        touched = False
        for k in range(int(p["pullback_bars"])):
            if d == 1 and I["low"][i - k] <= I["ema_m"][i - k] + p["pullback_tol_atr"] * a:
                touched = True
                break
            if d == -1 and I["high"][i - k] >= I["ema_m"][i - k] - p["pullback_tol_atr"] * a:
                touched = True
                break
        if not touched:
            return False
        if d == 1 and close <= I["ema_f"][i]:
            return False
        if d == -1 and close >= I["ema_f"][i]:
            return False
        if abs(close - I["ema_m"][i]) > p["max_extension_atr"] * a:
            return False
        return True

    def breakout_ok(self, I, i, d, close):
        n = int(self.p["breakout_len"])
        if d == 1:
            return close > max(I["high"][i - n:i])
        return close < min(I["low"][i - n:i])

    def range_signal(self, I, i, er):
        p = self.p
        a = I["atr"][i]
        close, opn, high, low = I["close"][i], I["open"][i], I["high"][i], I["low"][i]
        rng = high - low
        bot, top, mid = I["bb_bot"][i], I["bb_top"][i], I["bb_mid"][i]
        d = 0
        if p["allow_long"] and I["low"][i - 1] <= I["bb_bot"][i - 1] and close > bot and close > opn:
            d = 1
        elif p["allow_short"] and I["high"][i - 1] >= I["bb_top"][i - 1] and close < top and close < opn:
            d = -1
        if d == 0:
            return 0, 0
        score = 1
        r0, r1 = I["rsi"][i], I["rsi"][i - 1]
        rmin, rmax = min(r1, I["rsi"][i - 2]), max(r1, I["rsi"][i - 2])
        if d == 1 and rmin <= p["range_rsi_low"] and r0 > r1:
            score += 1
        elif d == -1 and rmax >= p["range_rsi_high"] and r0 < r1:
            score += 1
        if rng > 0:
            if d == 1 and (min(close, opn) - low) >= 0.3 * rng:
                score += 1
            elif d == -1 and (high - max(close, opn)) >= 0.3 * rng:
                score += 1
        if I["adx"][i] <= I["adx"][i - 3]:
            score += 1
        room = (mid - close) if d == 1 else (close - mid)
        if room >= 1.0 * a:
            score += 1
        return d, score

    # ---- gates ----
    def update_day(self, bar_dt, equity):
        d = bar_dt.date().isoformat()
        if d != self.st["day"]:
            self.st["day"] = d
            self.st["day_start_equity"] = equity
            self.st["trades_today"] = 0
            self.st["day_blocked"] = False
            return True
        return False

    def session_ok(self, dt):
        p = self.p
        mode = p["session_mode"]
        if mode == "Off":
            return True
        h = (dt.hour - int(p["data_utc_offset"])) % 24
        in_london = p["london_start"] <= h < p["london_end"]
        in_ny = p["ny_start"] <= h < p["ny_end"]
        if mode == "London":
            return in_london
        if mode == "NewYork":
            return in_ny
        return in_london or in_ny

    def friday_flat_time(self, dt):
        p = self.p
        if p["friday_flat_hour"] >= 24:
            return False
        shifted = dt.hour - int(p["data_utc_offset"])
        wd = dt.weekday()
        if shifted >= 24:
            wd = (wd + 1) % 7
        elif shifted < 0:
            wd = (wd - 1) % 7
        return wd == 4 and (shifted % 24) >= p["friday_flat_hour"]

    def check_daily_cap(self, equity):
        st, p = self.st, self.p
        if st["day_blocked"]:
            return True, None
        if p["daily_loss_pct"] <= 0 or not st["day_start_equity"]:
            return False, None
        loss_pct = (st["day_start_equity"] - equity) / st["day_start_equity"] * 100.0
        if loss_pct >= p["daily_loss_pct"]:
            st["day_blocked"] = True
            return True, loss_pct
        return False, loss_pct

    # ---- main entry evaluation (flat) ----
    def evaluate_entry(self, I, i, bar_dt, now, equity):
        """Returns a decision dict. action 'enter' or 'none' with a reason."""
        p, st = self.p, self.st
        out = {"action": "none", "reason": "", "regime": None, "score": None, "need": None,
               "direction": 0, "mode": ""}
        if i + 1 < self.min_bars:
            out["reason"] = "warmup (%d/%d bars)" % (i + 1, self.min_bars)
            return out
        # market reading first so the status always shows regime/score
        a = I["atr"][i]
        er = self.efficiency_ratio(I, i)
        atr_pct = self.atr_percentile(I, i)
        regime = self.classify_regime(I, i, er, atr_pct) if a > 0 else "NO_ATR"
        out.update(regime=regime, er=round(er, 3), atr_pct=round(atr_pct, 1),
                   adx=round(float(I["adx"][i]), 2), atr=round(float(a), 3))
        direction, score, mode, need = 0, 0, "", 0
        sl_atr, tp_r = p["sl_atr"], p["tp_r"]
        if regime == "TREND" and self.mode_allowed("trend", now):
            direction, score = self.trend_signal(I, i, er)
            mode = "trend"
            need = self.current_threshold(p["base_threshold"], now)
        elif regime == "RANGE" and p["range_mode"] == "MeanReversion" and self.mode_allowed("range", now):
            direction, score = self.range_signal(I, i, er)
            mode = "range"
            need = self.current_threshold(p["range_threshold"], now)
            sl_atr, tp_r = p["range_sl_atr"], p["range_tp_r"]
        if direction == -1 and mode == "trend":
            need += int(p["short_extra_score"])
        out.update(direction=direction, score=score, need=need, mode=mode)
        # gates in the same order as the Backtrader next()
        capped, _ = self.check_daily_cap(equity)
        if capped:
            out["reason"] = "daily loss cap reached"
            return out
        if st["trades_today"] >= p["max_trades_per_day"]:
            out["reason"] = "max trades per day reached"
            return out
        if now < st["cooldown_until"]:
            out["reason"] = "cooldown after loss"
            return out
        if now < st["pause_until"]:
            out["reason"] = "paused after losing streak"
            return out
        if not self.session_ok(bar_dt) or self.friday_flat_time(bar_dt):
            out["reason"] = "outside session / Friday flat"
            return out
        if a <= 0 or math.isnan(a):
            out["reason"] = "ATR not ready"
            return out
        if direction == 0:
            out["reason"] = "no setup in regime " + regime
            return out
        if score < need:
            out["reason"] = "score %d below needed %d" % (score, need)
            return out
        out.update(action="enter", reason="signal", dist=float(sl_atr * a), tp_r=float(tp_r),
                   mult=self.current_size_mult())
        return out

    # ---- open trade management ----
    def manage(self, I, i, bar_dt, equity):
        """Called once per closed bar while the bot's position is open.
        Returns ('close', why) or ('move_sl', new_sl) or (None, None)."""
        p, t = self.p, self.st["trade"]
        if not t or t.get("entry_price") is None:
            return None, None
        if self.friday_flat_time(bar_dt):
            return "close", "WEEKEND FLAT"
        if p["max_hold_hours"] > 0 and (bar_dt.timestamp() - t["entry_time"]) >= \
                self.bars_to_sec(self.hours_to_bars(p["max_hold_hours"])):
            return "close", "MAX HOLD TIME"
        capped, _ = self.check_daily_cap(equity)
        if capped and p["flatten_on_daily_cap"]:
            return "close", "DAILY LOSS CAP"
        d = t["dir"]
        if d == 1:
            t["best_price"] = max(t["best_price"], float(I["high"][i]))
            moved = t["best_price"] - t["entry_price"]
        else:
            t["best_price"] = min(t["best_price"], float(I["low"][i]))
            moved = t["entry_price"] - t["best_price"]
        r_now = moved / t["dist"] if t["dist"] > 0 else 0.0
        new_sl = t["sl_price"]
        if p["be_enabled"] and not t["be_done"] and r_now >= p["be_trigger_r"]:
            be = t["entry_price"] + d * p["be_offset_r"] * t["dist"]
            if (d == 1 and be > new_sl) or (d == -1 and be < new_sl):
                new_sl = be
            t["be_done"] = True
        if p["trail_enabled"] and r_now >= p["trail_start_r"]:
            trail = t["best_price"] - d * p["trail_atr"] * float(I["atr"][i])
            if (d == 1 and trail > new_sl) or (d == -1 and trail < new_sl):
                new_sl = trail
                t["be_done"] = True
        if new_sl != t["sl_price"]:
            return "move_sl", new_sl
        return None, None

    def on_filled(self, direction, mode, fill, dist, tp_r, lots, mult, contract_size, now,
                  position_id, balance_before):
        t = {
            "dir": direction, "mode": mode, "entry_price": fill, "dist": dist, "tp_r": tp_r,
            "sl_price": fill - direction * dist, "tp_price": fill + direction * tp_r * dist,
            "best_price": fill, "be_done": False, "size_mult": mult, "lots": lots,
            "risk_cash": abs(lots) * dist * contract_size, "entry_time": now,
            "position_id": position_id, "balance_before": balance_before,
        }
        self.st["trade"] = t
        self.st["trades_today"] += 1
        return t

    def on_closed(self, pnl, now):
        """notify_trade equivalent. pnl = realised net P/L of the closed trade."""
        p, st = self.p, self.st
        t = st["trade"] or {}
        st["trade"] = None
        risk = t.get("risk_cash", 0.0)
        if risk <= 0:
            return None
        r = pnl / risk
        st["last_close_time"] = now
        mode = t.get("mode") if t.get("mode") in st["mode_r"] else "trend"
        st["recent_r"].append(r)
        if len(st["recent_r"]) > p["adapt_window"]:
            st["recent_r"].pop(0)
        st["mode_r"][mode].append(r)
        if len(st["mode_r"][mode]) > p["mode_window"]:
            st["mode_r"][mode].pop(0)
        notes = []
        if r < 0:
            st["loss_streak"] += 1
            st["cooldown_until"] = now + self.bars_to_sec(self.hours_to_bars(p["cooldown_minutes"] / 60.0))
            if p["adapt_enabled"] and st["loss_streak"] >= p["pause_after_losses"]:
                st["pause_until"] = now + self.bars_to_sec(self.hours_to_bars(p["pause_hours"]))
                st["loss_streak"] = 0
                notes.append("PAUSE after losing streak")
        else:
            st["loss_streak"] = 0
        if p["adapt_enabled"] and len(st["mode_r"][mode]) >= p["mode_window"] and \
                sum(st["mode_r"][mode]) <= p["mode_disable_r"]:
            st["mode_off_until"][mode] = now + self.bars_to_sec(self.hours_to_bars(p["mode_disable_hours"]))
            st["mode_r"][mode] = []
            notes.append("MODE %s switched off" % mode)
        return {"r": r, "mode": mode, "notes": notes}
