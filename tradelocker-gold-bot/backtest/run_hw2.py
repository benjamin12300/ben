import sys
sys.path.insert(0, "..")
import backtrader as bt
import pandas as pd, numpy as np
import high_winrate_bot as m
df = pd.read_csv("gc_1h_utc.csv", parse_dates=["datetime"], index_col="datetime")
split_dt = df.index[int(len(df)*0.7)]
class Rec(bt.Analyzer):
    def start(self): self.t=[]
    def notify_trade(self, tr):
        if tr.isclosed:
            self.t.append((bt.num2date(tr.dtopen), tr.pnlcomm, tr.long))
SLIP=float(sys.argv[1]) if len(sys.argv)>1 else 0.20
c = bt.Cerebro()
c.adddata(bt.feeds.PandasData(dataname=df, openinterest=None))
c.addstrategy(m.HighWinRateGold)
c.addsizer(bt.sizers.FixedSize, stake=1)
c.broker.setcash(10000.0)
c.broker.set_slippage_fixed(SLIP, slip_open=True)
c.addanalyzer(Rec, _name="r")
res = c.run()[0]
T = res.analyzers.r.t
def rep(label, sel):
    p = np.array([x[1] for x in sel]); w=p[p>0]; l=p[p<=0]
    cum=np.cumsum(p); dd=(np.maximum.accumulate(np.r_[0,cum])[1:]-cum).max()
    lg=sum(1 for x in sel if x[2])
    print("%-20s n=%d (long %d/short %d) wr=%.1f%% pf=%.2f net=%.1f maxDD=%.1f avgW=%.2f avgL=%.2f worst=%.1f best=%.1f" % (label,len(p),lg,len(p)-lg,100*len(w)/len(p),w.sum()/abs(l.sum()),p.sum(),dd,w.mean(),l.mean(),p.min(),p.max()))
print("split", split_dt, "data", df.index[0], "to", df.index[-1])
rep("FULL", T)
rep("IN-SAMPLE (70%)", [x for x in T if x[0] < split_dt])
rep("OUT-OF-SAMPLE (30%)", [x for x in T if x[0] >= split_dt])
# robustness: double costs
