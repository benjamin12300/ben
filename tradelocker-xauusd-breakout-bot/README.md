# TradeLocker XAU/USD Breakout Bot (demo-first)

A small Python bot that trades gold (**XAU/USD**) on **TradeLocker** with a Donchian/range-breakout strategy,
risking **1% of balance per trade**. It defaults to **DRY-RUN on the DEMO environment**: it logs signals and never
sends an order until you explicitly ask it to. Live trading is refused unless you pass `--allow-live`.

> Not financial advice. Backtests are not predictions. Run on demo for a good while first.

## API used
Direct REST calls (via `requests`) to TradeLocker's public Trading API, v2.11.0 — docs: <https://public-api.tradelocker.com/>
(demo base `https://demo.tradelocker.com/backend-api`, live base `https://live.tradelocker.com/backend-api`).
I did not use the official `tradelocker` PyPI package (<https://pypi.org/project/tradelocker/>, last release 0.56.2, Dec 2024)
because it pins old dependency versions (requests 2.32.2, PyJWT 2.8.0, …); its source was used as a cross-check of the
documented endpoints and column names. Endpoints used are listed at the top of `bot/tl_client.py`.

## Setup
```bash
cd tradelocker-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # then edit .env
```
`.env` (never commit it; credentials are read only from environment variables and never logged):

| Variable | Required | Meaning |
|---|---|---|
| `TL_EMAIL` | yes | your TradeLocker login email |
| `TL_PASSWORD` | yes | your TradeLocker password |
| `TL_SERVER` | yes | broker server name shown on the TradeLocker login screen |
| `TL_ENV` | no (default `demo`) | `demo` or `live` (`live` also needs `--allow-live`) |
| `TL_ACCOUNT_ID` / `TL_ACC_NUM` | no | choose a specific account (default: first account) |
| `TL_DEVELOPER_API_KEY` | no | TradeLocker developer-programme key (looser rate limits) |

## Run
```bash
python run_bot.py --list-accounts      # sanity check login; shows account id / accNum
python run_bot.py --once               # one dry-run iteration (logs the instrument spec it found)
python run_bot.py                      # dry-run loop: logs signals only, no orders
python run_bot.py --no-dry-run         # place real orders on the DEMO account
python run_bot.py --no-dry-run --allow-live   # LIVE money - only with TL_ENV=live; don't, until you trust it
```
Logs go to `logs/bot.log` (rotating) and the console. Daily-loss state is in `state/state.json`.

**Before the first `--no-dry-run`:** run `--once` and check the log line `Instrument XAUUSD ... lotSize=… lotStep=… minLot=…`.
Sizing assumes `lotSize` = ounces per 1.00 lot and a USD quote on a USD account (the bot refuses to run if the quote
currency differs from the account currency). If your broker's values look odd, set `risk.contract_size_override` etc.
Also confirm `symbol:` in `config.yaml` matches your broker's gold name (`XAUUSD`, `XAUUSD.`, `GOLD`…); if not found the bot
prints the gold-like names it sees.

## Strategy (plain words)
Evaluated only on **closed** candles (default 1H):
1. **Channel**: highest high / lowest low of the previous `lookback` (20) bars (the signal bar itself excluded).
2. **Long** when a bar closes above the channel high; **short** when it closes below the channel low.
3. **Stop-loss**: entry ∓ `atr_multiple` (1.5) × ATR(14) (`stop_mode: atr`), or the opposite side of the channel (`stop_mode: channel`,
   skipped if tighter than 0.5 ATR or wider than 3 ATR).
4. **Take-profit**: `r_multiple` (2R) × the stop distance.
5. **One position at a time.** Optional UTC session filter on entries (off by default).
6. Entry is a market order at the next tick after the bar closes, with SL/TP attached as absolute prices.

**Position size** = `balance × risk% ÷ (stop distance × contract size)`, rounded **down** to the lot step, then capped by
`maxLot` and `risk.max_lots`. If even the minimum lot would exceed the risk target, the trade is skipped.

## Safety rails
- Dry-run is the default (`bot.dry_run: true`); orders need `--no-dry-run`.
- Refuses `TL_ENV=live` unless `--allow-live`; invalid `TL_ENV` values are rejected; the base URL can't be overridden.
- Max open positions = 1 (hard cap in code; config can only lower it); position is re-checked right before sending an order.
- Max daily loss: once equity ≤ day-start balance − `max_daily_loss_pct` (3%, UTC day), no new entries until the next UTC day
  (persisted across restarts). Open positions keep their SL/TP.
- Skips entries when spread > `max_spread`, when sizing gives 0 lots, or when a late signal is no longer valid: the signal bar must still be the latest closed bar, price must still be beyond the breakout, and within `max_chase_atr` × ATR of the signal close. Stop, target, and size are always recalculated from the current price so risk stays `risk_pct`.
- After a machine pause/sleep, a wall-clock jump larger than `wake_jump_seconds` cuts the poll sleep short and the bot re-checks immediately.
- Exits after 10 consecutive API failures.

## Backtest
```bash
python backtest.py                          # defaults from config.yaml, Yahoo GC=F 1H, ~730 days
python backtest.py --timeframe 4H --stop-mode channel --session --spread 0.4
python backtest.py --source csv --csv my_xauusd_1h.csv     # columns: time,open,high,low,close
python backtest.py --source tradelocker     # needs demo credentials in env; pulls up to ~730 days of history
```
Uses the same strategy and sizing code as the bot. **Data caveat:** the default source is Yahoo `GC=F` (COMEX gold *futures*,
a proxy for spot XAU/USD — different prices around contract rolls, different session hours, no broker spread). Execution model:
entry at next bar open, spread cost configurable (default 0.30 USD/oz), stop assumed first if SL and TP both fit in one bar, no
swaps/commissions/slippage. Output files: `results/trades.csv`, `results/backtest_default.txt`, `results/backtest_variants.txt`.

## Tests / credential-free checks
```bash
python -m pytest -q                         # sizing, strategy, risk guard, config, API client (mocked HTTP), bot logic
python scripts/replay_dry_run.py --days 30  # replays recent gold candles through the real bot loop in dry-run
```

## Layout
```
config.yaml  .env.example  requirements.txt  run_bot.py  backtest.py
bot/{config,strategy,sizing,risk,tl_client,runner}.py
tests/  scripts/replay_dry_run.py  logs/  state/  data/  results/
```

## Known limitations
- Not yet exercised against a real TradeLocker account (no credentials were available when built); the HTTP client is
  unit-tested against mocked responses shaped like the documented schemas. First demo run may need small tweaks.
- Assumes history bar timestamps are bar-**open** times and `qty` is in lots (per the TradeLocker docs/recipe).
- Polling bot, not streaming: entries normally happen within ~`poll_seconds` of a bar close, or immediately after waking from a pause if the breakout is still valid on live prices.
- Netting/hedging account modes, partial closes, trailing stops, and break-even logic are not implemented.
