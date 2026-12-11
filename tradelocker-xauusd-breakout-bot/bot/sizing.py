"""Position sizing: lots from % risk and stop distance, honouring contract size / lot step / min / max."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal


@dataclass(frozen=True)
class InstrumentSpec:
    contract_size: float   # units (oz) per 1.00 lot -> API field `lotSize`
    lot_step: float        # API `lotStep`
    min_lot: float         # API `minLot`
    max_lot: float         # API `maxLot`


@dataclass(frozen=True)
class SizeResult:
    lots: float
    risk_amount: float      # intended risk in account currency
    actual_risk: float      # risk after rounding down to the lot step
    reason: str = ""


def compute_lots(balance: float, risk_pct: float, stop_distance: float, spec: InstrumentSpec,
                 max_lots_cap: float | None = None) -> SizeResult:
    """lots = (balance * risk_pct%) / (stop_distance * contract_size), rounded DOWN to lot_step.

    Assumes the instrument's quote currency equals the account currency (XAU/USD on a USD account);
    P/L per lot for a price move of 1.00 is `contract_size` account-currency units.
    Returns lots=0 (with reason) when even the minimum lot would exceed the intended risk.
    """
    if balance <= 0 or stop_distance <= 0 or spec.contract_size <= 0 or spec.lot_step <= 0:
        return SizeResult(0.0, 0.0, 0.0, "invalid inputs")
    risk_amount = balance * risk_pct / 100.0
    per_lot_risk = stop_distance * spec.contract_size
    raw = Decimal(str(risk_amount)) / Decimal(str(per_lot_risk))
    step = Decimal(str(spec.lot_step))
    lots = (raw / step).to_integral_value(rounding=ROUND_DOWN) * step
    if lots < Decimal(str(spec.min_lot)):
        return SizeResult(0.0, risk_amount, 0.0,
                          f"min lot {spec.min_lot} would risk {spec.min_lot * per_lot_risk:.2f} > allowed {risk_amount:.2f}")
    cap = Decimal(str(spec.max_lot))
    if max_lots_cap is not None:
        cap = min(cap, Decimal(str(max_lots_cap)))
    cap = (cap / step).to_integral_value(rounding=ROUND_DOWN) * step
    lots = min(lots, cap)
    lots_f = float(lots)
    return SizeResult(lots_f, risk_amount, lots_f * per_lot_risk)
