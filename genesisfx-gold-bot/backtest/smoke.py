from bt_run import *
import bt_run, itertools, io, contextlib
combos=[dict(),dict(range_mode="MeanReversion",entry_style="Both"),dict(use_bracket=True,range_mode="MeanReversion",entry_style="Both"),
 dict(session_mode="London+NY",data_utc_offset=-5),dict(session_mode="London",max_hold_hours=24,friday_flat_hour=18),dict(adapt_enabled=False,allow_short=False),
 dict(entry_style="Pullback",min_lot_fallback=True,risk_pct=0.2),dict(be_enabled=False,trail_enabled=False,daily_loss_pct=0.5,flatten_on_daily_cap=True),
 dict(tf_minutes_override=15,cooldown_minutes=30),dict(max_trades_per_day=1,pause_after_losses=2)]
for kw in combos:
    run(str(kw)[:60],comm=15.0,**kw)
# sizer mode with a fixed-size sizer, like the existing harnesses
cerebro=bt.Cerebro(); cerebro.adddata(bt.feeds.PandasData(dataname=DF,openinterest=None,timeframe=bt.TimeFrame.Minutes,compression=60))
cerebro.addstrategy(m.AdaptiveAIGoldStrategy,size_mode="sizer",verbose=False); cerebro.addsizer(bt.sizers.FixedSize,stake=0.01)
cerebro.broker.setcash(50000); cerebro.broker.setcommission(commission=0.0,mult=100.0,margin=100.0); cerebro.run(); print("sizer mode ok", round(cerebro.broker.getvalue(),2))
# verbose full run: no exception
buf=io.StringIO()
with contextlib.redirect_stdout(buf): run("v",verbose=True,quiet=True)
print("verbose lines",len(buf.getvalue().splitlines()), "orders failed:", buf.getvalue().count("ORDER FAILED"), "skips:", buf.getvalue().count("SKIP"))
