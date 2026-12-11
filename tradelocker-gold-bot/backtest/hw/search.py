from sim import *
import itertools
split=int(n*0.7)
print("bars",n,"split",df.index[split])
grid=dict(ema=[100,200],rsi_len=[2,3],th=[5,10,15,25],atr=[14],tp=[0.3,0.5,0.75,1.0,1.5],sl=[2,3,4,6],hold=[8,16,48],
          h0=[0,7],h1=[24,20,16],short=[True,False])
keys=list(grid);res=[]
for vals in itertools.product(*grid.values()):
    cfg=dict(zip(keys,vals))
    if cfg["h0"]==0 and cfg["h1"]==24: pass
    p=run(cfg,0,split);s=stats(p)
    if s["n"]>=60: res.append((cfg,s))
print(len(res))
res.sort(key=lambda x:-x[1]["wr"]*(x[1]["pf"]>1.15))
for cfg,s in res[:25]:
    t=stats(run(cfg,split,n))
    print({k:v for k,v in cfg.items()}, "TR n=%d wr=%.1f pf=%.2f net=%.0f | TE n=%d wr=%.1f pf=%.2f net=%.0f"%(s["n"],s["wr"],s["pf"],s["net"],t["n"],t["wr"],t["pf"],t["net"]))
