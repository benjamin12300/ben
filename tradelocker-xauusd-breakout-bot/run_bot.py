#!/usr/bin/env python3
"""Entry point.   python run_bot.py [--config config.yaml] [--no-dry-run] [--allow-live] [--once] [--list-accounts]

Default is DRY-RUN on the DEMO environment: signals are logged, no orders are sent.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv

from bot.config import load_config
from bot.runner import Bot, LiveBroker
from bot.tl_client import Credentials, LiveNotAllowed, TradeLockerClient, TradeLockerError


def setup_logging(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3)
    fh.setFormatter(fmt)
    root.addHandler(fh)
    # When stdout is a TTY, also log to the console. When launched under nohup with
    # stdout redirected to the same log file, skip this to avoid duplicate lines.
    if sys.stdout.isatty():
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        root.addHandler(sh)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--no-dry-run", action="store_true", help="actually place orders (on the env in TL_ENV)")
    ap.add_argument("--allow-live", action="store_true", help="REQUIRED to run against TL_ENV=live. Real money.")
    ap.add_argument("--once", action="store_true", help="run a single iteration and exit")
    ap.add_argument("--list-accounts", action="store_true", help="print your accounts (id/accNum) and exit")
    args = ap.parse_args(argv)

    load_dotenv()
    cfg = load_config(args.config)
    setup_logging(cfg.bot.log_file)
    log = logging.getLogger("tlbot")

    try:
        creds = Credentials.from_env()
        client = TradeLockerClient(creds, allow_live=args.allow_live)
        if args.list_accounts:
            for a in client.list_accounts():
                print({k: v for k, v in a.items() if k != "name"})
            return 0
        if creds.env == "live":
            log.warning("*** LIVE ENVIRONMENT ENABLED via --allow-live ***")
        client.connect()
        dry = cfg.bot.dry_run and not args.no_dry_run
        if args.no_dry_run:
            dry = False
        bot = Bot(cfg, LiveBroker(client, cfg), dry_run=dry)
        if args.once:
            log.info("result: %s", bot.step())
        else:
            bot.run_forever()
    except LiveNotAllowed as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2
    except TradeLockerError as e:
        log.error("%s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
