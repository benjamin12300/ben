"""Favorites-near-close strategy: pure functions over market dicts (easy to unit-test)."""
from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from typing import Optional

from .config import StrategyCfg
from .kalshi_client import fnum


def kalshi_fee(contracts: int, price: float, fee_rate: float = 0.07, multiplier: float = 1.0) -> float:
    """Kalshi general (quadratic) trading fee for one order, rounded UP to the cent:
    ceil(rate * mult * C * P * (1-P)). Taker fee; resting maker orders are usually cheaper/free."""
    if contracts <= 0:
        return 0.0
    raw = fee_rate * multiplier * contracts * price * (1.0 - price)
    return math.ceil(round(raw * 100, 6)) / 100.0


def parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass
class Quote:
    """Favored-side view of a market."""
    ticker: str
    event_ticker: str
    title: str
    side: str            # 'yes' or 'no' - the favored outcome we would BUY
    ask: float           # price to buy the favored side
    bid: float           # best bid on the favored side
    ask_size: float      # contracts offered at the ask
    minutes_to_close: float
    volume: float
    volume_24h: float
    open_interest: float
    close_time: str
    subtitle: str = ""

    @property
    def spread(self) -> float:
        return round(self.ask - self.bid, 4)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["spread"] = self.spread
        return d


def favored_quote(m: dict, now: datetime) -> Optional[Quote]:
    """Pick the side whose ask is higher (the market favorite) from a /markets row."""
    yes_ask, yes_bid = fnum(m.get("yes_ask_dollars")), fnum(m.get("yes_bid_dollars"))
    no_ask, no_bid = fnum(m.get("no_ask_dollars")), fnum(m.get("no_bid_dollars"))
    try:
        mins = (parse_ts(m["close_time"]) - now).total_seconds() / 60.0
    except (KeyError, ValueError):
        return None
    # Favorite = side with the higher mid. NO ask size = YES bid size (a NO buyer lifts YES bids).
    yes_mid = (yes_ask + yes_bid) / 2 if yes_ask > 0 else yes_bid
    no_mid = (no_ask + no_bid) / 2 if no_ask > 0 else no_bid
    if yes_mid >= no_mid:
        side, ask, bid, size = "yes", yes_ask, yes_bid, fnum(m.get("yes_ask_size_fp"))
        sub = m.get("yes_sub_title") or ""
    else:
        side, ask, bid, size = "no", no_ask, no_bid, fnum(m.get("yes_bid_size_fp"))
        sub = "NOT " + (m.get("yes_sub_title") or m.get("no_sub_title") or "")
    return Quote(ticker=m.get("ticker", ""), event_ticker=m.get("event_ticker", ""), title=m.get("title", ""),
                 side=side, ask=ask, bid=bid, ask_size=size, minutes_to_close=round(mins, 2),
                 volume=fnum(m.get("volume_fp")), volume_24h=fnum(m.get("volume_24h_fp")),
                 open_interest=fnum(m.get("open_interest_fp")), close_time=m.get("close_time", ""), subtitle=sub)


def quote_from_orderbook(q: Quote, book: dict) -> Quote:
    """Refresh ask/bid/size from GET /orderbook (orderbook_fp.yes_dollars / no_dollars are resting BIDS,
    [price, count], ascending). YES ask = 1 - best NO bid, NO ask = 1 - best YES bid."""
    yes_bids = [(fnum(p), fnum(c)) for p, c in (book.get("yes_dollars") or [])]
    no_bids = [(fnum(p), fnum(c)) for p, c in (book.get("no_dollars") or [])]
    best_yes = max(yes_bids, default=(0.0, 0.0))
    best_no = max(no_bids, default=(0.0, 0.0))
    if q.side == "yes":
        ask = round(1 - best_no[0], 4) if best_no[1] > 0 else 0.0
        return _replace(q, ask=ask, bid=best_yes[0], ask_size=best_no[1])
    ask = round(1 - best_yes[0], 4) if best_yes[1] > 0 else 0.0
    return _replace(q, ask=ask, bid=best_no[0], ask_size=best_yes[1])


def _replace(q: Quote, **kw) -> Quote:
    d = asdict(q)
    d.update(kw)
    return Quote(**d)


def check_filters(m: dict, q: Optional[Quote], s: StrategyCfg, category: Optional[str], series: str,
                  fee_rate: float = 0.07, fee_mult: float = 1.0) -> Optional[str]:
    """Return None if the market passes every filter, else a short rejection reason."""
    if q is None:
        return "unparseable"
    if m.get("status") not in ("active", "open"):
        return f"status={m.get('status')}"
    if m.get("market_type", "binary") != "binary":
        return "not binary"
    if s.exclude_multivariate and (m.get("mve_collection_ticker") or series.upper().startswith("KXMVE")):
        return "multivariate"
    if series.upper() in {x.upper() for x in s.series_deny}:
        return f"series denied ({series})"
    cat = (category or "").lower()
    if s.category_allow and cat not in {c.lower() for c in s.category_allow}:
        return f"category not allowed ({category})"
    if cat and cat in {c.lower() for c in s.category_deny}:
        return f"category denied ({category})"
    if q.minutes_to_close > s.max_minutes_to_close:
        return f"closes in {q.minutes_to_close:.0f}m > {s.max_minutes_to_close:.0f}m"
    if q.minutes_to_close < s.min_minutes_to_close:
        return f"closes in {q.minutes_to_close:.1f}m < {s.min_minutes_to_close}m"
    if q.ask <= 0 or q.ask_size <= 0:
        return "no ask"
    if q.ask < s.min_price:
        return f"ask {q.ask:.4f} < {s.min_price}"
    if q.ask > s.max_price:
        return f"ask {q.ask:.4f} > {s.max_price}"
    if q.bid <= 0:
        return "one-sided book (no bid)"
    if q.spread > s.max_spread + 1e-9:
        return f"spread {q.spread:.4f} > {s.max_spread}"
    if q.ask_size < s.min_ask_depth:
        return f"thin ask ({q.ask_size:.0f} < {s.min_ask_depth:.0f})"
    if q.volume < s.min_volume:
        return f"volume {q.volume:.0f} < {s.min_volume:.0f}"
    if q.volume_24h < s.min_volume_24h:
        return f"24h volume {q.volume_24h:.0f} < {s.min_volume_24h:.0f}"
    if q.open_interest < s.min_open_interest:
        return f"open interest {q.open_interest:.0f} < {s.min_open_interest:.0f}"
    edge = 1.0 - q.ask - kalshi_fee(100, q.ask, fee_rate, fee_mult) / 100.0
    if edge < s.min_edge_after_fees:
        return f"max profit/contract after fees {edge:.4f} < {s.min_edge_after_fees}"
    return None


def rank_key(q: Quote) -> tuple:
    """Prefer the most-favored (highest ask = highest implied prob), then soonest close, then deepest book."""
    return (-q.ask, q.minutes_to_close, -q.ask_size)
