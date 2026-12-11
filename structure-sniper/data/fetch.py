import yfinance as yf, pandas as pd
jobs = [("GC=F","1m","7d"),("GC=F","5m","60d"),("GC=F","15m","60d"),("GC=F","1h","730d"),("GC=F","1d","5y")]
for sym, iv, per in jobs:
    try:
        df = yf.download(sym, interval=iv, period=per, progress=False, auto_adjust=False)
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df[["Open","High","Low","Close","Volume"]].dropna()
        df.index.name = "datetime"
        fn = f"{sym.replace('=','_')}_{iv}.csv"
        df.to_csv(fn)
        print(fn, len(df), df.index[0], df.index[-1])
    except Exception as e:
        print(sym, iv, "ERR", e)
