"""Indicator maths that reproduce backtrader's built-in indicators exactly
(same seeding: first value = simple average of the first `period` values,
then exponential / Wilder smoothing). Inputs are numpy float arrays, oldest first.
Unavailable values are NaN."""
import numpy as np


def _smooth(x, period, alpha):
    """backtrader EMA/SMMA: seed with SMA of the first `period` valid values."""
    x = np.asarray(x, dtype=float)
    out = np.full(len(x), np.nan)
    valid = np.where(~np.isnan(x))[0]
    if len(valid) == 0:
        return out
    start = valid[0]
    seed_end = start + period - 1
    if seed_end >= len(x):
        return out
    prev = float(np.mean(x[start:seed_end + 1]))
    out[seed_end] = prev
    for i in range(seed_end + 1, len(x)):
        prev = prev * (1.0 - alpha) + x[i] * alpha
        out[i] = prev
    return out


def ema(x, period):
    return _smooth(x, period, 2.0 / (period + 1.0))


def smma(x, period):
    return _smooth(x, period, 1.0 / period)


def sma(x, period):
    x = np.asarray(x, dtype=float)
    out = np.full(len(x), np.nan)
    for i in range(period - 1, len(x)):
        out[i] = np.mean(x[i - period + 1:i + 1])
    return out


def true_range(h, l, c):
    tr = np.full(len(c), np.nan)
    pc = c[:-1]
    tr[1:] = np.maximum(h[1:], pc) - np.minimum(l[1:], pc)
    return tr


def atr(h, l, c, period):
    return smma(true_range(h, l, c), period)


def directional(h, l, c, period):
    """Returns plusDI, minusDI, adx exactly like bt DirectionalIndicator / ADX."""
    n = len(c)
    up = np.full(n, np.nan)
    dn = np.full(n, np.nan)
    up[1:] = h[1:] - h[:-1]
    dn[1:] = l[:-1] - l[1:]
    pdm = np.where(np.isnan(up), np.nan, np.where((up > dn) & (up > 0.0), up, 0.0))
    mdm = np.where(np.isnan(dn), np.nan, np.where((dn > up) & (dn > 0.0), dn, 0.0))
    a = atr(h, l, c, period)
    with np.errstate(divide="ignore", invalid="ignore"):
        pdi = 100.0 * smma(pdm, period) / a
        mdi = 100.0 * smma(mdm, period) / a
        dx = np.abs(pdi - mdi) / (pdi + mdi)
    adx = 100.0 * smma(dx, period)
    return pdi, mdi, adx


def rsi(c, period):
    n = len(c)
    d = np.full(n, np.nan)
    d[1:] = c[1:] - c[:-1]
    upd = np.where(np.isnan(d), np.nan, np.maximum(d, 0.0))
    dnd = np.where(np.isnan(d), np.nan, np.maximum(-d, 0.0))
    mu = smma(upd, period)
    md = smma(dnd, period)
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = mu / md
        out = 100.0 - 100.0 / (1.0 + rs)
    out = np.where((md == 0) & (mu > 0), 100.0, out)
    return out


def macd(c, fast, slow, signal):
    m = ema(c, fast) - ema(c, slow)
    s = ema(m, signal)
    return m, s


def bollinger(c, period, dev):
    mid = sma(c, period)
    sd = np.full(len(c), np.nan)
    for i in range(period - 1, len(c)):
        w = c[i - period + 1:i + 1]
        sd[i] = np.sqrt(max(0.0, np.mean(w * w) - np.mean(w) ** 2))
    return mid + dev * sd, mid, mid - dev * sd
