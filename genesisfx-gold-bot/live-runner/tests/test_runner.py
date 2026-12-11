"""Offline tests (no network). Run: ./venv/bin/python -m unittest tests/test_runner.py -v"""
import os, sys, json, time, types, unittest, tempfile, shutil, math
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ.setdefault("TL_EMAIL", "test@example.com")
os.environ.setdefault("TL_PASSWORD", "x")
import runner, strategy_core as sc, tlapi
from tlapi import TLFatal


def args(**kw):
    d = dict(mode="demo", config=None, i_confirm_live=False, dry_run=False, once=False)
    d.update(kw); return types.SimpleNamespace(**d)


class SafetyTests(unittest.TestCase):
    def test_demo_default_ok(self):
        cfg = runner.load_and_check_config(args())
        self.assertEqual(cfg["_allowed_base"], "https://demo.tradelocker.com")

    def test_live_locked_by_default(self):
        os.environ.pop("LIVE_ENABLED", None)
        with self.assertRaises(TLFatal) as e:
            runner.load_and_check_config(args(mode="live", config=os.path.join(HERE, "config_live.json"), i_confirm_live=True))
        self.assertIn("enabled=false", str(e.exception))

    def test_live_needs_all_three(self):
        tmp = tempfile.mkdtemp(); p = os.path.join(tmp, "config_live.json")
        cfg = json.load(open(os.path.join(HERE, "config_live.json"))); cfg["enabled"] = True
        json.dump(cfg, open(p, "w"))
        os.environ.pop("LIVE_ENABLED", None)
        with self.assertRaises(TLFatal):
            runner.load_and_check_config(args(mode="live", config=p, i_confirm_live=True))
        os.environ["LIVE_ENABLED"] = "1"
        with self.assertRaises(TLFatal):
            runner.load_and_check_config(args(mode="live", config=p, i_confirm_live=False))
        c = runner.load_and_check_config(args(mode="live", config=p, i_confirm_live=True))
        self.assertEqual(c["_allowed_base"], "https://live.tradelocker.com")
        os.environ.pop("LIVE_ENABLED", None); shutil.rmtree(tmp)

    def test_demo_mode_rejects_live_config(self):
        with self.assertRaises(TLFatal):
            runner.load_and_check_config(args(config=os.path.join(HERE, "config_live.json")))

    def test_client_refuses_non_demo(self):
        with self.assertRaises(TLFatal):
            tlapi.TLClient("https://live.tradelocker.com", "e", "p", "genfx", tlapi.DEMO_BASE)

    def test_account_selection(self):
        cfg = runner.load_and_check_config(args())
        cfg["account_id_prefix"] = "1111111"; cfg["forbidden_account_prefixes"] = ["5555"]  # dummy ids for the test
        c = types.SimpleNamespace(account_id=None, acc_num=None)
        c.all_accounts = lambda: [{"id": 5555551, "accNum": 1, "accountBalance": 100.0},
                                  {"id": 1111111, "accNum": 2, "accountBalance": 3822.39}]
        a, _ = runner.select_account(c, cfg)
        self.assertEqual((c.account_id, c.acc_num), (1111111, 2))
        c.all_accounts = lambda: [{"id": 5555551, "accNum": 1}]
        with self.assertRaises(TLFatal):
            runner.select_account(c, cfg)
        c.all_accounts = lambda: [{"id": 1111111, "accNum": 1}, {"id": 1111111, "accNum": 2}]
        with self.assertRaises(TLFatal):
            runner.select_account(c, cfg)


class CoreTests(unittest.TestCase):
    def test_lot_sizing_small_account(self):
        core = sc.Core()
        # $3822 * 1% = $38.22 ; stop $10 => 38.22/(10*100)=0.038 -> 0.03
        self.assertEqual(core.calc_lots(3822.39, 10.0, 1.0, 100, 0.01, 0.01, 0.10)[0], 0.03)
        # stop $50 => 0.0076 -> skip
        self.assertEqual(core.calc_lots(3822.39, 50.0, 1.0, 100, 0.01, 0.01, 0.10)[0], 0.0)
        # huge balance capped at 0.10
        self.assertEqual(core.calc_lots(1e6, 5.0, 1.0, 100, 0.01, 0.01, 0.10)[0], 0.10)

    def test_adaptive_memory(self):
        core = sc.Core(tf_minutes=15)
        now = 1_800_000_000
        for k in range(4):
            core.st["trade"] = {"risk_cash": 40.0, "mode": "trend"}
            res = core.on_closed(-40.0, now + k)
            if k == 1:
                self.assertEqual(core.current_size_mult(), 0.5)
                self.assertEqual(core.current_threshold(4, now + k), 5)
            if k == 2:
                self.assertEqual(core.current_size_mult(), 0.25)
        self.assertEqual(core.st["loss_streak"], 0)  # reset by the pause
        self.assertAlmostEqual(core.st["pause_until"], now + 3 + 12 * 3600)
        self.assertAlmostEqual(core.st["cooldown_until"], now + 3 + 3600)
        # threshold penalty fades after 24h quiet
        self.assertEqual(core.current_threshold(4, now + 3 + 25 * 3600), 4)

    def test_manage_breakeven_and_trail(self):
        core = sc.Core()
        core.on_filled(1, "trend", 2000.0, 10.0, 3.0, 0.03, 1.0, 100, 0, 1, 3822)
        n = 300
        I = {"high": [2000.0] * n, "low": [1995.0] * n, "atr": [4.0] * n}
        import datetime as dt
        wd = dt.datetime(2026, 12, 9, 12, tzinfo=dt.timezone.utc)  # Wednesday
        I["high"][-1] = 2011.0
        act, val = core.manage(I, n - 1, wd, 3822)
        self.assertEqual(act, "move_sl"); self.assertAlmostEqual(val, 2000.5)
        core.st["trade"]["sl_price"] = val
        I["high"][-1] = 2020.0
        act, val = core.manage(I, n - 1, wd, 3822)
        self.assertEqual(act, "move_sl"); self.assertAlmostEqual(val, 2010.0)
        fri = dt.datetime(2026, 12, 11, 21, tzinfo=dt.timezone.utc)
        self.assertEqual(core.manage(I, n - 1, fri, 3822), ("close", "WEEKEND FLAT"))


class FakeClient:
    """In-memory fake of the TradeLocker endpoints used by runner.Bot."""
    def __init__(self):
        self.access = "a.eyJleHAiOjk5OTk5OTk5OTl9.s"; self.account_id = None; self.acc_num = None
        self.orders = []; self.mods = []; self.closes = []; self.pos = []; self.balance = 3822.39
        self.bars = []
    def login(self): pass
    def all_accounts(self): return [{"id": 1111111, "accNum": 1, "accountBalance": self.balance, "name": "demo"},
                                    {"id": 5555552, "accNum": 2, "accountBalance": 10.0, "name": "live?"}]
    def config(self): return {"positionsConfig": {"columns": [{"id": c} for c in ["id", "tradableInstrumentId", "routeId", "side", "qty", "avgPrice", "stopLossId", "takeProfitId", "openDate", "unrealizedPl"]]},
                              "accountDetailsConfig": {"columns": [{"id": "balance"}, {"id": "projectedBalance"}]}, "limits": [], "rateLimits": []}
    def instruments(self): return [{"tradableInstrumentId": 99, "name": "XAUUSD", "routes": [{"id": 1, "type": "INFO"}, {"id": 2, "type": "TRADE"}]},
                                   {"tradableInstrumentId": 5, "name": "EURUSD", "routes": []}]
    def instrument_details(self, i, r): return {"lotSize": 100, "lotStep": 0.01, "minOrderSize": 0.01, "maxOrderSize": 50, "tickSize": [{"tickSize": 0.01}]}
    def state_raw(self): return [self.balance, self.balance]
    def positions_raw(self): return [[p["id"], 99, 2, p["side"], p["qty"], p["avgPrice"], 0, 0, 0, 0] for p in self.pos]
    def quotes(self, i, r): return {"bp": 2000.0, "ap": 2000.3}
    def history(self, *a): return self.bars
    def place_market(self, inst, route, side, qty, sl, tp, sid):
        self.orders.append((side, qty, sl, tp)); self.pos.append({"id": 555, "side": side, "qty": qty, "avgPrice": 2000.5}); return 777
    def modify_position(self, pid, sl=None, tp=None): self.mods.append((pid, sl, tp)); return {"s": "ok"}
    def close_position(self, pid): self.closes.append(pid); self.pos = []; return {"s": "ok"}


class BotFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        cfg = runner.load_and_check_config(args())
        cfg["account_id_prefix"] = "1111111"; cfg["forbidden_account_prefixes"] = ["5555"]  # dummy ids for the test
        cfg["state_file"] = os.path.join(self.tmp, "state.json"); cfg["status_file"] = os.path.join(self.tmp, "status.json")
        self.bot = runner.Bot(args(), cfg)
        self.fake = FakeClient(); self.bot.client = self.fake
        runner.time.sleep = lambda s: None
        self.bot.setup()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_full_cycle(self):
        b = self.bot
        self.assertEqual(b.account["id"], 1111111); self.assertEqual(b.inst_id, 99)
        dec = {"direction": 1, "dist": 9.0, "tp_r": 3.0, "mult": 1.0, "mode": "trend", "score": 5, "need": 4, "regime": "TREND"}
        b.open_trade(dec, 3822.39, [])
        side, qty, sl, tp = self.fake.orders[0]
        self.assertEqual((side, qty), ("buy", 0.04))              # 38.22/(9*100)=0.0424 -> 0.04
        self.assertAlmostEqual(sl, 1991.3); self.assertAlmostEqual(tp, 2027.3)
        t = b.core.st["trade"]
        self.assertAlmostEqual(t["sl_price"], 1991.5); self.assertAlmostEqual(t["tp_price"], 2027.5)
        self.assertEqual(self.fake.mods[0], (555, 1991.5, 2027.5))  # SL/TP re-anchored on the fill price
        self.assertEqual(b.core.st["trades_today"], 1)
        # position closes at the stop: balance drops by the risk
        self.fake.pos = []; self.fake.balance -= 36.0
        b.check_positions()
        self.assertIsNone(b.core.st["trade"]); self.assertEqual(b.core.st["loss_streak"], 1)
        self.assertGreater(b.core.st["cooldown_until"], time.time() + 3500)

    def test_skip_below_min_lot(self):
        dec = {"direction": 1, "dist": 60.0, "tp_r": 3.0, "mult": 1.0, "mode": "trend", "score": 5, "need": 4, "regime": "TREND"}
        self.bot.open_trade(dec, 3822.39, [])
        self.assertEqual(self.fake.orders, [])

    def test_dry_run_sends_nothing(self):
        self.bot.dry = True
        dec = {"direction": -1, "dist": 9.0, "tp_r": 3.0, "mult": 1.0, "mode": "trend", "score": 7, "need": 6, "regime": "TREND"}
        self.bot.open_trade(dec, 3822.39, [])
        self.assertEqual(self.fake.orders, [])

    def test_process_bar_on_real_shaped_data(self):
        import pandas as pd
        df = pd.read_csv(os.path.join(HERE, "..", "..", "data", "gc_1h_utc.csv"), parse_dates=["datetime"]).iloc[-1500:]
        now = time.time(); n = len(df)
        self.fake.bars = [{"t": int((now - (n - k + 1) * 900) * 1000), "o": r.Open, "h": r.High, "l": r.Low, "c": r.Close, "v": 0}
                          for k, r in enumerate(df.itertuples())]
        self.bot.dry = True
        bars = self.bot.closed_bars()
        dec = self.bot.process_bar(bars)
        self.assertIn(dec["regime"], ("TREND", "RANGE", "UNCLEAR", "DEAD", "HOT"))
        st = json.load(open(self.bot.status_path))
        self.assertIn("regime", st); self.assertEqual(self.fake.orders, [])


if __name__ == "__main__":
    unittest.main()
