import json
from collections import Counter
from dataclasses import replace

import pytest

from bot.config import Config, ConfigError, StrategyCfg, load_config, validate
from bot.strategy import check_filters, favored_quote, quote_from_orderbook, rank_key
from helpers import NOW, market

S = StrategyCfg()


def run(m, s=S, cat="Crypto", series="KXTEST"):
    return check_filters(m, favored_quote(m, NOW), s, cat, series)


def test_picks_favored_side_no():
    q = favored_quote(market(), NOW)
    assert q.side == "no" and q.ask == 0.95 and q.bid == 0.94 and q.ask_size == 400 and q.minutes_to_close == 30


def test_picks_favored_side_yes():
    m = market(yes_ask_dollars="0.9400", yes_bid_dollars="0.9300", yes_ask_size_fp="120.00",
               no_ask_dollars="0.0800", no_bid_dollars="0.0600")
    q = favored_quote(m, NOW)
    assert q.side == "yes" and q.ask == 0.94 and q.ask_size == 120
    assert run(m) is None


def test_happy_path_passes():
    assert run(market()) is None


@pytest.mark.parametrize("kw,frag", [
    (dict(mins=90), "closes in"),
    (dict(mins=1), "closes in"),
    (dict(no_ask_dollars="0.8900", no_bid_dollars="0.8800", yes_ask_dollars="0.1200", yes_bid_dollars="0.1100"), "ask"),
    (dict(no_ask_dollars="0.9900", no_bid_dollars="0.9800", yes_ask_dollars="0.0200", yes_bid_dollars="0.0100"), "ask"),
    (dict(no_bid_dollars="0.9000"), "spread"),
    (dict(no_bid_dollars="0.0000"), "one-sided"),
    (dict(yes_bid_size_fp="3.00"), "thin ask"),
    (dict(volume_fp="10.00"), "volume"),
    (dict(status="closed"), "status"),
    (dict(market_type="scalar"), "binary"),
    (dict(mve_collection_ticker="KXMVE-1"), "multivariate"),
])
def test_rejections(kw, frag):
    why = run(market(**kw))
    assert why and frag in why, why


def test_boundaries_inclusive():
    for p in ("0.9000", "0.9700"):
        m = market(no_ask_dollars=p, no_bid_dollars=f"{float(p)-0.01:.4f}",
                   yes_ask_dollars=f"{1-float(p)+0.01:.4f}", yes_bid_dollars=f"{1-float(p):.4f}")
        assert run(m) is None, p


def test_category_allow_deny():
    assert "not allowed" in run(market(), replace(S, category_allow=["Sports"]))
    assert run(market(), replace(S, category_allow=["crypto"])) is None
    assert "denied" in run(market(), replace(S, category_deny=["Crypto"]))
    assert "series denied" in run(market(), replace(S, series_deny=["kxtest"]))


def test_min_edge_after_fees():
    assert "after fees" in run(market(), replace(S, min_edge_after_fees=0.06))


def test_orderbook_repricing():
    q = favored_quote(market(), NOW)                        # NO favorite
    book = {"yes_dollars": [["0.0300", "10.00"], ["0.0400", "250.00"]],
            "no_dollars": [["0.9300", "100.00"], ["0.9400", "50.00"]]}
    f = quote_from_orderbook(q, book)
    assert f.ask == 0.96 and f.bid == 0.94 and f.ask_size == 250   # NO ask = 1 - best YES bid
    yq = replace(q, side="yes")
    f2 = quote_from_orderbook(yq, book)
    assert f2.ask == 0.06 and f2.bid == 0.04 and f2.ask_size == 50  # YES ask = 1 - best NO bid
    empty = quote_from_orderbook(q, {"yes_dollars": [], "no_dollars": []})
    assert empty.ask == 0 and empty.ask_size == 0


def test_rank_prefers_higher_prob_then_sooner():
    a = favored_quote(market(), NOW)
    b = replace(a, ask=0.96)
    c = replace(a, minutes_to_close=10)
    assert sorted([a, c, b], key=rank_key) == [b, c, a]


def test_config_defaults_and_validation(tmp_path):
    cfg = load_config("config.yaml")
    assert cfg.bot.dry_run and cfg.strategy.min_price == 0.90 and cfg.strategy.max_price == 0.97
    assert cfg.risk.per_trade_pct == 2 and cfg.risk.max_total_exposure_pct == 20
    with pytest.raises(ConfigError):
        validate(Config(strategy=StrategyCfg(min_price=0.98, max_price=0.97)))
    p = tmp_path / "c.yaml"; p.write_text("strategy: {bogus: 1}")
    with pytest.raises(ConfigError):
        load_config(p)
