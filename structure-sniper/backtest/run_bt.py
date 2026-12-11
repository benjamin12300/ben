import sys, json
sys.path.insert(0, "..")
import backtrader as bt
import pandas as pd
from nexus_structure_bot import NexusStructureStrategy

DATA = "../data/"

def load(fn):
    df = pd.read_csv(DATA + fn)
    df["datetime"] = pd.to_datetime(df["datetime"], utc=True).dt.tz_convert("UTC").dt.tz_localize(None)
    df = df.set_index("datetime")[["Open", "High", "Low", "Close", "Volume"]].dropna()
    return df

class GoldLots(bt.CommInfoBase):
    # size is in LOTS; 1 lot = 100 oz, so P&L = lots * 100 * price change (like a broker)
    params = dict(mult=100.0, commission=0.0, margin=1.0, stocklike=False, commtype=bt.CommInfoBase.COMM_FIXED)

class EquityCurve(bt.Analyzer):
    def start(self):
        self.vals = []
    def next(self):
        self.vals.append(self.strategy.broker.getvalue())

def run(df, cash=10000.0, spread=0.0, contract=100.0, **kw):
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=df, openinterest=None))
    c.addstrategy(NexusStructureStrategy, contract_size=contract, **kw)
    c.broker.addcommissioninfo(GoldLots(mult=contract))
    c.broker.setcash(cash)
    if spread > 0:
        c.broker.set_slippage_fixed(spread / 2.0, slip_open=True)
    c.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    c.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    c.addanalyzer(EquityCurve, _name="eq")
    s = c.run()[0]
    ta = s.analyzers.ta.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    won = ta.get("won", {}).get("total", 0)
    gp = ta.get("won", {}).get("pnl", {}).get("total", 0.0)
    gl = -ta.get("lost", {}).get("pnl", {}).get("total", 0.0)
    end = c.broker.getvalue()
    return dict(trades=n, wins=won, win_rate=(100.0 * won / n if n else 0.0),
                profit_factor=(gp / gl if gl > 0 else float("inf") if gp > 0 else 0.0),
                net=end - cash, ret_pct=(end - cash) / cash * 100.0,
                max_dd=s.analyzers.dd.get_analysis().get("max", {}).get("drawdown", 0.0),
                longs=ta.get("long", {}).get("total", 0), shorts=ta.get("short", {}).get("total", 0),
                avg_win=ta.get("won", {}).get("pnl", {}).get("average", 0.0),
                avg_loss=ta.get("lost", {}).get("pnl", {}).get("average", 0.0))

def fmt(label, r):
    return ("%-44s trades=%4d  win=%5.1f%%  PF=%5.2f  net=%9.2f (%6.2f%%)  maxDD=%5.2f%%  L/S=%d/%d" % (
        label, r["trades"], r["win_rate"], r["profit_factor"], r["net"], r["ret_pct"], r["max_dd"], r["longs"], r["shorts"]))

if __name__ == "__main__":
    for fn in ["GC_F_1m.csv", "GC_F_5m.csv", "GC_F_15m.csv", "GC_F_1h.csv"]:
        df = load(fn)
        print(fn, len(df), df.index[0], df.index[-1])
