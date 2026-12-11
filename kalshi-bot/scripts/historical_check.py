#!/usr/bin/env python3
"""Rough historical sanity check of the strategy on recently SETTLED markets (public endpoints only).

For each settled market (last N days, volume >= min_volume) we pull 1-minute candlesticks for the window
[close - max_minutes, close - min_minutes] and "enter" at the FIRST minute where the favored side's ask is in
[min_price, max_price] with spread <= max_spread and a nonzero bid. Hold to settlement; one entry per event.
P&L per contract = payout - ask - taker fee.

LIMITATIONS (read before believing the numbers): candles give no order-book DEPTH, so fills at the shown ask are
assumed to be available; the volume filter uses final volume (mild look-ahead); only ~recent days are covered;
markets are heavily crypto/commodity hourly strikes, so outcomes are strongly correlated within a day.
It is a sanity check, NOT a backtest you should size real money from.

  python scripts/historical_check.py --days 3 --max-markets 1200
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bot.config import load_config  # noqa: E402
from bot.kalshi_client import KalshiClient, KalshiError, fnum  # noqa: E402
from bot.strategy import kalshi_fee  # noqa: E402


def ts(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def entry_for(m: dict, candles: list, cfg) -> dict | None:
    s = cfg.strategy
    close = ts(m["close_time"])
    for c in candles:
        t = c["end_period_ts"]
        mins = (close - t) / 60.0
        if mins > s.max_minutes_to_close or mins < s.min_minutes_to_close:
            continue
        ya = fnum((c.get("yes_ask") or {}).get("close_dollars"))
        yb = fnum((c.get("yes_bid") or {}).get("close_dollars"))
        if ya <= 0 or yb <= 0 or ya < yb:
            continue
        spread = ya - yb
        if spread > s.max_spread + 1e-9:
            continue
        no_ask, no_bid = 1 - yb, 1 - ya
        side, ask = ("yes", ya) if ya >= no_ask else ("no", no_ask)
        if side == "yes" and not (s.min_price <= ya <= s.max_price):
            continue
        if side == "no" and not (s.min_price <= no_ask <= s.max_price):
            continue
        return {"ticker": m["ticker"], "event": m["event_ticker"], "side": side, "ask": round(ask, 4),
                "mins_to_close": round(mins, 1), "result": m.get("result")}
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=3)
    ap.add_argument("--max-markets", type=int, default=1200)
    ap.add_argument("--env", default="prod", choices=["prod", "demo"])
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--out", default="results/historical_check.json")
    a = ap.parse_args()
    cfg = load_config(a.config)
    c = KalshiClient(env=a.env, allow_live=True)  # public data only; nothing is ever sent
    now = int(time.time())
    mk, cursor = [], None
    for _ in range(12):
        p = {"status": "settled", "limit": 1000, "mve_filter": "exclude", "min_settled_ts": now - int(a.days * 86400)}
        if cursor:
            p["cursor"] = cursor
        d = c._request("GET", "/markets", params=p)
        mk += d.get("markets") or []
        cursor = d.get("cursor")
        if not cursor or len(mk) > 6000:
            break
    mk = [m for m in mk if m.get("result") in ("yes", "no") and fnum(m.get("volume_fp")) >= cfg.strategy.min_volume]
    print(f"settled markets with volume>={cfg.strategy.min_volume:.0f}: {len(mk)}", file=sys.stderr)
    # spread the sample across the whole list (deterministic stride) rather than only the newest
    step = max(1, len(mk) // a.max_markets)
    mk = mk[::step][: a.max_markets]

    def fetch(m):
        close = ts(m["close_time"])
        series = m["event_ticker"].split("-")[0]
        try:
            d = c._request("GET", f"/series/{series}/markets/{m['ticker']}/candlesticks",
                           params={"start_ts": close - int((cfg.strategy.max_minutes_to_close + 2) * 60),
                                   "end_ts": close, "period_interval": 1})
            return m, d.get("candlesticks") or []
        except KalshiError:
            return m, None

    with ThreadPoolExecutor(6) as ex:
        fetched = list(ex.map(fetch, mk))
    entries, nodata = [], 0
    for m, cs in fetched:
        if cs is None:
            nodata += 1
            continue
        e = entry_for(m, cs, cfg)
        if e:
            entries.append(e)
    # one per event: the earliest-priced candidate by smallest mins_to_close is arbitrary; keep the highest ask
    best = {}
    for e in entries:
        k = e["event"]
        if k not in best or e["ask"] > best[k]["ask"]:
            best[k] = e
    trades = []
    for e in best.values():
        won = e["result"] == e["side"]
        fee = kalshi_fee(1, e["ask"], cfg.bot.fee_rate)  # per-contract (1-lot rounds up: pessimistic)
        fee_100 = kalshi_fee(100, e["ask"], cfg.bot.fee_rate) / 100.0  # realistic for ~100-lot orders
        pnl = (1.0 if won else 0.0) - e["ask"] - fee_100
        trades.append({**e, "won": won, "fee_per_contract": fee_100, "pnl": round(pnl, 4)})
    n = len(trades)
    wins = sum(t["won"] for t in trades)
    tot = sum(t["pnl"] for t in trades)
    stake = sum(t["ask"] for t in trades)
    by_series = defaultdict(lambda: [0, 0, 0.0])
    for t in trades:
        b = by_series[t["event"].split("-")[0]]
        b[0] += 1; b[1] += t["won"]; b[2] += t["pnl"]
    worst = min((t["pnl"] for t in trades), default=0)
    summary = {
        "settled_sampled": len(mk), "no_candle_data": nodata, "candidate_entries": len(entries),
        "trades_one_per_event": n, "wins": wins, "win_rate": round(wins / n, 4) if n else None,
        "avg_entry_price": round(stake / n, 4) if n else None,
        "net_pnl_per_contract_sum": round(tot, 3), "avg_pnl_per_trade_per_contract": round(tot / n, 4) if n else None,
        "roi_on_stake": round(tot / stake, 4) if stake else None, "worst_trade_per_contract": worst,
        "breakeven_win_rate_at_avg_price": round((stake / n + (sum(t['fee_per_contract'] for t in trades) / n)), 4) if n else None,
        "by_series": {k: {"n": v[0], "wins": v[1], "pnl": round(v[2], 2)} for k, v in sorted(by_series.items(), key=lambda kv: -kv[1][0])[:12]},
        "window_days": a.days, "env": a.env, "generated": datetime.now().isoformat(timespec="seconds"),
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": summary, "trades": trades}, indent=1))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
