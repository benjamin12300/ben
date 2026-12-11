# Adaptive AI Gold bot - TradeLocker live runner (DEMO)

Port of `../adaptive_ai_gold_bot.py` (AdaptiveAIGoldStrategy) to the
TradeLocker REST API. Runs on M15 XAUUSD, closed bars only. Demo account only.

Files
- `strategy_core.py`  strategy logic (params copied 1:1; tests prove bar-by-bar equality with Backtrader)
- `indicators.py`     EMA/ATR/ADX/DI/RSI/MACD/BB with Backtrader's exact seeding
- `tlapi.py`          raw REST client: token refresh, 401 re-auth, 429/5xx backoff, orders never auto-resent
- `runner.py`         main loop; `supervise.sh` restarts with backoff (stops on exit 0 or 3)
- `config_demo.json`  active config; `config_live.json` DISABLED (see below)
- `logs/runner.log`, `logs/decisions.jsonl` (rotated 5MB x10), `logs/supervisor.out`
- `status.json`       last bar, regime, score, open position, daily P/L
- `state/state_demo.json`  adaptive memory + open-trade plan (survives restarts; no secrets)

Commands
- One dry-run cycle (no orders):  `TL_EMAIL=... ./venv/bin/python runner.py --once`
- Start (demo):  `TL_EMAIL=... ./start.sh`      (TL_PASSWORD must be in env; never written to disk)
- Kill switch:   `./stop.sh` (or `touch STOP`) - stops new trades and exits; open positions keep server SL/TP
- Tests: `./venv/bin/python -m unittest tests/test_runner.py` and `<python-with-backtrader> tests/test_vs_backtrader.py`

How live trading differs from the backtest
- SL and TP are server-side (attached to the market order, then re-anchored to the fill price), so they
  trigger intrabar; the backtest checked them on bar closes. Breakeven (+1R) and the ATR trail are
  applied by modifying the position SL after each closed bar. Lots = 1% of balance, floored to lot step,
  capped at 0.10; below 0.01 the trade is skipped and logged (SKIP_MIN_LOT).

LIVE account (DISABLED)
`config_live.json` has `"enabled": false`. A live run needs all of: enabled=true in that file,
`--mode live --config config_live.json --i-confirm-live`, and env `LIVE_ENABLED=1`. start.sh refuses
live arguments. Only with Benjamin's explicit OK, after demo testing. No profit is promised.
