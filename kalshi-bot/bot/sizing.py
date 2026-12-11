"""Contract sizing for binary contracts. Max loss of a bought contract = its cost (price + fee)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .strategy import kalshi_fee


@dataclass
class SizeResult:
    contracts: int
    cost: float        # contracts * price
    fee: float         # estimated taker fee
    reason: str = ""   # why 0, or what capped the size

    @property
    def total(self) -> float:
        return round(self.cost + self.fee, 4)


def size_order(equity: float, price: float, ask_size: float, open_exposure: float,
               per_trade_pct: float, max_total_exposure_pct: float, max_contracts: int,
               fee_rate: float = 0.07, fee_mult: float = 1.0, cash_available: float | None = None) -> SizeResult:
    """Largest whole-contract count whose cost+fee fits ALL of:
       per-trade budget (equity * per_trade_pct%), remaining exposure budget
       (equity * max_total_exposure_pct% - open_exposure), cash available, book depth at the ask, hard cap."""
    if equity <= 0 or not (0 < price < 1):
        return SizeResult(0, 0.0, 0.0, "no equity / bad price")
    per_trade = equity * per_trade_pct / 100.0
    room = equity * max_total_exposure_pct / 100.0 - open_exposure
    budget = min(per_trade, room, cash_available if cash_available is not None else per_trade)
    caps = {"per-trade %": per_trade, "exposure cap": room}
    if cash_available is not None:
        caps["cash"] = cash_available
    limiter = min(caps, key=caps.get)
    if budget <= 0:
        return SizeResult(0, 0.0, 0.0, f"{limiter} exhausted")
    n = min(int(math.floor(budget / price + 1e-9)), int(ask_size), int(max_contracts))
    capped_by = limiter
    if n == int(ask_size) and ask_size < budget / price:
        capped_by = "book depth"
    if n == int(max_contracts) and max_contracts < budget / price:
        capped_by = "max_contracts_per_trade"
    # shrink until cost + fee fits the budget (fee is rounded up per order)
    while n > 0 and n * price + kalshi_fee(n, price, fee_rate, fee_mult) > budget + 1e-9:
        n -= 1
    if n <= 0:
        return SizeResult(0, 0.0, 0.0, f"budget ${budget:.2f} < 1 contract at {price:.4f}+fee")
    return SizeResult(n, round(n * price, 4), kalshi_fee(n, price, fee_rate, fee_mult), capped_by)
