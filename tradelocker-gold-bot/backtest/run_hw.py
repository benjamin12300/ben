import sys
sys.path.insert(0, "..")
import backtrader as bt
import pandas as pd, numpy as np
import high_winrate_bot as m
df = pd.read_csv("gc_1h_utc.csv", parse_dates=["datetime"], index_col="datetime")
split = int(len(df)*0.7)

class Rec(bt.Analyzer):
    def start(self): self.t=[]
    def notify_trade(self, tr):
        if tr.isclosed: self.t.append((tr.pnlcomm, tr.long))
def run(d, label, **kw):
    c = bt.Cerebro()
    c.adddata(bt.feeds.PandasData(dataname=d, openinterest=None))
    c.addstrategy(m.HighWinRateGold, **kw)
    c.addsizer(bt.sizers.FixedSize, stake=1)   # 0.01 lot XAUUSD = 1 oz
    c.broker.setcash(10000.0)
    c.broker.set_slippage_fixed(0.20, slip_open=True)  # 0.15 half spread + 0.05 slippage per side
    c.addanalyzer(Rec, _name="r")
    res = c.run()[0]
    p = np.array([x[0] for x in res.analyzers.r.t])
    w = p[p>0]; l = p[p<=0]
    cum = np.cumsum(p); dd = (np.maximum.accumulate(np.r_[0,cum])[1:]-cum).max()
    print("%-22s n=%d wr=%.1f%% pf=%.2f net=%.1f maxDD=%.1f avgW=%.2f avgL=%.2f  worst=%.1f" % (label, len(p), 100*len(w)/len(p), w.sum()/abs(l.sum()), p.sum(), dd, w.mean(), l.mean(), p.min()))
run(df, "FULL")
run(df.iloc[:split], "IN-SAMPLE (70%)")
run(df.iloc[split:], "OUT-OF-SAMPLE (30%)")
run(df.iloc[split-300:], "OOS w/ warmup 300")  # extra history for indicators
