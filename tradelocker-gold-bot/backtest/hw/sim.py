import numpy as np, pandas as pd, itertools, sys
df = pd.read_csv("../test/gc_1h_utc.csv", parse_dates=["datetime"], index_col="datetime")
df.columns=[c.lower() for c in df.columns]
O=df.open.values;H=df.high.values;L=df.low.values;C=df.close.values
n=len(df)
def ema(x,p):
    return pd.Series(x).ewm(span=p,adjust=False).mean().values
def rsi(x,p):  # Wilder
    d=np.diff(x,prepend=x[0]);u=np.clip(d,0,None);dn=np.clip(-d,0,None)
    au=pd.Series(u).ewm(alpha=1/p,adjust=False).mean().values
    ad=pd.Series(dn).ewm(alpha=1/p,adjust=False).mean().values
    return 100-100/(1+au/np.where(ad==0,1e-12,ad))
def atr(p):
    pc=np.roll(C,1);pc[0]=C[0]
    tr=np.maximum(H-L,np.maximum(abs(H-pc),abs(L-pc)))
    return pd.Series(tr).ewm(alpha=1/p,adjust=False).mean().values
hours=df.index.hour.values
ATR14=atr(14)
cache={}
def ind(name,*a):
    k=(name,)+a
    if k not in cache:
        cache[k]=globals()[name](*a)
    return cache[k]
COST=0.15+0.05  # per side: half spread + slippage
def run(cfg,lo=0,hi=None):
    hi=hi or n
    E=ind("ema",C,cfg["ema"]) if False else cache.setdefault(("e",cfg["ema"]),ema(C,cfg["ema"]))
    R=cache.setdefault(("r",cfg["rsi_len"]),rsi(C,cfg["rsi_len"]))
    A=cache.setdefault(("a",cfg["atr"]),atr(cfg["atr"]))
    th=cfg["th"];tp_m=cfg["tp"];sl_m=cfg["sl"];mh=cfg["hold"];h0,h1=cfg["h0"],cfg["h1"]
    pnl=[];i=max(lo,250)
    while i<hi-2:
        h=hours[i]
        okh = (h0<=h<h1) if h0<h1 else (h>=h0 or h<h1)
        d=0
        if okh:
            if C[i]>E[i] and R[i]<th: d=1
            elif C[i]<E[i] and R[i]>100-th and cfg["short"]: d=-1
        if d==0: i+=1; continue
        a=A[i]; entry=O[i+1]+d*COST
        sl=entry-d*sl_m*a; tp=entry+d*tp_m*a
        j=i+1; held=0; ex=None
        while j<hi-1:
            held+=1
            hit = (L[j]<=sl) if d==1 else (H[j]>=sl)
            tph = (C[j]>=tp) if d==1 else (C[j]<=tp)
            if hit or tph or held>=mh:
                ex=O[j+1]-d*COST; break
            j+=1
        if ex is None: break
        pnl.append(d*(ex-entry)); i=j+1
    return np.array(pnl)
def stats(p):
    if len(p)==0: return dict(n=0,wr=0,pf=0,net=0,dd=0,aw=0,al=0)
    w=p[p>0];l=p[p<=0]
    cum=np.cumsum(p);dd=(np.maximum.accumulate(np.r_[0,cum])[1:]-cum).max()
    return dict(n=len(p),wr=len(w)/len(p)*100,pf=w.sum()/abs(l.sum()) if len(l) and l.sum()!=0 else 99,
      net=p.sum(),dd=dd,aw=w.mean() if len(w) else 0,al=l.mean() if len(l) else 0)
