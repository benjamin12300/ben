import sys, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, "..")
import backtrader as bt
import pandas as pd
from stop_box_targets_bot import StopBoxTargetsStrategy

df = pd.read_csv("gc_1h_utc.csv", parse_dates=["datetime"], index_col="datetime")


class Checked(StopBoxTargetsStrategy):
    """Same strategy plus sanity assertions: position never flips against entry_dir, never exceeds the entry size."""
    bad = 0
    def next(self):
        super().next()
        if self.entry_dir != 0 and self.pos_size() != 0:
            if (self.position.size > 0) != (self.entry_dir == 1):
                Checked.bad += 1
            if abs(self.position.size) > self.total_size + 1e-9 and self.total_size > 0:
                Checked.bad += 1


def run(label, **kw):
    Checked.bad = 0
    cerebro = bt.Cerebro()
    cerebro.adddata(bt.feeds.PandasData(dataname=df, openinterest=None, timeframe=bt.TimeFrame.Minutes, compression=60))
    kw.setdefault("verbose", False)
    stake = kw.pop("_stake", None)
    cerebro.addstrategy(Checked, **kw)
    if stake:
        cerebro.addsizer(bt.sizers.FixedSize, stake=stake)
    cerebro.broker.setcash(10000.0)
    cerebro.broker.setcommission(commission=0.0, mult=100.0, margin=100.0)  # 1 lot = 100 oz
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    res = cerebro.run()[0]
    ta = res.analyzers.ta.get_analysis()
    tot = ta.get("total", {}).get("closed", 0)
    won = ta.get("won", {}).get("total", 0)
    print("%-36s atr=%s x%.1f sl=%.1f trades=%s won=%s end=%.2f badstate=%d" % (
        label, res.atr_len, res.atr_mult, res.sl_mult, tot, won, cerebro.broker.getvalue(), Checked.bad))
    return res

run("default (Auto, 1h, 4 TPs)")
run("Scalping", preset="Scalping")
run("Swing", preset="Swing")
run("Manual", preset="Manual", manual_atr_len=12, manual_atr_mult=2.5, manual_sl_mult=2.0)
run("swing stop", stop_mode="Swing")
run("1 target", num_targets=1)
run("2 targets", num_targets=2)
run("BE after TP1", be_after_tp1=True)
run("EMA filter", trend_filter="EMA")
run("uneven pct 50/30/10/10", tp1_pct=50, tp2_pct=30, tp3_pct=10, tp4_pct=10)
run("opposite close", opposite_action="close")
run("opposite ignore", opposite_action="ignore")
run("long only", allow_short=False)
run("sizer mode", size_mode="sizer", _stake=0.1)
run("risk 0.2% (tiny lots)", risk_pct=0.2)
run("risk 0.2% fallback", risk_pct=0.2, min_lot_fallback=True)
run("tf override 240", tf_minutes_override=240)
