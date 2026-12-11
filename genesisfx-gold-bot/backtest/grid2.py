import itertools, sys, json
from multiprocessing import Pool
from bt_run import run
SPLIT="2025-09-01"
def job(kw):
    a=run("",comm=15.0,end=SPLIT,quiet=True,**kw)
    b=run("",comm=15.0,start=SPLIT,quiet=True,**kw)
    return kw,a,b
def show(res,top=25):
    for kw,a,b in sorted(res,key=lambda x:-min(x[1]["net"],x[2]["net"]))[:top]:
        print(" ".join("%s=%s"%(k[:8],v) for k,v in kw.items()),"| A n=%3d wr=%4.1f pf=%4.2f dd=%4.1f net=%6.0f | B n=%3d wr=%4.1f pf=%4.2f dd=%4.1f net=%6.0f"%(a["trades"],a["wr"],a["pf"],a["mdd"],a["net"],b["trades"],b["wr"],b["pf"],b["mdd"],b["net"]))
if __name__=="__main__":
    grid=json.loads(sys.argv[1])
    keys=list(grid)
    jobs=[dict(zip(keys,v)) for v in itertools.product(*grid.values())]
    with Pool(8) as p: res=p.map(job,jobs)
    show(res)
