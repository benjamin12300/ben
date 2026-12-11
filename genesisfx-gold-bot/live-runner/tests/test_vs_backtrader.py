"""Run with a Python that has backtrader installed (needs backtrader). Checks the live port matches the
Backtrader strategy bar-by-bar: params, indicator values, ER, ATR percentile, regime, trend
signal direction and confluence score."""
import sys, math, warnings
import os
warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))  # adaptive_ai_gold_bot.py
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))  # live-runner
import backtrader as bt
import pandas as pd
import numpy as np
import adaptive_ai_gold_bot as m
import strategy_core as sc

bt_params = dict(m.AdaptiveAIGoldStrategy.params._getitems())
assert bt_params == sc.PARAMS, {k: (bt_params.get(k), sc.PARAMS.get(k)) for k in set(bt_params) | set(sc.PARAMS) if bt_params.get(k) != sc.PARAMS.get(k)}
print("params identical:", len(bt_params))

DF = pd.read_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "data", "gc_1h_utc.csv"), parse_dates=["datetime"], index_col="datetime").iloc[:4000]
rows = []

class Rec(m.AdaptiveAIGoldStrategy):
    def next(self):
        if len(self) < self.min_bars:
            return
        er = self.efficiency_ratio(); ap = self.atr_percentile()
        rows.append(dict(i=len(self) - 1, ema_f=self.ema_f[0], ema_t=self.ema_t[0], atr=self.atr[0],
                         adx=self.adx.adx[0], pdi=self.di.plusDI[0], mdi=self.di.minusDI[0], rsi=self.rsi[0],
                         macd=self.macd.macd[0], sig=self.macd.signal[0], bbt=self.bb.top[0],
                         er=er, ap=ap, regime=self.classify_regime(er, ap), sig_=self.trend_signal(er),
                         rng=self.range_signal(er)))

c = bt.Cerebro(); c.adddata(bt.feeds.PandasData(dataname=DF, openinterest=None, timeframe=bt.TimeFrame.Minutes, compression=60))
c.addstrategy(Rec); c.run()

I = sc.compute_indicators(DF["Open"].values, DF["High"].values, DF["Low"].values, DF["Close"].values)
core = sc.Core(tf_minutes=60)
mx = {}
mism = 0; nsig = 0
for r in rows:
    i = r["i"]
    for k, kk in [("ema_f", "ema_f"), ("ema_t", "ema_t"), ("atr", "atr"), ("adx", "adx"), ("pdi", "pdi"), ("mdi", "mdi"),
                  ("rsi", "rsi"), ("macd", "macd"), ("sig", "macd_sig"), ("bbt", "bb_top")]:
        mx[k] = max(mx.get(k, 0), abs(r[k] - I[kk][i]))
    er = core.efficiency_ratio(I, i); ap = core.atr_percentile(I, i)
    reg = core.classify_regime(I, i, er, ap)
    s = core.trend_signal(I, i, er); rs = core.range_signal(I, i, er)
    if reg != r["regime"] or tuple(s) != tuple(r["sig_"]) or tuple(rs) != tuple(r["rng"]) or abs(er - r["er"]) > 1e-9:
        mism += 1
    if s[0] != 0: nsig += 1
print("bars compared:", len(rows), "max abs diffs:", {k: float("%.2e" % v) for k, v in mx.items()})
print("regime/signal/score mismatches:", mism, " bars with a trend setup:", nsig)
assert all(v < 1e-6 for v in mx.values()) and mism == 0
print("PASS")
