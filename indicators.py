"""Indicadores tecnicos equivalentes a las funciones ta.* de Pine Script v6."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

np.seterr(all="ignore")
nan = float("nan")


def isnan(x) -> bool:
    return x is None or x != x


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def sma(a, n):
    return pd.Series(a, dtype=float).rolling(n).mean().to_numpy()


def ema(a, n):
    return pd.Series(a, dtype=float).ewm(alpha=2.0 / (n + 1), adjust=False).mean().to_numpy()


def rmax(a, n):
    return pd.Series(a, dtype=float).rolling(n).max().to_numpy()


def rmin(a, n):
    return pd.Series(a, dtype=float).rolling(n).min().to_numpy()


def rma(a, n):
    """RMA de Wilder; semilla = SMA (igual que ta.rma de Pine)."""
    a = np.asarray(a, dtype=float)
    out = np.full(len(a), np.nan)
    ma = pd.Series(a).rolling(n).mean().to_numpy()
    ok = ~np.isnan(ma)
    if not ok.any():
        return out
    s = int(np.argmax(ok))
    out[s] = ma[s]
    al = 1.0 / n
    for k in range(s + 1, len(a)):
        v = a[k]
        out[k] = out[k - 1] if v != v else al * v + (1 - al) * out[k - 1]
    return out


def true_range(h, l, c):
    pc = np.r_[np.nan, c[:-1]]
    return np.fmax.reduce(np.vstack([h - l, np.abs(h - pc), np.abs(l - pc)]), axis=0)


def atr(h, l, c, n):
    return rma(true_range(h, l, c), n)


def rsi(c, n):
    d = np.r_[np.nan, np.diff(c)]
    up = rma(np.where(np.isnan(d), np.nan, np.maximum(d, 0.0)), n)
    dn = rma(np.where(np.isnan(d), np.nan, np.maximum(-d, 0.0)), n)
    out = 100.0 - 100.0 / (1.0 + up / dn)
    out = np.where(dn == 0, 100.0, out)
    out = np.where(up == 0, 0.0, out)
    return np.where(np.isnan(up) | np.isnan(dn), np.nan, out)


def macd(c, fast, slow, sig):
    line = ema(c, fast) - ema(c, slow)
    signal = ema(line, sig)
    return line, signal, line - signal


def dmi(h, l, c, n, adx_n):
    up = np.r_[np.nan, np.diff(h)]
    dn = -np.r_[np.nan, np.diff(l)]
    plus = np.where(np.isnan(up), np.nan, np.where((up > dn) & (up > 0), up, 0.0))
    minus = np.where(np.isnan(dn), np.nan, np.where((dn > up) & (dn > 0), dn, 0.0))
    tr = rma(true_range(h, l, c), n)
    pdi = 100.0 * rma(plus, n) / tr
    mdi = 100.0 * rma(minus, n) / tr
    s = pdi + mdi
    adx = 100.0 * rma(np.abs(pdi - mdi) / np.where(s == 0, 1.0, s), adx_n)
    return pdi, mdi, adx


def mfi(src, vol, n):
    ch = np.r_[np.nan, np.diff(src)]
    upper = pd.Series(np.where(ch <= 0, 0.0, src) * vol).rolling(n).sum().to_numpy()
    lower = pd.Series(np.where(ch >= 0, 0.0, src) * vol).rolling(n).sum().to_numpy()
    return 100.0 - 100.0 / (1.0 + upper / lower)


def day_ids(t):
    return (np.asarray(t, dtype=np.int64) // 86400000).astype(np.int64)


def week_ids(t):  # semanas que empiezan el lunes (UTC)
    return (day_ids(t) + 3) // 7


def month_ids(t):
    return np.asarray(t, dtype=np.int64).astype("datetime64[ms]").astype("datetime64[M]").astype(np.int64)


def changed(ids):
    return np.r_[False, ids[1:] != ids[:-1]]


def period_vwap(hlc3, vol, ids):
    v = np.where(np.isnan(vol), 0.0, vol)
    pv = pd.Series(hlc3 * v).groupby(ids).cumsum()
    vv = pd.Series(v).groupby(ids).cumsum()
    return (pv / vv).to_numpy()


def pivot_high(a, i, n):
    """ta.pivothigh(a, n, n) evaluado en la barra i (el pivote esta en i-n)."""
    c = i - n
    if c - n < 0:
        return nan
    w = a[c - n : i + 1]
    v = a[c]
    if v != v or np.isnan(w).any():
        return nan
    return float(v) if v >= w.max() else nan


def pivot_low(a, i, n):
    c = i - n
    if c - n < 0:
        return nan
    w = a[c - n : i + 1]
    v = a[c]
    if v != v or np.isnan(w).any():
        return nan
    return float(v) if v <= w.min() else nan


def prev_period_hl(htf_t, htf_h, htf_l, htf_ct, times):
    """Maximo/minimo de la vela HTF anterior a la que contiene cada barra."""
    times = np.asarray(times, dtype=np.int64)
    idx = np.searchsorted(htf_t, times, side="right") - 1
    p = idx - 1
    ok = (p >= 0) & (times <= htf_ct[-1])
    pc = np.clip(p, 0, None)
    return np.where(ok, htf_h[pc], np.nan), np.where(ok, htf_l[pc], np.nan)


def volume_profile(h, l, v, lookback, rows, va_pct):
    """POC / VAH / VAL estimados a partir de OHLCV (igual que la seccion 13 del script)."""
    n = min(lookback, len(h))
    if n < 20:
        return nan, nan, nan
    H, L, V = h[-n:], l[-n:], v[-n:]
    if np.isnan(V).any() or np.isnan(H).any() or np.isnan(L).any():
        return nan, nan, nan
    rh, rl = float(H.max()), float(L.min())
    bh = (rh - rl) / rows
    if not bh > 0:
        return nan, nan, nan
    bins = np.zeros(rows)
    for k in range(n):
        lo = int(clamp(math.floor((L[k] - rl) / bh), 0, rows - 1))
        hi = int(clamp(math.floor((H[k] - rl) / bh), 0, rows - 1))
        if H[k] <= L[k]:
            bins[lo] += V[k]
        else:
            for j in range(lo, hi + 1):
                b = rl + j * bh
                ov = max(0.0, min(H[k], b + bh) - max(L[k], b))
                bins[j] += V[k] * ov / (H[k] - L[k])
    total = float(V.sum())
    if total <= 0:
        return nan, nan, nan
    poc = int(np.argmax(bins))
    lo = hi = poc
    acc = float(bins[poc])
    while acc < total * va_pct / 100 and (lo > 0 or hi < rows - 1):
        nlo = bins[lo - 1] if lo > 0 else -1
        nhi = bins[hi + 1] if hi < rows - 1 else -1
        if nhi >= nlo and hi < rows - 1:
            hi += 1
            acc += bins[hi]
        elif lo > 0:
            lo -= 1
            acc += bins[lo]
        else:
            break
    return rl + (poc + 0.5) * bh, rl + (hi + 1) * bh, rl + lo * bh
