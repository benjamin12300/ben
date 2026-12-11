#!/usr/bin/env python3
"""Kalshi favorites-near-close bot.

  python run_bot.py --once                 # one dry-run scan (no credentials needed: public data + paper bankroll)
  python run_bot.py                        # dry-run loop
  python run_bot.py --show-account         # check credentials: balance + open positions (read-only)
  python run_bot.py --no-dry-run           # place real orders on the DEMO exchange (needs API key)
  python run_bot.py --no-dry-run --allow-live   # with KALSHI_ENV=prod: REAL MONEY

Default is DRY-RUN on DEMO. KALSHI_ENV=prod is refused without --allow-live.
"""
from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv

from bot.config import load_config
from bot.kalshi_client import (KalshiClient, KalshiError, LiveNotAllowed, MissingCredentials, Credentials,
                               resolve_env)
from bot.risk import StateStore
from bot.runner import Bot, LiveAccount, PaperAccount


def setup_logging(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3)
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stdout.isatty():
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root.addHandler(sh)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--no-dry-run", action="store_true", help="actually place orders (on KALSHI_ENV, default demo)")
    ap.add_argument("--allow-live", action="store_true", help="REQUIRED for KALSHI_ENV=prod. Real money.")
    ap.add_argument("--once", action="store_true", help="run a single scan and exit")
    ap.add_argument("--paper", action="store_true", help="dry-run with the paper bankroll even if a key is set")
    ap.add_argument("--market-data-env", choices=["demo", "prod"],
                    help="dry-run only: read public market data from this env (e.g. prod for real prices, no key)")
    ap.add_argument("--show-account", action="store_true", help="print balance and open positions, then exit")
    args = ap.parse_args(argv)

    load_dotenv()
    cfg = load_config(args.config)
    setup_logging(cfg.bot.log_file)
    log = logging.getLogger("kalshi")
    dry = not args.no_dry_run
    try:
        env = resolve_env()
        if args.market_data_env:
            if not dry:
                raise KalshiError("--market-data-env is for dry-run only; orders always go to KALSHI_ENV")
            env = args.market_data_env
        creds = None
        try:
            creds = Credentials.from_env()
        except MissingCredentials:
            if args.no_dry_run or args.show_account:
                raise
        # Public market data on prod needs no --allow-live in dry-run (nothing is ever sent there).
        allow = args.allow_live or (dry and args.market_data_env == "prod")
        if args.market_data_env and creds is not None and args.market_data_env != resolve_env():
            creds = None  # keys are environment-specific; use the paper bankroll
        client = KalshiClient(env=env, creds=creds, allow_live=allow)
        if env == "prod" and not dry:
            log.warning("*** PRODUCTION (REAL MONEY) ENABLED via --allow-live ***")
        if args.show_account:
            acct = LiveAccount(client).snapshot()
            print(f"env={client.env} cash=${acct.cash:.2f} equity=${acct.equity:.2f} "
                  f"open_exposure=${acct.open_exposure:.2f} positions={sorted(acct.tickers)}")
            return 0
        store = StateStore(cfg.bot.state_file)
        if creds is None or args.paper:
            account = PaperAccount(client, store, cfg.bot.paper_balance, cfg.bot.fee_rate)
        else:
            account = LiveAccount(client)
        log.info("mode=%s env=%s base=%s account=%s", "DRY-RUN" if dry else "LIVE-ORDERS", client.env,
                 client.base_url, type(account).__name__)
        bot = Bot(cfg, client, account, dry_run=dry, store=store)
        if args.once:
            res = bot.step()
            print(f"scanned={res['scanned']} candidates={len(res['candidates'])} "
                  f"{'would-buy' if dry else 'orders'}={len(res['orders'])} halted={res['halted']}")
            for o in res["orders"]:
                print(f"  BUY {o['contracts']} {o['side'].upper()} {o['ticker']} @ ${o['limit']:.4f} "
                      f"cost ${o['cost']:.2f} fee~${o['fee_est']:.2f} win +${o['max_profit']:.2f} "
                      f"lose -${o['max_loss']:.2f} closes in {o['mins_to_close']:.0f}m | {o['title']} {o['subtitle']}")
        else:
            bot.run_forever()
    except LiveNotAllowed as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    except KalshiError as e:
        log.error("%s", e)
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
