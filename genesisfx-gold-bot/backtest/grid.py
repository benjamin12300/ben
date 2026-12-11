import itertools, sys
from multiprocessing import Pool
from bt_run import run
SPLIT="2025-09-01"
def job(kw):
    a=run("",comm=15.0,end=SPLIT,quiet=True,**kw)
    b=run("",comm=15.0,start=SPLIT,quiet=True,**kw)
    return kw,a,b
if __name__=="__main__":
    grid=dict(base_threshold=[3,4,5], sl_atr=[1.5,2.0], tp_r=[1.5,2.5,3.5], adx_trend=[20.0,25.0], range_mode=["Off","MeanReversion"])
    keys=list(grid)
    jobs=[dict(zip(keys,v)) for v in itertools.product(*grid.values())]
    with Pool(8) as p: res=p.map(job,jobs)
    for kw,a,b in sorted(res,key=lambda x:-(x[1]["net"]+x[2]["net"])):
        print(" ".join("%s=%s"%(k[:6],v) for k,v in kw.items()),"| A n=%3d wr=%4.1f pf=%4.2f dd=%4.1f net=%7.0f | B n=%3d wr=%4.1f pf=%4.2f dd=%4.1f net=%7.0f"%(a["trades"],a["wr"],a["pf"],a["mdd"],a["net"],b["trades"],b["wr"],b["pf"],b["mdd"],b["net"]))
