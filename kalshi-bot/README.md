# Kalshi "Favorites Near Close" Bot (demo-first)

A small Python bot for **Kalshi** (CFTC-regulated prediction market) that scans open markets and buys the **favored side
(YES or NO) when its ask is 90–97¢ and the market closes within 60 minutes**, then **holds to settlement**
(pays $1.00 if right, $0 if wrong). It defaults to **DRY-RUN on the DEMO exchange**: it logs what it would buy and never
sends an order until you pass `--no-dry-run`. Production (real money) is refused unless you also pass `--allow-live`.

> Not financial advice. This strategy wins small and loses big (see *Risks*). Run it on demo for a good while first.

## API used
Official Kalshi Trade API v2 (docs: <https://docs.kalshi.com>), plain `requests` + `cryptography`.

| | Base URL (default) | Also supported |
|---|---|---|
| demo | `https://demo-api.kalshi.co/trade-api/v2` | `https://external-api.demo.kalshi.co/trade-api/v2` |
| prod | `https://api.elections.kalshi.com/trade-api/v2` | `https://external-api.kalshi.com/trade-api/v2` |

(The docs now recommend the `external-api.*` hosts, but `external-api.kalshi.com` answered `403 ip_blocked` from the
build machine, so the shared hosts are the default and the client auto-falls back to the other host on `ip_blocked`.
Override with `KALSHI_BASE_URL`.) Endpoints used are listed at the top of `bot/kalshi_client.py`.

Auth = RSA-PSS (or Ed25519) signed headers `KALSHI-ACCESS-KEY`, `KALSHI-ACCESS-TIMESTAMP` (ms),
`KALSHI-ACCESS-SIGNATURE = base64(sign(timestamp + METHOD + path-without-query))`. Orders use **Create Order V2**
(`POST /portfolio/events/orders`; the legacy `/portfolio/orders` write endpoints now return 410). V2 quotes everything on
the YES leg: *buy NO at p* is sent as `side=ask, price=1-p`. Prices/counts are fixed-point strings.

## Setup
```bash
cd kalshi-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # then edit .env (only needed for --show-account / --no-dry-run)
```
`.env` (never commit it; read only from environment variables, never logged):

| Variable | Required | Meaning |
|---|---|---|
| `KALSHI_API_KEY_ID` | for orders | Key ID shown when you create the API key |
| `KALSHI_PRIVATE_KEY_PATH` | for orders | path to the private key file Kalshi gave you (PEM, RSA or Ed25519) |
| `KALSHI_PRIVATE_KEY` | alternative | the PEM text itself (`\n` for newlines); the path wins if both are set |
| `KALSHI_ENV` | no (default `demo`) | `demo` or `prod` (`prod` also needs `--allow-live`) |
| `KALSHI_BASE_URL` | no | override REST base URL |

### Create a DEMO API key (needed before `--no-dry-run`)
Demo and production are separate sites and keys are **not** shared.
1. Go to **<https://demo.kalshi.co>** and sign up / log in to a **demo** account (mock funds; Kalshi's guide:
   <https://help.kalshi.com/en/articles/13823775-creating-and-using-a-demo-account>).
2. Click your **profile picture / account icon (top right) → Account settings / Profile settings**
   (on demo: <https://demo.kalshi.co/account/profile>).
3. Find the **API Keys** section → **Create New API Key**. Ed25519 is the default; **choose RSA** if you want to match the
   older docs (this bot accepts both).
4. Kalshi shows the **Private Key (PEM)** and the **Key ID** once. The private key is **not stored by Kalshi and cannot be
   retrieved again**: copy it / save the downloaded file immediately (e.g. `~/kalshi-demo-key.txt`, `chmod 600`).
5. Put `KALSHI_API_KEY_ID=<Key ID>` and `KALSHI_PRIVATE_KEY_PATH=<path>` in `.env`, keep `KALSHI_ENV=demo`.
6. Verify (read-only): `python run_bot.py --show-account` → prints demo cash/equity/positions.

## Run
```bash
python run_bot.py --once --market-data-env prod   # dry-run scan of REAL prod prices; no key needed; paper bankroll
python run_bot.py --once                          # dry-run scan on KALSHI_ENV (demo has thin/odd markets)
python run_bot.py                                 # dry-run loop (every poll_seconds)
python run_bot.py --show-account                  # read-only credential check
python run_bot.py --no-dry-run                    # place real orders on the DEMO exchange (needs key)
python run_bot.py --no-dry-run --allow-live       # with KALSHI_ENV=prod: REAL MONEY - don't, until you trust it
python scripts/historical_check.py --days 3       # rough sanity check on recently settled markets (public data)
pytest -q                                         # unit tests
```
Without credentials a dry-run uses a **paper bankroll** (`bot.paper_balance`, kept in `state/state.json`; paper positions
are settled from public results). With credentials, dry-run reads your real demo balance/positions but still sends nothing.
`--market-data-env prod` is dry-run only; orders always go to `KALSHI_ENV`.
To reset the paper bankroll: delete `state/state.json`.

Logs: `logs/bot.log` (rotating); **every decision** (buy / skip + reason / no candidates) as JSON lines in
`logs/decisions.jsonl`.

## Strategy (plain words)
Each scan (default 60 s):
1. List open non-combo markets closing in `[min_minutes_to_close, max_minutes_to_close]` (2–60 min).
2. For each, the **favored side** is the one with the higher mid price; we want to buy it at its **ask**.
3. Filters (all configurable in `config.yaml`): ask in **[0.90, 0.97]**; spread ≤ 3¢ and a real bid (skips one-sided books);
   ≥ 25 contracts at the ask; lifetime volume ≥ 100 (plus optional 24h volume / open-interest floors); category
   allow/deny lists, series deny list; combos/parlays excluded; optional minimum profit after fees.
4. Survivors are ranked (highest implied probability, then soonest close, then deepest) and **re-priced from the live
   order book** just before ordering (the `/markets` list is cached for a few seconds); filters are re-checked.
5. **Sizing**: whole contracts so that cost + estimated fee ≤ `per_trade_pct` (2%) of equity, and total open cost basis
   ≤ `max_total_exposure_pct` (20%), and ≤ cash, ≤ ask depth, ≤ `max_contracts_per_trade`.
6. **Order**: limit order at the ask, `immediate_or_cancel` (any unfilled remainder is cancelled; nothing rests), with a
   unique `client_order_id`. **Hold to settlement** – the bot never sells.

## Safety rails
- Dry-run is the default; `--no-dry-run` to send orders; `KALSHI_ENV=demo` default; `prod` needs `--allow-live`.
- Max % of equity per trade, max total open exposure, max open positions, max orders per scan, hard contract cap.
- **Daily loss stop**: no new entries for the rest of the UTC day once equity is down `max_daily_loss_pct` (5%) vs the
  day's first reading (persisted in `state/state.json`, survives restarts).
- One position per event (outcomes inside an event are correlated – e.g. several BTC strikes), never the same market twice.
- Secrets only from the environment; the Credentials object redacts itself in logs/tracebacks; key-parse errors never echo key text.
- Order POSTs are never auto-retried on 5xx (avoids double orders); GETs retry with backoff on 429/5xx.

## Risks & caveats (important)
- **Payoff shape**: at 95¢ you risk 95¢ to make 5¢ (minus fees). You need to be right ~96% of the time just to break even
  after fees. A few losses erase many wins; one 20-contract loss at 97¢ costs $19.40 vs +$0.55 per win. The
  "90–97% favorite" is only as good as the market's calibration – late in a window prices often reflect a *very* real
  chance of a last-minute move (crypto/commodity strikes, "will X be above Y at time T").
- **Fees**: Kalshi's general taker fee ≈ `ceil(0.07 × C × P × (1−P))` to the cent (series can have a different multiplier;
  the bot reads `fee_multiplier` from the series and uses 1.0 if unknown). Small near 95¢ (~1¢/contract) but is a real
  fraction of a 3–5¢ profit. Check Kalshi's fee schedule; maker fees/rebates and settlement-day rules can differ.
- **Correlation**: many markets are different strikes of the same underlying (BTC/ETH/SOL/gold hourly). They win/lose together;
  `one_position_per_event` helps within an event but not across BTC and ETH moving together.
- **Execution**: dry-run assumes you fill at the shown ask. Real books can be thin or move; IOC may fill partially or not at all.
- **Settlement risk**: markets can resolve unexpectedly (data-source disputes, early close – `can_close_early`), and
  `close_time` isn't always the moment the outcome is knowable.
- **Demo ≠ real**: demo prices/behavior may not reflect real markets. Demo is for testing the plumbing, not validating edge.
- The unauthenticated paths (scan, paper account, signing, sizing, filters) are tested here. **Authenticated calls
  (balance, positions, order placement) have NOT been run against a live Kalshi server** – no credentials were available when
  this was built. They follow the docs (Create Order V2, balance, positions), but the first `--no-dry-run` on demo is the
  real test: start with a tiny `per_trade_pct` (e.g. 0.2) and watch `logs/bot.log`.
- Check Kalshi's eligibility/terms and your local rules before trading real money.

## Layout
```
config.yaml  .env.example  requirements.txt  run_bot.py
bot/   config.py  kalshi_client.py (signing, REST)  strategy.py (filters, fees)  sizing.py  risk.py  runner.py
tests/ test_signing.py  test_sizing.py  test_strategy.py  test_bot.py
scripts/historical_check.py   results/   logs/   state/
```
