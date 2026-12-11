#!/usr/bin/env python3
"""Credential-free dry run: replays recent gold candles (Yahoo GC=F) through the real Bot loop
bar by bar with a fake broker in DRY-RUN mode, and prints every logged signal.

    python scripts/replay_dry_run.py [--days 30]
"""
import argparse
import logging
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backtest import load_yfinance  # noqa: E402
from bot.config import load_config  # noqa: E402
from bot.runner import Bot  # noqa: E402
from bot.risk import DailyLossGuard  # noqa: E402
from tests.helpers import FakeBroker  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--config", default="config.yaml")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
    cfg = load_config(a.config)
    df = load_yfinance(cfg)
    start = df.index[-1] - pd.Timedelta(days=a.days)
    broker = FakeBroker(df.iloc[:100])
    bot = Bot(cfg, broker, dry_run=True, guard=DailyLossGuard(cfg.risk.max_daily_loss_pct, None))
    tf = pd.Timedelta(seconds=cfg.timeframe_seconds)
    counts = {}
    for ts in df.index[df.index >= start]:
        window = df.loc[:ts]
        broker._bars = window
        last = window.iloc[-1].close
        broker.bid_, broker.ask_ = last - 0.15, last + 0.15
        res = bot.step((ts + tf + pd.Timedelta(seconds=5)).to_pydatetime())
        counts[res] = counts.get(res, 0) + 1
    print("\nstep outcomes:", counts)
    print("orders placed:", len(broker.orders), "(must be 0 in dry-run)")


if __name__ == "__main__":
    main()
