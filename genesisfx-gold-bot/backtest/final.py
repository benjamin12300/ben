from bt_run import *
import bt_run, sys
import pandas as pd
def hdr(t): print("==",t)
hdr("DEFAULTS on $50k, full period 2024-07-19 .. 2026-11-27")
for comm in (0.0,15.0):
    print("comm/side/lot=",comm)
    run("full",comm=comm); run("2024-07..2025-08",comm=comm,end="2025-09-01"); run("2025-09..2026-11",comm=comm,start="2025-09-01")
    run("2025 only",comm=comm,start="2025-01-01",end="2026-01-01"); run("2026 only",comm=comm,start="2026-01-01")
hdr("per variant (comm 15)")
run("long only",comm=15,allow_short=False)
run("short_extra 0",comm=15,short_extra_score=0)
run("short_extra 1",comm=15,short_extra_score=1)
run("sizer mode",comm=15,size_mode="sizer")
run("bracket",comm=15,use_bracket=True)
run("risk 0.5",comm=15,risk_pct=0.5)
run("min lot fallback risk .5 on 10k?",comm=15,risk_pct=0.5,min_lot_fallback=True)
hdr("$10k account")
bt_run.CASH=10000.0
run("10k default",comm=15)
run("10k fallback",comm=15,min_lot_fallback=True)
bt_run.CASH=50000.0
hdr("smoke other tf (synthetic: 1h data labelled as other compression)")
for c in (15,60,240):
    run("tf label %d"%c,comm=15,_comp=c)
