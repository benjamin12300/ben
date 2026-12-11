from sim import *
import itertools
split=int(n*0.7)
grid=dict(ema=[100],rsi_len=[3],th=[8,10,12,15,20,25],atr=[14],tp=[0.3,0.4,0.5],sl=[5,6,8],hold=[48,72,96],h0=[0],h1=[24],short=[True])
keys=list(grid)
for vals in itertools.product(*grid.values()):
    cfg=dict(zip(keys,vals))
    s=stats(run(cfg,0,split));t=stats(run(cfg,split,n))
    print(cfg["th"],cfg["tp"],cfg["sl"],cfg["hold"],"TR n=%d wr=%.1f pf=%.2f net=%.0f | TE n=%d wr=%.1f pf=%.2f net=%.0f dd=%.0f"%(s["n"],s["wr"],s["pf"],s["net"],t["n"],t["wr"],t["pf"],t["net"],t["dd"]))
