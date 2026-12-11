import sys, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, "..")
import backtrader as bt, pandas as pd
from stop_box_targets_bot import StopBoxTargetsStrategy
df = pd.read_csv("gc_1h_utc.csv", parse_dates=["datetime"], index_col="datetime")
class C(StopBoxTargetsStrategy):
    n=0
    def next(self):
        super().next()
        if self.entry_dir != 0 and self.position.size != 0 and C.n<8:
            if (self.position.size > 0) != (self.entry_dir == 1) or abs(self.position.size) > self.total_size + 1e-9:
                C.n+=1
                print(self.data.datetime.datetime(0), "pos", self.position.size, "dir", self.entry_dir, "total", self.total_size, "rem", self.remaining, "work", len(self.work))
cerebro = bt.Cerebro()
cerebro.adddata(bt.feeds.PandasData(dataname=df, openinterest=None, timeframe=bt.TimeFrame.Minutes, compression=60))
cerebro.addstrategy(C, verbose=True)
cerebro.broker.setcash(10000.0)
cerebro.broker.setcommission(commission=0.0, mult=100.0, margin=100.0)
cerebro.run()
