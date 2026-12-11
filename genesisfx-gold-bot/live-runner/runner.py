#!/usr/bin/env python3
"""Adaptive AI Gold bot - live runner for TradeLocker (DEMO by default).

Usage:  python runner.py [--dry-run] [--once]                (demo, config_demo.json)
Live is DISABLED. It needs config_live.json enabled=true AND --mode live --config config_live.json
--i-confirm-live AND env LIVE_ENABLED=1.  Kill switch: touch STOP (or ./stop.sh).
Exit codes: 0 = clean stop, 3 = fatal (do not restart), other = crash (supervisor restarts with backoff)."""
import argparse, datetime as dt, json, logging, math, os, sys, time, traceback
from logging.handlers import RotatingFileHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import strategy_core as sc
from tlapi import TLClient, TLFatal, TLError, DEMO_BASE, LIVE_BASE, jwt_claims_safe

STOP_FILE = os.path.join(HERE, os.environ.get("TL_STOP_NAME", "STOP"))
LOG_DIR = os.path.join(HERE, os.environ.get("TL_LOG_SUBDIR", "logs"))
EXIT_FATAL = 3

log = logging.getLogger("runner")
dlog = logging.getLogger("decisions")


def setup_logging():
    os.makedirs(LOG_DIR, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(os.path.join(LOG_DIR, "runner.log"), maxBytes=5_000_000, backupCount=10)
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers = [fh, sh]
    dh = RotatingFileHandler(os.path.join(LOG_DIR, "decisions.jsonl"), maxBytes=5_000_000, backupCount=10)
    dh.setFormatter(logging.Formatter("%(message)s"))
    dlog.handlers = [dh]
    dlog.propagate = False
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def decision(kind, **kw):
    rec = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "kind": kind}
    rec.update(kw)
    dlog.info(json.dumps(rec, default=str))
    log.info("%s %s", kind, json.dumps(kw, default=str))


def atomic_write(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=2, default=str)
    os.replace(tmp, path)


def utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc)


# ------------------------------------------------------------------ safety gates
def load_and_check_config(args):
    path = os.path.abspath(args.config or os.path.join(HERE, "config_demo.json"))
    with open(path) as f:
        cfg = json.load(f)
    if args.mode == "demo":
        if cfg.get("mode") != "demo" or cfg.get("base_url", "").rstrip("/") != DEMO_BASE:
            raise TLFatal("demo mode requires a demo config with base_url %s (got %s)" % (DEMO_BASE, cfg.get("base_url")))
        cfg["_allowed_base"] = DEMO_BASE
    elif args.mode == "live":
        problems = []
        if os.path.basename(path) != "config_live.json":
            problems.append("config must be config_live.json")
        if cfg.get("mode") != "live" or cfg.get("enabled") is not True:
            problems.append("config_live.json has enabled=false")
        if not args.i_confirm_live:
            problems.append("missing --i-confirm-live")
        if os.environ.get("LIVE_ENABLED") != "1":
            problems.append("env LIVE_ENABLED!=1")
        if cfg.get("base_url", "").rstrip("/") != LIVE_BASE:
            problems.append("base_url must be %s" % LIVE_BASE)
        if problems:
            raise TLFatal("LIVE trading is locked: " + "; ".join(problems))
        cfg["_allowed_base"] = LIVE_BASE
    else:
        raise TLFatal("unknown mode")
    cfg["_path"] = path
    return cfg


def select_account(client, cfg):
    accts = client.all_accounts()
    summary = [{"id": a.get("id"), "accNum": a.get("accNum"), "name": a.get("name"), "currency": a.get("currency"),
                "balance": a.get("accountBalance"), "status": a.get("status")} for a in accts]
    log.info("accounts visible on %s: %s", cfg["base_url"], json.dumps(summary))
    pref = str(cfg["account_id_prefix"])
    forbidden = [str(x) for x in cfg.get("forbidden_account_prefixes", [])]
    exact = cfg.get("account_match", "prefix") == "exact"
    match = [a for a in accts if (str(a.get("id")) == pref if exact else str(a.get("id")).startswith(pref))]
    match = [a for a in match if not any(str(a.get("id")).startswith(fp) for fp in forbidden)]
    if len(match) != 1:
        raise TLFatal("expected exactly one account with id " + ("equal to" if exact else "starting with") + " %s, found %d: %s" % (pref, len(match), summary))
    a = match[0]
    client.account_id = int(a["id"])
    client.acc_num = int(a["accNum"])
    return a, summary


def find_instrument(client, cfg):
    insts = client.instruments()
    cands = [s.upper() for s in cfg["symbol_candidates"]]
    exact = [x for x in insts if str(x.get("name", "")).upper() in cands]
    if not exact:
        exact = [x for x in insts if str(x.get("name", "")).upper().startswith("XAUUSD")]
    if len(exact) != 1:
        names = sorted({x.get("name") for x in insts if "XAU" in str(x.get("name", "")).upper() or "GOLD" in str(x.get("name", "")).upper()})
        raise TLFatal("could not pick a single XAUUSD instrument; gold-like names: %s" % names)
    x = exact[0]
    routes = x.get("routes", [])
    info = [r["id"] for r in routes if r.get("type") == "INFO"]
    trade = [r["id"] for r in routes if r.get("type") == "TRADE"]
    if not info or not trade:
        raise TLFatal("instrument %s missing routes: %s" % (x.get("name"), routes))
    return x, info[0], trade[0]


def first_num(d, keys, default=None):
    for k in keys:
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
        if isinstance(v, str):
            try:
                return float(v)
            except ValueError:
                pass
    return default


def parse_details(det):
    lot_size = first_num(det, ["lotSize", "contractSize"], None)
    lot_step = first_num(det, ["lotStep", "qtyStep"], None)
    min_lot = first_num(det, ["minOrderSize", "minLot", "minQty"], None)
    max_lot = first_num(det, ["maxOrderSize", "maxLot", "maxQty"], None)
    tick = None
    ts = det.get("tickSize")
    if isinstance(ts, list) and ts:
        tick = first_num(ts[0], ["tickSize"], None)
    elif isinstance(ts, (int, float, str)):
        tick = first_num(det, ["tickSize"], None)
    warn = []
    if lot_size is None:
        lot_size = 100.0; warn.append("lotSize missing -> assumed 100")
    if lot_step is None:
        lot_step = 0.01; warn.append("lotStep missing -> assumed 0.01")
    if min_lot is None:
        min_lot = 0.01; warn.append("min lot missing -> assumed 0.01")
    if tick is None:
        tick = 0.01; warn.append("tickSize missing -> assumed 0.01")
    return {"contract_size": lot_size, "lot_step": lot_step, "min_lot": max(min_lot, 0.01),
            "max_lot": max_lot, "tick": tick, "warnings": warn}


# ------------------------------------------------------------------ the bot
class Bot:
    def __init__(self, args, cfg):
        self.args, self.cfg = args, cfg
        self.dry = args.dry_run
        self.tf = int(cfg["tf_minutes"])
        self.tf_sec = self.tf * 60
        self.state_path = os.path.join(HERE, cfg["state_file"])
        self.status_path = os.path.join(HERE, cfg["status_file"])
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        email = os.environ.get("TL_EMAIL", "").strip()  # login email comes only from the environment
        pw = os.environ.get("TL_PASSWORD", "")
        if not email or not pw:
            raise TLFatal("TL_EMAIL and TL_PASSWORD env vars are required")
        self.client = TLClient(cfg["base_url"], email, pw, cfg["server"], cfg["_allowed_base"])
        self.core = None
        self.last_bar_t = None       # open time (s) of the last processed closed bar
        self.last_hist_fetch = 0.0
        self.last_pos_check = 0.0
        self.status = {}
        self.pos_cols = None
        self.acct_cols = None

    # ---------- setup ----------
    def setup(self):
        self.client.login()
        log.info("token claims (non-secret): %s", jwt_claims_safe(self.client.access))
        acct, summary = select_account(self.client, self.cfg)
        self.account = {"id": acct["id"], "accNum": acct["accNum"], "name": acct.get("name"),
                        "currency": acct.get("currency"), "balance": acct.get("accountBalance")}
        log.info("SELECTED %s account: %s", self.cfg["mode"].upper(), self.account)
        conf = self.client.config()
        self.pos_cols = [c["id"] for c in conf["positionsConfig"]["columns"]]
        self.acct_cols = [c["id"] for c in conf["accountDetailsConfig"]["columns"]]
        self.rate_limits = conf.get("rateLimits")
        self.max_hist_rows = next((l.get("limit") for l in conf.get("limits", []) if l.get("limitType") == "QUOTES_HISTORY_BARS"), None)
        inst, self.info_route, self.trade_route = find_instrument(self.client, self.cfg)
        self.inst_id = int(inst["tradableInstrumentId"])
        self.symbol = inst.get("name")
        det = self.client.instrument_details(self.inst_id, self.info_route)
        self.spec = parse_details(det)
        log.info("instrument %s tradableInstrumentId=%s infoRoute=%s tradeRoute=%s spec=%s",
                 self.symbol, self.inst_id, self.info_route, self.trade_route, self.spec)
        log.info("instrument detail keys: %s", sorted(det.keys()))
        log.info("history row limit=%s rateLimits=%s", self.max_hist_rows, json.dumps(self.rate_limits)[:800])
        self.load_state()

    def load_state(self):
        st = None
        if os.path.exists(self.state_path):
            with open(self.state_path) as f:
                saved = json.load(f)
            if saved.get("account_id") == self.account["id"]:
                st = saved["core"]
                self.last_bar_t = saved.get("last_bar_t")
                log.info("restored state: trade=%s loss_streak=%s trades_today=%s",
                         bool(st.get("trade")), st.get("loss_streak"), st.get("trades_today"))
        self.core = sc.Core(state=st, tf_minutes=self.tf)
        self.core.st.setdefault("pending", None)

    def save_state(self):
        atomic_write(self.state_path, {"account_id": self.account["id"], "last_bar_t": self.last_bar_t,
                                       "saved": time.time(), "core": self.core.st})

    # ---------- account / positions ----------
    def acct_state(self):
        d = dict(zip(self.acct_cols, self.client.state_raw()))
        bal = first_num(d, ["balance"])
        eq = first_num(d, ["projectedBalance", "equity"])
        if eq is None:
            eq = bal + (first_num(d, ["openNetPnL", "openGrossPnL"], 0.0) or 0.0)
        return bal, eq, d

    def positions(self):
        rows = [dict(zip(self.pos_cols, p)) for p in self.client.positions_raw()]
        mine = [r for r in rows if int(r.get("tradableInstrumentId", -1)) == self.inst_id]
        return mine, rows

    def quote(self):
        q = self.client.quotes(self.inst_id, self.info_route)
        return float(q["bp"]), float(q["ap"])

    def rp(self, price):
        t = self.spec["tick"]
        return round(round(price / t) * t, 8)

    # ---------- history ----------
    def closed_bars(self):
        now = time.time()
        to_ms = int(now * 1000)
        frm_ms = int((now - self.cfg["history_days"] * 86400) * 1000)
        bars = self.client.history(self.inst_id, self.info_route, self.cfg["resolution"], frm_ms, to_ms)
        bars = sorted(bars, key=lambda b: b["t"])
        # drop the still-forming bar: a bar is closed once open + tf <= now
        closed = [b for b in bars if b["t"] / 1000.0 + self.tf_sec <= now - 1]
        return closed

    # ---------- position reconciliation ----------
    def check_positions(self):
        st = self.core.st
        mine, allpos = self.positions()
        self.status["positions_xau"] = len(mine)
        t = st.get("trade")
        ids = {int(p["id"]) for p in mine}
        if t and t.get("position_id") is not None and int(t["position_id"]) not in ids:
            time.sleep(2)
            bal, eq, _ = self.acct_state()
            pnl = bal - t.get("balance_before", bal)
            res = self.core.on_closed(pnl, time.time())
            decision("TRADE_CLOSED", position_id=t["position_id"], pnl=round(pnl, 2),
                     r=None if not res else round(res["r"], 3), notes=None if not res else res["notes"],
                     loss_streak=st["loss_streak"], balance=bal)
            self.save_state()
        pend = st.get("pending")
        if pend and not st.get("trade"):
            new = [p for p in mine if int(p["id"]) not in set(pend.get("known_ids", []))]
            if new:
                self.adopt_fill(new[0], pend)
            elif time.time() - pend["time"] > 300:
                decision("ORDER_NO_POSITION", order_id=pend.get("order_id"), note="no position appeared within 5 min; giving up")
                st["pending"] = None
                self.save_state()
        return mine

    def adopt_fill(self, p, pend):
        st = self.core.st
        fill = float(p["avgPrice"])
        lots = float(p["qty"])
        d = pend["dir"]
        t = self.core.on_filled(d, pend["mode"], fill, pend["dist"], pend["tp_r"], lots, pend["mult"],
                                self.spec["contract_size"], pend["time"], int(p["id"]), pend["balance_before"])
        st["pending"] = None
        sl, tp = self.rp(t["sl_price"]), self.rp(t["tp_price"])
        t["sl_price"], t["tp_price"] = sl, tp
        decision("FILLED", position_id=int(p["id"]), side=p.get("side"), lots=lots, fill=fill, sl=sl, tp=tp,
                 dist=round(pend["dist"], 3), risk_cash=round(t["risk_cash"], 2))
        if abs(sl - pend["sl_sent"]) >= self.spec["tick"] or abs(tp - pend["tp_sent"]) >= self.spec["tick"]:
            try:
                self.client.modify_position(int(p["id"]), sl=sl, tp=tp)
                decision("SLTP_SET_FROM_FILL", position_id=int(p["id"]), sl=sl, tp=tp)
            except TLError as e:
                # server still holds the SL/TP sent with the order (from the quote)
                t["sl_price"], t["tp_price"] = pend["sl_sent"], pend["tp_sent"]
                decision("SLTP_ADJUST_FAILED", error=str(e)[:300], keeping_sl=pend["sl_sent"], keeping_tp=pend["tp_sent"])
        self.save_state()

    # ---------- orders ----------
    def open_trade(self, dec, balance, mine):
        st = self.core.st
        d = dec["direction"]
        side = "buy" if d == 1 else "sell"
        cap = min(self.core.p["max_lot"], float(self.cfg["max_lot_cap"]))
        if self.spec.get("max_lot"):
            cap = min(cap, self.spec["max_lot"])
        lots, risk_cash = self.core.calc_lots(balance, dec["dist"], dec["mult"], self.spec["contract_size"],
                                              self.spec["lot_step"], self.spec["min_lot"], cap)
        if lots <= 0 and self.dry:
            need = dec["dist"] * self.spec["contract_size"] * self.spec["min_lot"]
            bid, ask = self.quote()
            ref = ask if d == 1 else bid
            decision("DRY_RUN_WOULD_ENTER", side=side, lots=self.spec["min_lot"], ref=ref,
                     sl=self.rp(ref - d * dec["dist"]), tp=self.rp(ref + d * dec["tp_r"] * dec["dist"]),
                     risk_cash=round(need, 2), balance=balance, score=dec["score"], need=dec["need"], regime=dec["regime"],
                     note="watch-only; balance too small for 1%% risk, shown at the %.2f lot minimum" % self.spec["min_lot"])
            return
        if lots <= 0:
            need = dec["dist"] * self.spec["contract_size"] * self.spec["min_lot"]
            decision("SKIP_MIN_LOT", side=side, balance=balance, risk_cash=round(risk_cash, 2),
                     stop_dist=round(dec["dist"], 3), risk_at_min_lot=round(need, 2),
                     note="1%% risk is below the %.2f lot minimum" % self.spec["min_lot"])
            return
        bid, ask = self.quote()
        ref = ask if d == 1 else bid
        sl = self.rp(ref - d * dec["dist"])
        tp = self.rp(ref + d * dec["tp_r"] * dec["dist"])
        if self.dry:
            decision("DRY_RUN_WOULD_ENTER", side=side, lots=lots, ref=ref, sl=sl, tp=tp, risk_cash=round(risk_cash, 2),
                     balance=balance, score=dec["score"], need=dec["need"], regime=dec["regime"])
            return
        st["pending"] = {"time": time.time(), "dir": d, "mode": dec["mode"], "dist": dec["dist"], "tp_r": dec["tp_r"],
                         "mult": dec["mult"], "sl_sent": sl, "tp_sent": tp, "balance_before": balance,
                         "known_ids": [int(p["id"]) for p in mine], "order_id": None}
        self.save_state()
        decision("ORDER_SEND", side=side, lots=lots, ref=ref, sl=sl, tp=tp, risk_cash=round(risk_cash, 2),
                 score=dec["score"], need=dec["need"], regime=dec["regime"])
        try:
            oid = self.client.place_market(self.inst_id, self.trade_route, side, lots, sl, tp, self.cfg["strategy_id"])
        except TLError as e:
            decision("ORDER_ERROR", error=str(e)[:400])
            # keep 'pending' so a position that did get created is still adopted & managed
            return
        st["pending"]["order_id"] = oid
        self.save_state()
        decision("ORDER_ACCEPTED", order_id=oid)
        for _ in range(8):
            time.sleep(2)
            self.check_positions()
            if st.get("trade"):
                return
        log.warning("order %s: position not visible yet; will keep checking", oid)

    def close_trade(self, why):
        t = self.core.st["trade"]
        if self.dry:
            decision("DRY_RUN_WOULD_CLOSE", why=why)
            return
        decision("CLOSE_SEND", why=why, position_id=t["position_id"])
        try:
            self.client.close_position(int(t["position_id"]))
        except TLError as e:
            decision("CLOSE_ERROR", error=str(e)[:300])
        time.sleep(2)
        self.check_positions()

    def move_sl(self, new_sl):
        t = self.core.st["trade"]
        new_sl = self.rp(new_sl)
        bid, ask = self.quote()
        d = t["dir"]
        # a stop already crossed by price would be rejected; the backtest would exit -> close now
        if (d == 1 and new_sl >= bid) or (d == -1 and new_sl <= ask):
            self.close_trade("STOP LEVEL ALREADY CROSSED (%.2f)" % new_sl)
            return
        if self.dry:
            decision("DRY_RUN_WOULD_MOVE_SL", old=t["sl_price"], new=new_sl)
            t["sl_price"] = new_sl
            return
        try:
            self.client.modify_position(int(t["position_id"]), sl=new_sl)
            decision("SL_MOVED", position_id=t["position_id"], old=t["sl_price"], new=new_sl, be_done=t["be_done"])
            t["sl_price"] = new_sl
        except TLError as e:
            decision("SL_MOVE_ERROR", error=str(e)[:300], wanted=new_sl)
        self.save_state()

    # ---------- per-bar logic ----------
    def process_bar(self, bars, allow_entries=True):
        b = bars[-1]
        bar_t = b["t"] / 1000.0
        bar_dt = utc(bar_t)
        now = time.time()
        I = sc.compute_indicators([x["o"] for x in bars], [x["h"] for x in bars], [x["l"] for x in bars], [x["c"] for x in bars])
        i = len(bars) - 1
        bal, eq, _ = self.acct_state()
        if self.core.update_day(bar_dt, eq):
            decision("NEW_DAY", day=self.core.st["day"], day_start_equity=eq)
        mine = self.check_positions()
        st = self.core.st
        fresh = (bar_t + self.tf_sec) >= now - 180
        dec = self.core.evaluate_entry(I, i, bar_dt, now, eq)
        ind = {k: round(float(I[k][i]), 3) for k in ("close", "ema_f", "ema_m", "ema_s", "ema_t", "atr", "adx", "pdi", "mdi", "rsi")}
        action = None
        if st.get("trade"):
            act, val = self.core.manage(I, i, bar_dt, eq)
            action = act
            if act == "close":
                self.close_trade(val)
            elif act == "move_sl":
                self.move_sl(val)
        elif st.get("pending"):
            action = "waiting for pending order"
        elif mine:
            action = "foreign XAUUSD position open - not trading"
            log.warning("XAUUSD position(s) not opened by this bot: %s", [p.get("id") for p in mine])
        elif dec["action"] == "enter":
            if not fresh or not allow_entries:
                action = "signal ignored (stale bar or entries disabled)"
            elif os.path.exists(STOP_FILE):
                action = "signal ignored (STOP file)"
            else:
                action = "enter"
                self.open_trade(dec, bal, mine)
        decision("BAR", bar=bar_dt.isoformat(), regime=dec.get("regime"), score=dec.get("score"), need=dec.get("need"),
                 direction=dec.get("direction"), signal=dec["action"], reason=dec["reason"], action=action,
                 balance=bal, equity=eq, ind=ind, er=dec.get("er"), atr_pct=dec.get("atr_pct"))
        self.last_bar_t = bar_t
        self.save_state()
        t = st.get("trade")
        self.status.update({
            "mode": self.cfg["mode"], "dry_run": self.dry, "account_id": self.account["id"], "symbol": self.symbol,
            "last_bar_time_utc": bar_dt.isoformat(), "bars_loaded": len(bars), "regime": dec.get("regime"),
            "score": dec.get("score"), "need": dec.get("need"), "direction": dec.get("direction"),
            "reason": dec["reason"], "indicators": ind, "balance": bal, "equity": eq,
            "day": st["day"], "day_start_equity": st["day_start_equity"],
            "daily_pnl": None if st["day_start_equity"] is None else round(eq - st["day_start_equity"], 2),
            "trades_today": st["trades_today"], "loss_streak": st["loss_streak"],
            "open_position": None if not t else {k: t.get(k) for k in ("position_id", "dir", "lots", "entry_price", "sl_price", "tp_price", "be_done")},
        })
        self.write_status()
        return dec

    def write_status(self):
        self.status["updated_utc"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        self.status["pid"] = os.getpid()
        atomic_write(self.status_path, self.status)

    # ---------- main loop ----------
    def run(self):
        backoff = 5
        while True:
            if os.path.exists(STOP_FILE):
                decision("STOP_FILE", note="kill switch found: no new trades, exiting cleanly (positions keep their server-side SL/TP)")
                self.save_state()
                self.status["stopped"] = True
                self.write_status()
                return 0
            try:
                now = time.time()
                if now - self.last_pos_check >= 20:
                    self.last_pos_check = now
                    self.check_positions()
                next_close = (self.last_bar_t + 2 * self.tf_sec) if self.last_bar_t else 0
                overdue = now - next_close
                min_gap = 15 if overdue < 180 else 120
                if now >= next_close + 3 and now - self.last_hist_fetch >= min_gap:
                    self.last_hist_fetch = now
                    bars = self.closed_bars()
                    if bars and (self.last_bar_t is None or bars[-1]["t"] / 1000.0 > self.last_bar_t):
                        self.process_bar(bars)
                    self.status["last_poll_utc"] = utc(now).isoformat(timespec="seconds")
                    self.write_status()
                backoff = 5
            except TLFatal:
                raise
            except Exception as e:
                log.error("loop error: %s\n%s", e, traceback.format_exc()[-1500:])
                self.status["last_error"] = str(e)[:300]
                try:
                    self.write_status()
                except Exception:
                    pass
                self.sleep(backoff)
                backoff = min(backoff * 2, 300)
                continue
            self.sleep(5)

    def sleep(self, secs):
        end = time.time() + secs
        while time.time() < end:
            if os.path.exists(STOP_FILE):
                return
            time.sleep(min(1.0, end - time.time()) if end - time.time() > 0 else 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["demo", "live"], default="demo")
    ap.add_argument("--config", default=None)
    ap.add_argument("--i-confirm-live", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="never send/modify/close orders")
    ap.add_argument("--once", action="store_true", help="evaluate the latest closed bar once and exit (implies --dry-run)")
    args = ap.parse_args()
    if args.once:
        args.dry_run = True
    setup_logging()
    try:
        cfg = load_and_check_config(args)
        log.info("starting runner mode=%s dry_run=%s once=%s config=%s pid=%d", args.mode, args.dry_run, args.once, cfg["_path"], os.getpid())
        if os.path.exists(STOP_FILE) and not args.once:
            log.info("STOP file present; not starting")
            return 0
        bot = Bot(args, cfg)
        delay = 10
        while True:
            try:
                bot.setup()
                break
            except (TLError, OSError) as e:
                log.error("setup failed (%s); retry in %ds", str(e)[:300], delay)
                time.sleep(delay); delay = min(delay * 2, 600)
                if os.path.exists(STOP_FILE):
                    return 0
        if args.once:
            bars = bot.closed_bars()
            dec = bot.process_bar(bars, allow_entries=True)
            print(json.dumps(bot.status, indent=2, default=str))
            return 0
        return bot.run()
    except TLFatal as e:
        log.critical("FATAL (will not restart): %s", e)
        return EXIT_FATAL


if __name__ == "__main__":
    sys.exit(main())
