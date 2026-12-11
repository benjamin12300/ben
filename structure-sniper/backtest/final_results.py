import sys; sys.path.insert(0, '.')
from run_bt import *
rows = []
sets = [("GC_F_1m.csv", "1 minute", "Dec 4 - Dec 11, 2026"),
        ("GC_F_5m.csv", "5 minute", "Oct 2 - Dec 11, 2026"),
        ("GC_F_15m.csv", "15 minute", "Oct 2 - Dec 11, 2026"),
        ("GC_F_1h.csv", "1 hour", "Jul 22, 2024 - Dec 11, 2026")]
for fn, tf, period in sets:
    df = load(fn)
    for em in ["retest", "break"]:
        for tb in ["both", "bos", "choch"]:
            for cost in [0.0, 0.30]:
                r = run(df, spread=cost, entry_mode=em, trade_breaks=tb)
                rows.append(dict(timeframe=tf, period=period, entry_mode=em, trade_breaks=tb,
                                 spread=cost, **{k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()}))
out = pd.DataFrame(rows)
out.to_csv("results_all_variants.csv", index=False)
d = out[(out.entry_mode == "retest") & (out.trade_breaks == "both")]
print("DEFAULT SETTINGS (retest, both, 1% risk, $10,000 start)")
print(d[["timeframe", "period", "spread", "trades", "win_rate", "profit_factor", "net", "ret_pct", "max_dd", "longs", "shorts"]].to_string(index=False))
print()
print(out[out.spread == 0.30][["timeframe", "entry_mode", "trade_breaks", "trades", "win_rate", "profit_factor", "ret_pct", "max_dd"]].to_string(index=False))

# 1h robustness
df = load("GC_F_1h.csv")
print("\n1h robustness (default settings, spread 0.30)")
half = len(df) // 2
for lab, dd in [("first half", df.iloc[:half]), ("second half", df.iloc[half:])] + [(str(y), df[df.index.year == y]) for y in (2024, 2025, 2026)]:
    print(fmt(lab + " " + str(dd.index[0].date()) + " to " + str(dd.index[-1].date()), run(dd, spread=0.30)))
print(fmt("1h long only", run(df, spread=0.30, allow_short=False)))
print(fmt("1h short only", run(df, spread=0.30, allow_long=False)))
print(fmt("1h trail_exit on", run(df, spread=0.30, trail_exit=True)))
print(fmt("1h trend filter off", run(df, spread=0.30, trend_filter=False)))
print("buy&hold gold change %.1f%%" % ((df.Close.iloc[-1] / df.Close.iloc[0] - 1) * 100))
