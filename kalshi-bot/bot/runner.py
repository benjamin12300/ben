"""Main loop: account snapshot -> safety rails -> scan -> filter -> size -> order (or log in dry-run)."""
from __future__ import annotations

import json
import logging
import time
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import Config
from .kalshi_client import KalshiClient, KalshiError, fnum
from .risk import DailyLossGuard, StateStore
from .sizing import size_order
from .strategy import check_filters, favored_quote, quote_from_orderbook, rank_key

log = logging.getLogger("kalshi.bot")


@dataclass
class Snapshot:
    cash: float
    equity: float
    open_exposure: float                       # cost basis of open positions
    tickers: set = field(default_factory=set)  # markets with an open position
    events: set = field(default_factory=set)   # events with an open position
    source: str = "live"


class LiveAccount:
    """Reads balance/positions from the authenticated API. Places real orders (demo or prod)."""

    def __init__(self, client: KalshiClient):
        self.c = client

    def snapshot(self) -> Snapshot:
        b = self.c.get_balance()
        positions, events = self.c.get_positions()
        exposure = sum(abs(fnum(p.get("market_exposure_dollars"))) for p in positions)
        tickers = {p["ticker"] for p in positions}
        events |= {t.rsplit("-", 1)[0] for t in tickers}
        return Snapshot(cash=b["balance"], equity=b["balance"] + b["portfolio_value"], open_exposure=exposure,
                        tickers=tickers, events=events, source=f"kalshi-{self.c.env}")

    def buy(self, q, contracts: int, tif: str) -> dict:
        r = self.c.create_order(q.ticker, q.side, contracts, q.ask, time_in_force=tif)
        return {"order_id": r.get("order_id"), "client_order_id": r.get("client_order_id"),
                "filled": fnum(r.get("fill_count")), "remaining": fnum(r.get("remaining_count"))}


class PaperAccount:
    """Dry-run bankroll kept in state/state.json. 'Fills' assume we lift the displayed ask (no slippage
    beyond the shown depth); settles positions from public market results. Never sends orders."""

    def __init__(self, client: KalshiClient, store: StateStore, start_balance: float, fee_rate: float):
        self.c, self.store, self.fee_rate = client, store, fee_rate
        p = store.data.setdefault("paper", {"cash": start_balance, "positions": [], "closed": []})
        self.p = p

    def settle(self) -> None:
        still = []
        for pos in self.p["positions"]:
            try:
                m = self.c.get_market(pos["ticker"])
            except KalshiError as e:
                log.warning("paper settle: %s", e)
                still.append(pos)
                continue
            result = (m.get("result") or "").lower()
            if result in ("yes", "no"):
                won = result == pos["side"]
                payout = pos["contracts"] * 1.0 if won else 0.0
                self.p["cash"] += payout
                pnl = payout - pos["cost"] - pos["fee"]
                self.p["closed"].append({**pos, "result": result, "pnl": round(pnl, 4),
                                         "settled_at": datetime.now(timezone.utc).isoformat()})
                log.info("PAPER SETTLED %s %s x%d -> result=%s pnl=%+.2f", pos["ticker"], pos["side"].upper(),
                         pos["contracts"], result, pnl)
            else:
                still.append(pos)
        self.p["positions"] = still
        self.store.save()

    def snapshot(self) -> Snapshot:
        self.settle()
        exposure = sum(p["cost"] for p in self.p["positions"])
        return Snapshot(cash=self.p["cash"], equity=self.p["cash"] + exposure, open_exposure=exposure,
                        tickers={p["ticker"] for p in self.p["positions"]},
                        events={p["event_ticker"] for p in self.p["positions"]}, source="paper")

    def buy(self, q, contracts: int, tif: str, fee: float) -> dict:
        cost = round(contracts * q.ask, 4)
        self.p["cash"] -= cost + fee
        self.p["positions"].append({"ticker": q.ticker, "event_ticker": q.event_ticker, "side": q.side,
                                    "contracts": contracts, "price": q.ask, "cost": cost, "fee": fee,
                                    "opened_at": datetime.now(timezone.utc).isoformat()})
        self.store.save()
        return {"order_id": "PAPER", "filled": contracts, "remaining": 0}


class Bot:
    def __init__(self, cfg: Config, client: KalshiClient, account, dry_run: bool = True,
                 store: Optional[StateStore] = None):
        self.cfg, self.c, self.account, self.dry_run = cfg, client, account, dry_run
        self.store = store or StateStore(cfg.bot.state_file)
        self.guard = DailyLossGuard(cfg.risk.max_daily_loss_pct, self.store)
        self.decisions_path = Path(cfg.bot.decisions_file) if cfg.bot.decisions_file else None

    def _decision(self, rec: dict) -> None:
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "mode": "dry-run" if self.dry_run else f"live-{self.c.env}", **rec}
        if self.decisions_path:
            self.decisions_path.parent.mkdir(parents=True, exist_ok=True)
            with self.decisions_path.open("a") as f:
                f.write(json.dumps(rec, default=str) + "\n")

    def scan(self, now: Optional[datetime] = None) -> tuple[list, Counter]:
        """Return (passing quotes sorted best-first with series info, Counter of rejection reasons)."""
        s, b = self.cfg.strategy, self.cfg.bot
        now = now or datetime.now(timezone.utc)
        t = int(now.timestamp())
        markets = self.c.list_markets_closing(t + int(s.min_minutes_to_close * 60),
                                              t + int(s.max_minutes_to_close * 60), s.exclude_multivariate)
        reasons: Counter = Counter()
        # first pass without category lists (no extra API calls), then look up series for survivors
        s_nocat = replace(s, category_allow=[], category_deny=[])
        passing = []
        for m in markets:
            q = favored_quote(m, now)
            series = m.get("event_ticker", "").split("-")[0]
            why = check_filters(m, q, s_nocat, None, series, b.fee_rate)
            if why is None:
                info = self.c.get_series_for_event(m["event_ticker"])
                cat, mult = info.get("category"), float(info.get("fee_multiplier") or 1.0)
                why = check_filters(m, q, s, cat, info.get("ticker") or series, b.fee_rate, mult)
                if why is None:
                    passing.append((q, m, cat, mult))
            reasons[_bucket(why)] += 1
            if why is not None and q is not None and s.min_price - 0.05 <= q.ask <= s.max_price + 0.02:
                self._decision({"ticker": m.get("ticker"), "decision": "skip", "reason": why,
                                "side": q.side, "ask": q.ask, "bid": q.bid, "ask_size": q.ask_size,
                                "mins_to_close": q.minutes_to_close, "volume": q.volume})
        passing.sort(key=lambda x: rank_key(x[0]))
        log.info("scan: %d markets closing in %s-%s min; %d pass filters; reasons=%s", len(markets),
                 s.min_minutes_to_close, s.max_minutes_to_close, len(passing), dict(reasons.most_common(8)))
        return passing, reasons

    def step(self, now: Optional[datetime] = None) -> dict:
        r, b = self.cfg.risk, self.cfg.bot
        snap = self.account.snapshot()
        allowed = self.guard.update(snap.equity, now)
        log.info("account[%s]: cash=$%.2f equity=$%.2f open_exposure=$%.2f positions=%d day_start=$%.2f%s",
                 snap.source, snap.cash, snap.equity, snap.open_exposure, len(snap.tickers),
                 self.guard.day_start_equity or 0, "" if allowed else "  ** DAILY LOSS STOP - no new entries **")
        passing, reasons = self.scan(now)
        result = {"candidates": [], "orders": [], "halted": not allowed, "scanned": sum(reasons.values())}
        held_t, held_e = set(snap.tickers), set(snap.events)
        exposure, n_pos, cash, orders = snap.open_exposure, len(snap.tickers), snap.cash, 0
        for q, m, cat, mult in passing:
            cand = {**q.to_dict(), "category": cat}
            result["candidates"].append(cand)
            def skip(reason):
                log.info("SKIP %s %s @%.4f: %s", q.ticker, q.side.upper(), q.ask, reason)
                self._decision({"ticker": q.ticker, "decision": "skip", "reason": reason, **cand})
            if not allowed:
                skip("daily loss stop active"); continue
            if q.ticker in held_t:
                skip("already hold this market"); continue
            if r.one_position_per_event and q.event_ticker in held_e:
                skip("already hold a market in this event"); continue
            if n_pos >= r.max_positions:
                skip(f"max_positions {r.max_positions} reached"); continue
            if orders >= b.max_orders_per_scan:
                skip("max_orders_per_scan reached"); continue
            try:  # re-price from the live order book (the /markets listing is cached for a few seconds)
                fresh = quote_from_orderbook(q, self.c.get_orderbook(q.ticker))
            except KalshiError as e:
                skip(f"orderbook error: {e}"); continue
            why = check_filters(m, fresh, self.cfg.strategy, cat, q.event_ticker.split("-")[0], b.fee_rate, mult)
            if why:
                skip(f"fails on fresh orderbook: {why}"); continue
            sz = size_order(snap.equity, fresh.ask, fresh.ask_size, exposure, r.per_trade_pct,
                            r.max_total_exposure_pct, r.max_contracts_per_trade, b.fee_rate, mult, cash)
            if sz.contracts < 1:
                skip(f"size 0: {sz.reason}"); continue
            plan = {"ticker": q.ticker, "title": q.title, "subtitle": fresh.subtitle, "side": fresh.side,
                    "limit": fresh.ask, "contracts": sz.contracts, "cost": sz.cost, "fee_est": sz.fee,
                    "max_profit": round(sz.contracts - sz.cost - sz.fee, 2), "max_loss": sz.total,
                    "mins_to_close": fresh.minutes_to_close, "size_capped_by": sz.reason, "category": cat}
            if self.dry_run:
                fill = self.account.buy(fresh, sz.contracts, b.time_in_force, sz.fee) \
                    if isinstance(self.account, PaperAccount) else {"order_id": None, "filled": 0}
                log.info("DRY-RUN would BUY %d %s %s @ $%.4f (cost $%.2f + fee ~$%.2f; win +$%.2f / lose -$%.2f; "
                         "closes in %.0fm) %s", sz.contracts, fresh.side.upper(), q.ticker, fresh.ask, sz.cost,
                         sz.fee, plan["max_profit"], plan["max_loss"], fresh.minutes_to_close, q.title)
                self._decision({"decision": "dry_run_buy", **plan, "paper_fill": fill})
            else:
                try:
                    fill = self.account.buy(fresh, sz.contracts, b.time_in_force)
                except KalshiError as e:
                    log.error("ORDER FAILED %s: %s", q.ticker, e)
                    self._decision({"decision": "order_error", **plan, "error": str(e)})
                    continue
                log.info("ORDER %s BUY %d %s @ $%.4f -> filled=%s remaining=%s order_id=%s", self.c.env.upper(),
                         sz.contracts, fresh.side.upper(), fresh.ask, fill.get("filled"), fill.get("remaining"),
                         fill.get("order_id"))
                self._decision({"decision": "order", **plan, **fill})
                if not fill.get("filled"):
                    continue
            result["orders"].append(plan)
            orders += 1
            n_pos += 1
            exposure += sz.cost
            cash -= sz.total
            held_t.add(q.ticker)
            held_e.add(q.event_ticker)
        if not passing:
            self._decision({"decision": "no_candidates", "scanned": result["scanned"],
                            "reasons": dict(reasons.most_common(10))})
        return result

    def run_forever(self) -> None:
        log.info("starting loop: dry_run=%s env=%s poll=%ss", self.dry_run, self.c.env, self.cfg.bot.poll_seconds)
        while True:
            try:
                self.step()
            except KalshiError as e:
                log.error("step failed: %s", e)
            except Exception:  # keep the loop alive; log the traceback
                log.exception("unexpected error in step")
            time.sleep(self.cfg.bot.poll_seconds)


def _bucket(why: Optional[str]) -> str:
    if why is None:
        return "PASS"
    for key in ("ask", "closes in", "spread", "thin ask", "volume", "24h volume", "open interest",
                "category", "series", "status", "one-sided", "no ask", "max profit"):
        if why.startswith(key):
            return {"ask": "price out of band"}.get(key, key)
    return why
