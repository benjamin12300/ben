from bt_run import *
import bt_run, collections
class F(bt_run.Checked):
    cnt = collections.Counter()
    def next(self):
        if len(self)>=self.min_bars:
            y=self.data.datetime.datetime(0).strftime("%Y-%m")
            er=self.efficiency_ratio(); ap=self.atr_percentile()
            reg=self.classify_regime(er,ap)
            F.cnt[(y[:4]+("H1" if int(y[5:])<=6 else "H2"),reg)]+=1
        super().next()
bt_run.Checked=F
run("f", adx_trend=18, er_trend=0.2)
import itertools
for per in sorted(set(k[0] for k in F.cnt)):
    print(per, {k[1]:v for k,v in F.cnt.items() if k[0]==per})
