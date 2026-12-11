from bot.sizing import size_order
from bot.strategy import kalshi_fee


def test_fee_formula_rounds_up_to_cent():
    assert kalshi_fee(100, 0.50) == 1.75          # 0.07*100*.25
    assert kalshi_fee(20, 0.97) == 0.05           # 0.0407 -> 0.05
    assert kalshi_fee(1, 0.95) == 0.01
    assert kalshi_fee(0, 0.5) == 0.0
    assert kalshi_fee(100, 0.5, multiplier=0.5) == 0.88


def test_per_trade_pct_limits_size():
    r = size_order(equity=1000, price=0.95, ask_size=10_000, open_exposure=0, per_trade_pct=2,
                   max_total_exposure_pct=20, max_contracts=500)
    assert r.contracts == 20 and r.total <= 20.0 + 1e-9    # $20 budget at 95c incl. fee
    assert r.cost + r.fee <= 20


def test_fee_is_inside_budget():
    r = size_order(1000, 0.50, 10_000, 0, 2, 20, 500)
    assert r.total <= 20.0 + 1e-9 and r.contracts < 40


def test_exposure_cap_limits_size():
    r = size_order(1000, 0.95, 10_000, open_exposure=190, per_trade_pct=2, max_total_exposure_pct=20, max_contracts=500)
    assert r.contracts <= 10 and r.total <= 10 + 1e-9


def test_exposure_exhausted():
    r = size_order(1000, 0.95, 10_000, open_exposure=200, per_trade_pct=2, max_total_exposure_pct=20, max_contracts=500)
    assert r.contracts == 0 and "exposure" in r.reason


def test_book_depth_limits_size():
    r = size_order(1000, 0.95, ask_size=7.9, open_exposure=0, per_trade_pct=2, max_total_exposure_pct=20, max_contracts=500)
    assert r.contracts == 7 and r.reason == "book depth"


def test_max_contracts_cap():
    r = size_order(100_000, 0.95, 10_000, 0, 2, 20, max_contracts=50)
    assert r.contracts == 50 and r.reason == "max_contracts_per_trade"


def test_cash_limits():
    r = size_order(1000, 0.95, 10_000, 0, 2, 20, 500, cash_available=5.0)
    assert r.contracts == 5 and r.total <= 5.0


def test_too_small_account_gives_zero():
    r = size_order(equity=10, price=0.95, ask_size=1000, open_exposure=0, per_trade_pct=2, max_total_exposure_pct=20, max_contracts=500)
    assert r.contracts == 0


def test_bad_inputs():
    assert size_order(0, 0.9, 100, 0, 2, 20, 500).contracts == 0
    assert size_order(100, 1.0, 100, 0, 2, 20, 500).contracts == 0
