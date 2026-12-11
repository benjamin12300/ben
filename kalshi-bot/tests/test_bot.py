"""End-to-end Bot.step() with a fake client (no network)."""
import json
from datetime import timedelta

from bot.config import Config
from bot.risk import DailyLossGuard, StateStore
from bot.runner import Bot, LiveAccount, PaperAccount, Snapshot
from helpers import NOW, market


class FakeClient:
    env = "demo"

    def __init__(self, markets, book=None):
        self.markets, self.book, self.orders = markets, book, []

    def list_markets_closing(self, a, b, c=True):
        return self.markets

    def get_series_for_event(self, ev):
        return {"category": "Crypto", "fee_multiplier": 1.0, "ticker": ev.split("-")[0]}

    def get_orderbook(self, t):
        return self.book or {"yes_dollars": [["0.0500", "300.00"]], "no_dollars": [["0.9400", "300.00"]]}

    def get_market(self, t):
        return {"result": ""}


class FakeAccount:
    def __init__(self, snap):
        self.snap, self.bought = snap, []

    def snapshot(self):
        return self.snap

    def buy(self, q, n, tif):
        self.bought.append((q.ticker, q.side, n, q.ask))
        return {"order_id": "o1", "filled": n, "remaining": 0}


def cfg(tmp_path, **risk):
    c = Config()
    c.bot.decisions_file = str(tmp_path / "d.jsonl")
    c.bot.state_file = str(tmp_path / "s.json")
    for k, v in risk.items():
        setattr(c.risk, k, v)
    return c


def mk(tmp_path, markets, snap, dry=True, **risk):
    c = cfg(tmp_path, **risk)
    acct = FakeAccount(snap)
    return Bot(c, FakeClient(markets), acct, dry_run=dry, store=StateStore(c.bot.state_file)), acct


SNAP = Snapshot(cash=1000, equity=1000, open_exposure=0)


def test_dry_run_with_live_account_never_orders(tmp_path):
    bot, acct = mk(tmp_path, [market()], SNAP, dry=True)
    res = bot.step(NOW)
    assert len(res["orders"]) == 1 and acct.bought == []
    recs = [json.loads(l) for l in open(bot.cfg.bot.decisions_file)]
    assert any(r["decision"] == "dry_run_buy" for r in recs)


def test_live_places_order_at_fresh_ask_with_sizing(tmp_path):
    bot, acct = mk(tmp_path, [market()], SNAP, dry=False)
    bot.step(NOW)
    assert acct.bought == [("KXTEST-26NOV2713-T100", "no", 20, 0.95)]   # $20 budget / $0.95


def test_one_position_per_event(tmp_path):
    ms = [market(), market(ticker="KXTEST-26NOV2713-T200")]
    bot, acct = mk(tmp_path, ms, SNAP, dry=False)
    bot.step(NOW)
    assert len(acct.bought) == 1


def test_event_already_held_skips(tmp_path):
    snap = Snapshot(1000, 1000, 19, {"KXTEST-26NOV2713-T50"}, {"KXTEST-26NOV2713"})
    bot, acct = mk(tmp_path, [market()], snap, dry=False)
    bot.step(NOW)
    assert acct.bought == []


def test_same_event_allowed_when_flag_off(tmp_path):
    ms = [market(), market(ticker="KXTEST-26NOV2713-T200")]
    bot, acct = mk(tmp_path, ms, SNAP, dry=False, one_position_per_event=False)
    bot.step(NOW)
    assert len(acct.bought) == 2


def test_max_positions(tmp_path):
    ms = [market(ticker=f"KXA{i}-26NOV2713-T1", event_ticker=f"KXA{i}-26NOV2713") for i in range(4)]
    bot, acct = mk(tmp_path, ms, SNAP, dry=False, max_positions=2)
    bot.step(NOW)
    assert len(acct.bought) == 2


def test_total_exposure_cap(tmp_path):
    ms = [market(ticker=f"KXA{i}-26NOV2713-T1", event_ticker=f"KXA{i}-26NOV2713") for i in range(4)]
    snap = Snapshot(cash=1000, equity=1000, open_exposure=185)
    bot, acct = mk(tmp_path, ms, snap, dry=False)
    bot.step(NOW)
    spent = sum(n * p for _, _, n, p in acct.bought)
    assert spent <= 15.0 + 1e-9


def test_daily_loss_stop(tmp_path):
    bot, acct = mk(tmp_path, [market()], SNAP, dry=False)
    bot.step(NOW)                                            # sets day start equity = 1000
    n = len(acct.bought)
    acct.snap = Snapshot(cash=900, equity=940, open_exposure=0)   # -6% > 5% limit
    res = bot.step(NOW + timedelta(minutes=5))
    assert res["halted"] and len(acct.bought) == n


def test_daily_guard_persists_and_resets(tmp_path):
    st = StateStore(str(tmp_path / "g.json"))
    g = DailyLossGuard(5, st)
    assert g.update(1000, NOW) and not g.update(940, NOW)
    g2 = DailyLossGuard(5, StateStore(str(tmp_path / "g.json")))          # restart: still halted
    assert not g2.update(940, NOW + timedelta(hours=1))
    assert g2.update(940, NOW + timedelta(days=1))                         # next UTC day resets


def test_price_moved_on_fresh_book_is_rejected(tmp_path):
    bot, acct = mk(tmp_path, [market()], SNAP, dry=False)
    bot.c.book = {"yes_dollars": [["0.0100", "300.00"]], "no_dollars": []}   # NO ask now 0.99
    bot.step(NOW)
    assert acct.bought == []


def test_unfilled_order_does_not_count(tmp_path):
    bot, acct = mk(tmp_path, [market()], SNAP, dry=False)
    acct.buy = lambda q, n, tif: {"order_id": "o", "filled": 0, "remaining": 0}
    res = bot.step(NOW)
    assert res["orders"] == []


def test_paper_account_roundtrip(tmp_path):
    st = StateStore(str(tmp_path / "p.json"))
    c = FakeClient([])
    pa = PaperAccount(c, st, 1000, 0.07)
    from bot.strategy import favored_quote
    q = favored_quote(market(), NOW)
    pa.buy(q, 20, "immediate_or_cancel", 0.07)
    s = pa.snapshot()
    assert s.open_exposure == 19.0 and s.cash < 981 and "KXTEST-26NOV2713" in s.events
    c.get_market = lambda t: {"result": "no"}
    s2 = pa.snapshot()
    assert s2.open_exposure == 0 and abs(s2.cash - (1000 - 19 - 0.07 + 20)) < 1e-6
