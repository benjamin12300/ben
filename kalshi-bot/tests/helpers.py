from datetime import datetime, timedelta, timezone

NOW = datetime(2026, 11, 27, 12, 0, 0, tzinfo=timezone.utc)


def market(**kw):
    """A /markets row: YES ask 0.06/bid 0.05 => NO is the 94c favorite (NO ask 0.95, NO bid 0.94)."""
    close = (NOW + timedelta(minutes=kw.pop("mins", 30))).strftime("%Y-%m-%dT%H:%M:%SZ")
    m = {
        "ticker": "KXTEST-26NOV2713-T100", "event_ticker": "KXTEST-26NOV2713", "title": "Test?",
        "status": "active", "market_type": "binary", "close_time": close,
        "yes_ask_dollars": "0.0600", "yes_bid_dollars": "0.0500", "yes_ask_size_fp": "500.00",
        "yes_bid_size_fp": "400.00", "no_ask_dollars": "0.9500", "no_bid_dollars": "0.9400",
        "volume_fp": "5000.00", "volume_24h_fp": "3000.00", "open_interest_fp": "900.00",
        "yes_sub_title": "$100 or above", "no_sub_title": "$100 or above",
    }
    m.update(kw)
    return m
