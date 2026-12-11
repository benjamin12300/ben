#!/usr/bin/env python3
"""Backtest of the Donchian breakout strategy using the SAME strategy + sizing code as the live bot.

Data sources (config backtest.source / --source):
  yfinance    : Yahoo Finance GC=F (COMEX gold FUTURES, a PROXY for spot XAU/USD; no credentials).
                Yahoo only serves ~730 days of 1H data and ~60 days of 15m data.
  csv         : --csv file with columns time,open,high,low,close (time parseable, assumed UTC)
  tradelocker : TradeLocker /trade/history through your demo credentials (env vars), chunked.

Execution model (all configurable in config.yaml):
  * Signal on a closed bar; entry at the NEXT bar's open, long at open + spread/2, short at open - spread/2.
  * SL/TP checked on bar high/low; if both could be hit in one bar the STOP is assumed to hit first.
  * Data is treated as mid prices: longs exit on the bid (price - spread/2), shorts on the ask (price + spread/2),
    so one full spread is paid per round trip.
  * Lots computed with bot.sizing.compute_lots from current compounding equity (1% risk, lot step, min lot).
  * One position at a time. No swaps/commission/slippage. A trade still open at the end of data is dropped.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from bot.config import TIMEFRAME_SECONDS, Config, load_config
from bot.sizing import InstrumentSpec, compute_lots
from bot.strategy import add_indicators, build_plan, signal_from_row

YF_INTERVAL = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m", "1H": "1h", "4H": "1h", "1D": "1d"}


# ----------------------------------------------------------------------------- data
def _norm(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns=str.lower)[["open", "high", "low", "close"]].astype(float).dropna()
    df.index = pd.to_datetime(df.index, utc=True)
    return df[~df.index.duplicated()].sort_index()


def load_yfinance(cfg: Config) -> pd.DataFrame:
    import yfinance as yf
    tf = cfg.timeframe
    raw = yf.download(cfg.backtest.yf_ticker, period=cfg.backtest.yf_period, interval=YF_INTERVAL[tf],
                      progress=False, auto_adjust=False, multi_level_index=False)
    if raw.empty:
        raise SystemExit("Yahoo returned no data (try a shorter yf_period for small timeframes, e.g. 59d for 15m)")
    df = _norm(raw)
    if tf == "4H":
        df = df.resample("4h", origin="start_day").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    return df


def load_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    df.columns = [c.lower() for c in df.columns]
    tcol = "time" if "time" in df.columns else df.columns[0]
    df.index = pd.to_datetime(df.pop(tcol), utc=True)
    return _norm(df)


def load_tradelocker(cfg: Config) -> pd.DataFrame:
    from dotenv import load_dotenv
    from bot.tl_client import Credentials, TradeLockerClient
    load_dotenv()
    creds = Credentials.from_env()
    client = TradeLockerClient(creds, allow_live=False)  # history is read-only, but never touch live from here
    client.connect()
    ins = client.find_instrument(cfg.symbol)
    now = pd.Timestamp.now(tz="UTC")
    step = pd.Timedelta(seconds=TIMEFRAME_SECONDS[cfg.timeframe]) * 15000
    start, parts = now - pd.Timedelta(days=730), []
    while start < now:
        end = min(start + step, now)
        parts.append(client.history(ins, cfg.timeframe, int(start.timestamp() * 1000), int(end.timestamp() * 1000)))
        start = end
    return _norm(pd.concat(parts))


# ----------------------------------------------------------------------------- simulation
def run_backtest(df: pd.DataFrame, cfg: Config) -> tuple[pd.DataFrame, pd.Series]:
    bt, s = cfg.backtest, cfg.strategy
    spec = InstrumentSpec(bt.contract_size, bt.lot_step, bt.min_lot, 1e9)
    half = bt.spread / 2.0
    ind = add_indicators(df, s)
    idx = ind.index
    o, h, l, c = (ind[k].to_numpy() for k in ("open", "high", "low", "close"))
    equity = bt.initial_balance
    trades, eq_points = [], [(idx[0], equity)]
    skipped = {"size_zero": 0, "plan_rejected": 0}
    i = s.lookback + s.atr_period + 1
    n = len(ind)
    while i < n - 1:
        sig = signal_from_row(idx[i], ind.iloc[i], s)
        if sig is None:
            i += 1
            continue
        j = i + 1                                          # entry bar
        entry = o[j] + half if sig.side == "buy" else o[j] - half
        plan = build_plan(sig, entry, s)
        if plan is None:
            skipped["plan_rejected"] += 1
            i += 1
            continue
        size = compute_lots(equity, cfg.risk.risk_pct, plan.stop_distance, spec, cfg.risk.max_lots)
        if size.lots <= 0:
            skipped["size_zero"] += 1
            i += 1
            continue
        exit_px, exit_k, reason = None, None, None
        for k in range(j, n):
            if plan.side == "buy":
                hit_sl, hit_tp = l[k] - half <= plan.stop, h[k] - half >= plan.take_profit   # exit on bid
            else:
                hit_sl, hit_tp = h[k] + half >= plan.stop, l[k] + half <= plan.take_profit   # exit on ask
            if hit_sl or hit_tp:
                exit_px, exit_k = (plan.stop, k) if hit_sl else (plan.take_profit, k)
                reason = "SL" if hit_sl else "TP"
                break
        if exit_px is None:                                # still open at end of data: dropped
            break
        # Data is treated as mid prices: entry already paid half the spread, and the exit triggers above
        # are evaluated on bid/ask, so exits at the SL/TP level already include the other half.
        pnl_oz = (exit_px - plan.entry) if plan.side == "buy" else (plan.entry - exit_px)
        pnl = pnl_oz * size.lots * spec.contract_size
        r_mult = pnl_oz / plan.stop_distance
        equity += pnl
        trades.append({
            "entry_time": idx[j], "exit_time": idx[exit_k], "side": plan.side, "lots": size.lots,
            "entry": plan.entry, "exit": exit_px, "stop": plan.stop, "tp": plan.take_profit, "reason": reason,
            "pnl_usd": pnl, "r": r_mult, "equity": equity,
        })
        eq_points.append((idx[exit_k], equity))
        i = exit_k + 1
    tr = pd.DataFrame(trades)
    tr.attrs["skipped"] = skipped
    return tr, pd.Series([v for _, v in eq_points], index=[t for t, _ in eq_points])


def summarize(tr: pd.DataFrame, eq: pd.Series, df: pd.DataFrame, cfg: Config) -> str:
    lines = []
    lines.append(f"Data range      : {df.index[0]:%Y-%m-%d %H:%M} -> {df.index[-1]:%Y-%m-%d %H:%M} UTC ({len(df)} {cfg.timeframe} bars)")
    if tr.empty:
        lines.append("Trades          : 0")
        return "\n".join(lines)
    wins, losses = tr[tr.pnl_usd > 0], tr[tr.pnl_usd <= 0]
    gp, gl = wins.pnl_usd.sum(), -losses.pnl_usd.sum()
    pf = gp / gl if gl > 0 else float("inf")
    peak = eq.cummax()
    dd = ((eq - peak) / peak).min() * 100
    dd_usd = (eq - peak).min()
    first, last = df.index[0], tr.exit_time.iloc[-1]
    lines += [
        f"Trades          : {len(tr)}  (long {int((tr.side=='buy').sum())}, short {int((tr.side=='sell').sum())})",
        f"Win rate        : {len(wins)/len(tr)*100:.1f}%  ({len(wins)} wins / {len(losses)} losses)",
        f"Profit factor   : {pf:.2f}  (gross profit {gp:,.2f} / gross loss {gl:,.2f} USD)",
        f"Avg R per trade : {tr.r.mean():+.3f} R   (net of spread)",
        f"Net P/L         : {eq.iloc[-1]-cfg.backtest.initial_balance:+,.2f} USD  ({(eq.iloc[-1]/cfg.backtest.initial_balance-1)*100:+.1f}%)  "
        f"start {cfg.backtest.initial_balance:,.0f} -> end {eq.iloc[-1]:,.2f}",
        f"Max drawdown    : {dd:.2f}%  ({dd_usd:,.2f} USD)  [closed-trade equity curve]",
        f"Exits           : TP {int((tr.reason=='TP').sum())}, SL {int((tr.reason=='SL').sum())}",
        f"Skipped signals : {tr.attrs['skipped']}",
    ]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--source", choices=["yfinance", "csv", "tradelocker"])
    ap.add_argument("--csv")
    ap.add_argument("--period", help="override yfinance period, e.g. 730d")
    ap.add_argument("--timeframe", help="override timeframe, e.g. 1H")
    ap.add_argument("--stop-mode", choices=["atr", "channel"])
    ap.add_argument("--lookback", type=int)
    ap.add_argument("--session", action="store_true", help="enable the UTC session filter from config")
    ap.add_argument("--spread", type=float)
    ap.add_argument("--save-trades", default="results/trades.csv")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    if args.period: cfg.backtest.yf_period = args.period
    if args.timeframe: cfg.timeframe = args.timeframe
    if args.stop_mode: cfg.strategy.stop_mode = args.stop_mode
    if args.lookback: cfg.strategy.lookback = args.lookback
    if args.session: cfg.strategy.session_filter.enabled = True
    if args.spread is not None: cfg.backtest.spread = args.spread
    source = args.source or cfg.backtest.source

    if source == "yfinance":
        df, label = load_yfinance(cfg), f"Yahoo Finance {cfg.backtest.yf_ticker} (gold FUTURES, proxy for spot XAU/USD)"
    elif source == "csv":
        if not args.csv: raise SystemExit("--csv required")
        df, label = load_csv(args.csv), f"CSV {args.csv}"
    else:
        df, label = load_tradelocker(cfg), f"TradeLocker history for {cfg.symbol}"

    tr, eq = run_backtest(df, cfg)
    s = cfg.strategy
    print("=" * 78)
    print(f"Source          : {label}")
    print(f"Timeframe       : {cfg.timeframe} | Donchian {s.lookback} | ATR {s.atr_period} | stop {s.stop_mode}"
          f"{' x'+str(s.atr_multiple) if s.stop_mode=='atr' else ''} | TP {s.r_multiple}R | risk {cfg.risk.risk_pct}%/trade"
          f" | session filter {'on %02d-%02d UTC' % (s.session_filter.start_hour_utc, s.session_filter.end_hour_utc) if s.session_filter.enabled else 'off'}")
    print(f"Cost model      : spread {cfg.backtest.spread} USD/oz round trip, contract {cfg.backtest.contract_size} oz/lot, lot step {cfg.backtest.lot_step}")
    print(summarize(tr, eq, df, cfg))
    print("=" * 78)
    if not tr.empty and args.save_trades:
        Path(args.save_trades).parent.mkdir(parents=True, exist_ok=True)
        tr.to_csv(args.save_trades, index=False)
        print(f"Trades written to {args.save_trades}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
