import sys, json, collections
from bt_run import *
import bt_run
kw=json.loads(sys.argv[1]) if len(sys.argv)>1 else {}
class T(bt_run.Checked):
    rows=[]
    def notify_trade(self, trade):
        super().notify_trade(trade)
        if trade.isclosed:
            T.rows.append((self.data.datetime.datetime(0), self.entry_dir, self.entry_mode, trade.pnlcomm))
bt_run.Checked=T
run("x",comm=15.0,**kw)
df=pd.DataFrame(T.rows,columns=["t","dir","mode","pnl"])
df["m"]=df.t.dt.to_period("Q")
print(df.groupby("m").pnl.agg(["count","sum"]).T.to_string())
print(df.groupby("dir").pnl.agg(["count","sum"]))
