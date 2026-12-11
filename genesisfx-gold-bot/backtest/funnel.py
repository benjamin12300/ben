from bt_run import *
import collections
class F(Checked):
    cnt = collections.Counter()
    def next(self):
        if self.order is None and self.pos_size()==0 and len(self)>=self.min_bars:
            er=self.efficiency_ratio(); ap=self.atr_percentile()
            reg=self.classify_regime(er,ap)
            F.cnt[reg]+=1
            if reg=="TREND":
                d,sc=self.trend_signal(er)
                F.cnt["trend_gate_pass" if d else "trend_gate_fail"]+=1
                if d: F.cnt["score%d"%sc]+=1
        super().next()
import bt_run
bt_run.Checked=F
run("funnel")
print(sorted(F.cnt.items()))
