# Nexus-style structure strategy: TradingView + TradeLocker bot

Built from Benjamin's four TikTok videos of the "Nexus 20 ProFound Ultimate v3.1" indicator
(ZPFJMYkyy, ZPFJMNrAB, ZPFJM4TMS, ZPFJMQ2vH). All code here is original. It is NOT the creator's
indicator and contains none of its code. The creator's rules are not published, so this is the
closest honest rebuild of what the videos actually show.

## Files
| File | What it is |
|---|---|
| `nexus_structure_bot.py` | **Main deliverable.** TradeLocker Bot Studio bot (Python/Backtrader). Automated entries, exits, SL/TP, 1% risk sizing, max trades per day, daily loss limit. |
| `nexus_structure_indicator.pine` | TradingView Pine v5 indicator: BUY/SELL labels with SL/TP and suggested lots, structure labels, premium/discount zones, ATR trailing dots, dashboard, alertconditions. |
| `nexus_structure_strategy.pine` | TradingView Pine v5 `strategy()` version for the TradingView Strategy Tester. |
| `backtest/run_bt.py`, `backtest/final_results.py` | Local backtests of the bot on gold futures data (GC=F from Yahoo Finance). |
| `backtest/results_all_variants.csv`, `backtest/results_summary.txt` | Results. |
| `data/` | The historical data used (GC=F 1m, 5m, 15m, 1h, 1d). |

## The rules (same in all three files)
1. Swing highs/lows are pivots with 3 bars on each side, labelled HH / LH / HL / LL.
2. A structure break is a CLOSE through the last swing high or swing low ("Confirm Mode: Close Through" on the videos' dashboard). A break in the direction of the current structure is a BOS; a break against it is a CHoCH.
3. Default entry = **retest** (the third video's narration: "wait for retest ... enter"). After a break, price must come back to the broken level within 12 bars and close back on the break side. `entry_mode = "break"` gives the dashboard's "Instant Break" instead.
4. Trend filter: longs only above the 200 EMA, shorts only below it (stands in for the dashboard's SMC structure / HTF bias).
5. Stop: beyond the opposite swing + 0.2 ATR, kept between 0.8 and 3.0 ATR. Target: 2R (the videos' boxes show roughly 1.8 to 2R).
6. Size: 1% of equity if the stop is hit. Lots = equity x 1% / (stop distance x contract size), rounded DOWN to 0.01. If that is below 0.01 lots the trade is skipped.
7. Safety: one trade at a time, max 3 trades per day, stop for the day (and close the open trade) if equity falls 2% from the day's start.

Optional, off by default: premium/discount filter, ATR trailing-line filter, volume filter, session filter (the fourth video shows "0700-1700" in the indicator's settings line), breakeven, ATR trailing exit, exit on opposite break.

## Install: TradeLocker Bot Studio (DEMO first)
1. Open the TradeLocker **desktop app** and log in to your **DEMO** account. Bot Studio is only in the desktop app and demo environment.
2. Left panel: **Bot Studio** -> create a new bot. Delete the sample code and paste the whole of `nexus_structure_bot.py`.
3. Check `contract_size` for your symbol. XAUUSD is usually 100 oz per lot, but some brokers differ. Check the symbol info.
4. Click **Backtest**: instrument XAUUSD, resolution **1 hour** (the only timeframe that held up in our tests), pick a date range, run it. Compare with the results below.
5. Click **Launch** on the demo account: instrument XAUUSD, resolution 1h, and the margin Studio asks for.
6. Watch the **Bots Panel** for at least 2 to 4 weeks of demo trades. Check that lot sizes are near 1% risk, that stops and targets are respected, and that it stops after 3 trades or a 2% loss in a day.
7. Only after that, and only if Benjamin decides to, move to a live or prop account. Keep risk at 1% or less.

Important behaviour to know:
- Stops and targets are checked by the bot on **closed bars** and closed with a market order, so the fill can be a little worse than the SL/TP price, especially on fast moves. Keep `verbose = True` while testing so the log shows entries, SL/TP and exits.
- Leave `size_mode = "risk"`. With `"sizer"` the Studio fixed-lot sizer is used and the 1% risk sizing is off.
- If the bot is stopped while a trade is open, check the position in TradeLocker yourself.

## Install: TradingView
1. Open TradingView -> **Pine Editor** -> paste `nexus_structure_indicator.pine` -> **Save** -> **Add to chart**. Use XAUUSD on the 1 hour chart.
2. Alerts: **Alert** -> Condition = "Nexus-style Structure Signals" -> choose "NSS BUY", "NSS SELL", "NSS target hit" or "NSS stop hit". Or pick "Any alert() function call" to get the message that includes entry, SL, TP and lots.
3. For backtesting, paste `nexus_structure_strategy.pine` instead and open the **Strategy Tester** tab.

## Backtest results (gold futures GC=F, 1% risk, $10,000 start, default settings)
"spread 0.30" = $0.30 round-trip cost per oz.

| Timeframe | Period | Trades | Win rate | Profit factor | Net | Max drawdown |
|---|---|---|---|---|---|---|
| 1 hour | Jul 2024 - Dec 2026 | 203 | 39.9% | 1.37 | +43.9% | 11.0% |
| 15 minute | Oct - Dec 2026 | 75 | 32.0% | 0.96 | -2.0% | 13.9% |
| 5 minute | Oct - Dec 2026 | 128 | 29.7% | 0.86 | -11.7% | 20.4% |
| 1 minute | Dec 4 - 11, 2026 | 18 | 27.8% | 0.81 | -2.3% | 6.1% |

See `backtest/results_summary.txt` for all variants. Backtests are history only and do not predict future results.
