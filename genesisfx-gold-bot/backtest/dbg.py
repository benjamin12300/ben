from bt_run import *
import bt_run
class D(bt_run.Checked):
    def next(self):
        super().next()
        dt=self.data.datetime.datetime(0)
        if dt.day==15 and dt.hour==12 and dt.year==2025 and dt.month in (1,3):
            print(dt, "order",self.order,"pos",self.pos_size(),"entry_dir",self.entry_dir,"cool",self.cooldown_until_bar,"pause",self.pause_until_bar,len(self),"modeoff",self.mode_off_until,"day",self.trades_today,self.day_blocked, self.recent_r, self.loss_streak)
bt_run.Checked=D
run("x")
