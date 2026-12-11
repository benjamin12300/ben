import sys, datetime
sys.path.insert(0, "..")
import backtrader as bt
import pandas as pd
from smart_signals_bot import SmartSignalsStrategy

df = pd.read_csv("gc_1h_utc.csv", parse_dates=["datetime"], index_col="datetime")

def run(label, **kw):
    cerebro = bt.Cerebro()
    cerebro.adddata(bt.feeds.PandasData(dataname=df, openinterest=None))
    kw.setdefault("verbose", False)
    cerebro.addstrategy(SmartSignalsStrategy, **kw)
    cerebro.addsizer(bt.sizers.FixedSize, stake=0.01)   # stands in for Studio's FixedLotSizer
    cerebro.broker.setcash(10000.0)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    res = cerebro.run()[0]
    ta = res.analyzers.ta.get_analysis()
    total = ta.get("total", {}).get("closed", 0)
    print("%-34s trades=%s  endvalue=%.2f  long=%s short=%s" % (
        label, total, cerebro.broker.getvalue(),
        ta.get("long", {}).get("total", 0), ta.get("short", {}).get("total", 0)))

# DST unit checks
class T(SmartSignalsStrategy):
    def __init__(self): pass
t = T.__new__(T)
for d, exp in [(datetime.datetime(2025,1,15,12), -5), (datetime.datetime(2025,7,15,12), -4),
               (datetime.datetime(2025,3,9,6,59), -5), (datetime.datetime(2025,3,9,7,0), -4),
               (datetime.datetime(2025,11,2,5,59), -4), (datetime.datetime(2025,11,2,6,0), -5),
               (datetime.datetime(2026,3,8,7,0), -4)]:
    got = SmartSignalsStrategy.ny_offset_hours(t, d)
    print("DST", d, got, "OK" if got == exp else "FAIL")

run("default (manual SL/TP, reverse)")
run("use_bracket=True", use_bracket=True)
run("opposite_action=close", opposite_action="close")
run("opposite_action=ignore", opposite_action="ignore")
run("buy/sell only", trade_liquidity=False)
run("liquidity only", trade_buysell=False)
run("liq EMA 200", liq_filter="EMA 200")
run("long only", allow_short=False)
run("no SL/TP", use_sl_tp=False)
run("tz UTC", tz_mode="UTC")
run("tz FIXED -5", tz_mode="FIXED", fixed_offset_hours=-5)
