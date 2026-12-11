# Benjamin's trading code (backup)

Backup of the TradingView indicators/strategies and TradeLocker / Kalshi trading bots.
No credentials are stored here. Bots read logins and API keys only from environment variables
(see each project's `.env.example`). Fill in the `YOUR_...` placeholders with your own values.

> Not financial advice. Backtest results are history only and do not predict future results.

## Projects

| Folder | What it is | Platform |
|---|---|---|
| `structure-sniper/` | Structure Sniper: indicator, strategy and bot rebuilt from the "Nexus 20 ProFound Ultimate" TikTok videos (original code) | TradingView Pine v5 + TradeLocker Bot Studio |
| `nexus-structure/` | The same rebuild under its original "Nexus-style Structure" names | TradingView Pine v5 + TradeLocker Bot Studio |
| `gold-breakout/` | Gold Breakout + ATR indicator (non-repainting) | TradingView Pine v5 |
| `smart-signals/` | Smart Signals indicator (Buy/Sell + session liquidity) and its Python port | TradingView Pine v5 + TradeLocker Bot Studio |
| `luxsignals/` | "Signal Pro: Stop Box & Targets" (LuxSignals-style signals with stop box and TP1-TP4) and its Python port | TradingView Pine v5 + TradeLocker Bot Studio |
| `tradelocker-gold-bot/` | High Win Rate Gold bot (trend-filtered RSI pullback) | TradeLocker Bot Studio |
| `genesisfx-gold-bot/` | Adaptive AI Gold bot (Bot Studio) plus a REST live runner for the Genesis FX TradeLocker accounts | TradeLocker Bot Studio + Python REST runner |
| `tradelocker-xauusd-breakout-bot/` | XAU/USD Donchian breakout bot, demo-first, 1% risk | Python, TradeLocker REST API |
| `kalshi-bot/` | Buys high-probability favorites near close, demo-first | Python, Kalshi API |
| `prime-wave-oscillator/` | Prime Wave Oscillator [Fur Flying] | TradingView Pine v5 |
| `data/` | Shared gold 1-hour history (`gc_1h_utc.csv`, Yahoo GC=F) used by several backtests | - |

## structure-sniper/
- `structure_sniper_indicator.pine`: Pine v5 indicator (BUY/SELL labels with SL/TP and lots, structure labels, dashboard, alerts).
- `structure_sniper_strategy.pine`: Pine v5 `strategy()` version for the TradingView Strategy Tester.
- `structure_sniper_bot.py`: TradeLocker Bot Studio bot (Python/Backtrader).
- `nexus_structure_bot.py`: symlink to `structure_sniper_bot.py`, so the backtest scripts (which import `nexus_structure_bot`) run unchanged.
- `README.md`: rules, install steps, backtest table.
- `backtest/`: `run_bt.py`, `final_results.py`, `results_all_variants.csv`, `results_summary.txt`.
- `data/`: GC=F history (1m, 5m, 15m, 1h, 1d) and `fetch.py` to download it again.

Backtest (from `README.md`; gold futures GC=F, 1% risk, $10,000 start, default settings, $0.30 spread):

| Timeframe | Period | Trades | Win rate | Profit factor | Net | Max drawdown |
|---|---|---|---|---|---|---|
| 1 hour | Jul 2024 - Dec 2026 | 203 | 39.9% | 1.37 | +43.9% | 11.0% |
| 15 minute | Oct - Dec 2026 | 75 | 32.0% | 0.96 | -2.0% | 13.9% |
| 5 minute | Oct - Dec 2026 | 128 | 29.7% | 0.86 | -11.7% | 20.4% |
| 1 minute | Dec 4 - 11, 2026 | 18 | 27.8% | 0.81 | -2.3% | 6.1% |

All variants are in `backtest/results_summary.txt`.

## nexus-structure/
- `nexus_structure_indicator.pine`, `nexus_structure_strategy.pine`, `nexus_structure_bot.py`.
- These are the earlier copies of the Structure Sniper files. The indicator and strategy differ only in the script title; the bot is byte-identical to `structure_sniper_bot.py`. The backtests above apply to them too.

## gold-breakout/
- `gold_breakout.pine`: Pine v5 overlay. Breakout of the prior N-bar channel, ATR stop, R-multiple target, optional 200 EMA filter, on-chart stats table. No saved backtest results.

## smart-signals/
- `smart_signals.pine`: Pine v5 indicator, SuperTrend-style Buy/Sell plus Asia/London liquidity sweeps.
- `smart_signals_bot.py`: Python/Backtrader port for TradeLocker Bot Studio.
- `backtest/run_backtest.py`: backtest harness (reads `backtest/gc_1h_utc.csv`, a link to `data/`). No saved result files.

## luxsignals/
- `stop_box_targets.pine`: Pine v5 "Signal Pro: Stop Box & Targets" with stop box, TP1-TP4, breakeven and a built-in simulated backtest table.
- `stop_box_targets_bot.py`: Python/Backtrader companion for TradeLocker Bot Studio.
- `backtest/`: `run_backtest.py`, `dbg.py` (read `backtest/gc_1h_utc.csv`, a link to `data/`).
- No saved backtest result files.

## tradelocker-gold-bot/
- `high_winrate_bot.py`: TradeLocker Bot Studio bot. Buys dips / sells spikes with RSI(3) in the direction of the 100 EMA trend, small target (0.4 ATR), wide stop (8 ATR), 48-bar time exit.
- `backtest/`: `run_hw.py`, `run_hw2.py`, `hw/sim.py`, `hw/nb.py`, `hw/search.py`; `backtest/gc_1h_utc.csv` and `test/gc_1h_utc.csv` link to `data/`. No saved result files.

## genesisfx-gold-bot/
- `adaptive_ai_gold_bot.py`: Adaptive AI Gold bot for TradeLocker Bot Studio (regime detection, confluence score, adaptive risk after losses, daily limits). The header comment is its README.
- `backtest/`: research scripts (`bt_run.py`, `grid*.py`, `ablate.py`, `bymonth.py`, `final.py`, ...). They read `../../data/gc_1h_utc.csv`.
- `live-runner/`: the same strategy ported to the TradeLocker REST API (M15 XAUUSD), with demo config, live watch-only config, start/stop/supervisor scripts, alert notifier and tests.
  - Login: set `TL_EMAIL` and `TL_PASSWORD` in the environment. Account ids in the configs are placeholders (`YOUR_DEMO_ACCOUNT_ID`, `YOUR_LIVE_ACCOUNT_ID`).
  - Notifier: set `ALERT_WEBHOOK_URL` and `ALERT_WEBHOOK_SECRET` in the environment.
- No saved backtest result files for this bot.

## tradelocker-xauusd-breakout-bot/
- Standalone Python bot using TradeLocker's public REST API. Donchian 20 breakout, ATR stop, 2R target, 1% risk. Dry-run on demo by default.
- `README.md`, `config.yaml`, `.env.example`, `run_bot.py`, `backtest.py`, `bot/`, `tests/`, `scripts/`, `results/`.

Backtest (from `results/backtest_default.txt`; Yahoo GC=F 1H, Jul 7 2024 - Nov 26 2026, $10,000 start, 1% risk):
536 trades, win rate 34.3%, profit factor 1.03, net +$1,019.93 (+10.2%), max drawdown -18.62%.

Variants (from `results/backtest_variants.txt`):

| Variant | Trades | Win rate | Profit factor | Net | Max drawdown |
|---|---|---|---|---|---|
| 1H, session filter 07-20 UTC | 438 | 34.2% | 1.03 | +6.9% | -23.12% |
| 1H, channel stop | 38 | 47.4% | 1.73 | +13.9% | -3.32% |
| 4H | 155 | 42.6% | 1.53 | +45.1% | -7.92% |
| 15m (59 days) | 183 | 29.5% | 0.82 | -19.2% | -23.61% |

## kalshi-bot/
- Python bot for Kalshi: buys the favored side at 90-97c when a market closes within 2-60 minutes, holds to settlement. Dry-run by default.
- `README.md`, `config.yaml`, `.env.example`, `run_bot.py`, `bot/`, `tests/`, `scripts/historical_check.py`, `results/`.
- Historical check (from `results/historical_check.json`; 3 days of settled markets, 634 sampled): 199 trades (one per event), 189 wins, win rate 94.97%, average entry price 0.934, ROI on stake 1.22%, break-even win rate at the average price 93.83%, worst trade -0.9721 per contract.

## prime-wave-oscillator/
- `prime_wave_oscillator.pine`: Pine v5 oscillator with buy/sell markers on closed bars and divergence labels. No saved backtest results.
