import os, sys, warnings, datetime
warnings.filterwarnings("ignore")
sys.path.insert(0, "..")
import backtrader as bt
import pandas as pd
import importlib
import adaptive_ai_gold_bot as m

CASH = 50000.0
DF = pd.read_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "gc_1h_utc.csv"), parse_dates=["datetime"], index_col="datetime")

class Checked(m.AdaptiveAIGoldStrategy):
    bad = 0
    def next(self):
        super().next()
        if self.entry_dir != 0 and self.pos_size() != 0:
            if (self.position.size > 0) != (self.entry_dir == 1):
                Checked.bad += 1

def run(label, df=None, comm=0.0, start=None, end=None, quiet=False, **kw):
    d = DF if df is None else df
    if start: d = d[d.index >= start]
    if end: d = d[d.index < end]
    Checked.bad = 0
    cerebro = bt.Cerebro()
    cerebro.adddata(bt.feeds.PandasData(dataname=d, openinterest=None, timeframe=bt.TimeFrame.Minutes, compression=kw.pop("_comp", 60)))
    kw.setdefault("verbose", False)
    cerebro.addstrategy(Checked, **kw)
    cerebro.broker.setcash(CASH)
    cerebro.broker.setcommission(commission=comm, mult=100.0, margin=100.0)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    res = cerebro.run()[0]
    ta = res.analyzers.ta.get_analysis(); dd = res.analyzers.dd.get_analysis()
    tot = ta.get("total", {}).get("closed", 0)
    won = ta.get("won", {}).get("total", 0)
    gw = ta.get("won", {}).get("pnl", {}).get("total", 0.0)
    gl = -ta.get("lost", {}).get("pnl", {}).get("total", 0.0)
    pf = gw / gl if gl > 0 else float("inf")
    net = cerebro.broker.getvalue() - CASH
    out = dict(trades=tot, won=won, wr=100.0*won/tot if tot else 0, pf=pf, mdd=dd.max.drawdown, mddm=dd.max.moneydown, net=net, bad=Checked.bad)
    if not quiet:
        print("%-34s trades=%4d wr=%5.1f%% pf=%5.2f maxDD=%5.2f%% ($%.0f) net=%9.2f bad=%d" % (label, tot, out["wr"], pf, out["mdd"], out["mddm"], net, Checked.bad))
    return out
if __name__ == "__main__":
    run("defaults")
    run("defaults comm=15/side", comm=15.0)
