"""Motor por simbolo: replica la logica del indicador V46 sobre velas cerradas."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from . import indicators as ix
from .divergence import DivergenceEngine
from .feeds import INTERVAL_MS
from .indicators import isnan, nan
from .liquidity import LiquidityEngine
from .structure import StructureEngine

# ---- Eventos y categorias (identicos al selector de alertas del Pine) ----
CATEGORY: dict[str, str] = {}


def _cat(cat, names):
    for n in names:
        CATEGORY[n] = cat


_cat("Moving Averages", ["Confirmed Weekly EMA Bullish Cross", "Confirmed Weekly EMA Bearish Cross",
                         "Price Above 200D SMA", "Price Below 200D SMA", "Price Above 200W SMA", "Price Below 200W SMA"])
_cat("Structure", ["Confirmed Bullish Breakout", "Confirmed Bearish Breakdown", "Confirmed Bullish Retest",
                   "Confirmed Bearish Retest", "False Bullish Breakout", "False Bearish Breakdown",
                   "Confirmed Support Reaction", "Confirmed Resistance Reaction"])
_cat("Liquidity", ["Upside Liquidity Reached", "Downside Liquidity Reached", "Confirmed Upside Liquidity Sweep",
                  "Confirmed Downside Liquidity Sweep", "Upside Liquidity Exceeded", "Downside Liquidity Exceeded",
                  "Upside Liquidity Gap", "Downside Liquidity Gap"])
_cat("Divergence", ["Confirmed Bullish RSI Divergence", "Confirmed Bearish RSI Divergence"])
_cat("Price Meter", ["Price Meter Oversold", "Price Meter Overbought", "Price Meter Oversold Recovery",
                    "Price Meter Overbought Weakening", "Price Meter Bullish Momentum", "Price Meter Bearish Momentum"])
_cat("MACD", ["Confirmed MACD Bullish Cross", "Confirmed MACD Bearish Cross"])
_cat("ADX and DMI", ["ADX Strong Trend", "DMI Bullish Cross", "DMI Bearish Cross"])


def is_selected(selection: str, event: str) -> bool:
    return selection == "All" or selection == event or selection == CATEGORY.get(event)


def _cross(a, b, i, over=True):
    if i < 1:
        return False
    bi = b if np.isscalar(b) else b[i]
    bp = b if np.isscalar(b) else b[i - 1]
    x, x1 = a[i], a[i - 1]
    if isnan(x) or isnan(x1) or isnan(bi) or isnan(bp):
        return False
    return bool(x > bi and x1 <= bp) if over else bool(x < bi and x1 >= bp)


def _f(x):
    return None if isnan(x) else float(x)


def build_data(t, o, h, l, c, v, htf, p, tick, abs0):
    """Calcula todas las series vectorizadas (no miran al futuro)."""
    d = SimpleNamespace(t=t, o=o, h=h, l=l, c=c, v=v, abs0=abs0, tick=tick)
    d.rt = lambda x: round(round(x / tick) * tick, 12)
    a = ix.atr(h, l, c, p.atr_length)
    pa = np.r_[nan, a[:-1]]
    d.atr = a
    d.safe_atr = np.maximum(np.where(np.isnan(a), h - l, a), 2 * tick)
    d.ref_atr = np.maximum(np.where(np.isnan(pa), d.safe_atr, pa), 2 * tick)
    va = ix.sma(v, p.volume_length)
    pva = np.r_[nan, va[:-1]]
    d.vol_ok = ~np.isnan(v) & ~np.isnan(pva) & (pva > 0)
    d.rv = np.where(d.vol_ok, v / np.where(pva > 0, pva, 1.0), nan)
    d.body = np.abs(c - o) / d.ref_atr

    d.rsi = ix.rsi(c, p.meter_rsi_length)
    hh, ll = ix.rmax(h, p.stoch_length), ix.rmin(l, p.stoch_length)
    rng = hh - ll
    stoch = np.where(rng > 0, np.clip(100 * (c - ll) / rng, 0, 100), nan)
    d.stoch = stoch
    d.mfi = ix.mfi((h + l + c) / 3, v, p.mfi_length)
    d.mom = np.clip(50 + 25 * (c - ix.ema(c, p.momentum_length)) / d.safe_atr, 0, 100)
    ready = ~np.isnan(d.rsi) & ~np.isnan(stoch) & ~np.isnan(d.mom)
    mfi_ready = p.meter_use_mfi & d.vol_ok & ~np.isnan(d.mfi)
    raw = np.where(ready, (d.rsi * 35 + stoch * 30 + d.mom * 15 + np.where(mfi_ready, d.mfi * 20, 0.0))
                   / np.where(mfi_ready, 100.0, 80.0), nan)
    d.meter = np.where(ready, np.clip(ix.ema(raw, p.meter_smoothing), 0, 100), nan)

    d.macd, d.macd_sig, d.macd_hist = ix.macd(c, p.macd_fast, p.macd_slow, p.macd_signal)
    d.dip, d.dim, d.adx = ix.dmi(h, l, c, p.dmi_length, p.adx_smoothing)
    ch = np.r_[0.0, np.sign(np.diff(c))]
    d.obv = np.cumsum(ch * np.where(np.isnan(v), 0.0, v))
    d.obv_avg = ix.ema(d.obv, 20)

    day, week, month = ix.day_ids(t), ix.week_ids(t), ix.month_ids(t)
    d.new_day, d.new_week, d.new_month = ix.changed(day), ix.changed(week), ix.changed(month)
    ids = {"Daily": day, "Weekly": week}.get(p.vwap_period, month)
    d.vwap = ix.period_vwap((h + l + c) / 3, v, ids)
    d.prev_dh, d.prev_dl, d.prev_wh, d.prev_wl, d.prev_mh, d.prev_ml = htf.prev_hl(t)
    return d


class SymbolEngine:
    def __init__(self, symbol: str, tf: str, p, tick: float, history: int):
        self.symbol, self.tf, self.p, self.tick, self.history = symbol, tf, p, tick, history
        self.tf_ms = INTERVAL_MS[tf]
        self.structure = StructureEngine(p)
        self.liq = LiquidityEngine(p)
        self.div = DivergenceEngine(p)
        self.abs0 = 0
        self.last_t = 0
        self.ready = False
        self.sent: set = set()
        self.snap: dict | None = None
        self.prev_ctx = None
        self.prev_close = nan
        self.seen_wcross: set = set()

    # ------------------------------------------------------------------
    def _set(self, df):
        self.t = df.t.to_numpy(dtype=np.int64)
        self.o, self.h, self.l, self.c, self.v = (df[k].to_numpy(dtype=float) for k in ("o", "h", "l", "c", "v"))

    def _build(self, htf):
        self.d = build_data(self.t, self.o, self.h, self.l, self.c, self.v, htf, self.p, self.tick, self.abs0)

    def bootstrap(self, df, htf, now_ms: int):
        self._set(df)
        self._build(htf)
        for i in range(len(self.t)):
            self._step(i)
        self.last_t = int(self.t[-1])
        ctx = htf.ma_ctx(now_ms)
        self.prev_ctx, self.prev_close = ctx, float(self.c[-1])
        self.seen_wcross = {x for x in (ctx["wbull_t"], ctx["wbear_t"]) if x}
        self.snap = self._snapshot(ctx, len(self.t) - 1)
        self.ready = True

    def _step(self, i):
        so = self.structure.on_bar(self.d, i)
        lo = self.liq.on_bar(self.d, i)
        bull, bear = self.div.on_bar(self.d, i)
        return so, lo, bull, bear

    # ------------------------------------------------------------------
    def on_closed_bar(self, bar: dict, htf, now_ms: int) -> dict:
        self.t = np.append(self.t, int(bar["t"]))
        self.o, self.h, self.l = np.append(self.o, bar["o"]), np.append(self.h, bar["h"]), np.append(self.l, bar["l"])
        self.c, self.v = np.append(self.c, bar["c"]), np.append(self.v, bar["v"])
        if len(self.t) > self.history + 300:
            cut = len(self.t) - self.history
            self.t, self.o, self.h, self.l, self.c, self.v = (a[cut:] for a in (self.t, self.o, self.h, self.l, self.c, self.v))
            self.abs0 += cut
        self._build(htf)
        i = len(self.t) - 1
        d, bt = self.d, int(bar["t"])
        so, lo, bull, bear = self._step(i)
        ctx = htf.ma_ctx(now_ms)

        names: list[str] = []
        if lo["up_touched"] and (bt, True) not in self.sent:
            names.append("Upside Liquidity Reached")
        if lo["down_touched"] and (bt, False) not in self.sent:
            names.append("Downside Liquidity Reached")
        self.sent.update({(bt, True), (bt, False)})
        if len(self.sent) > 100:
            self.sent = {x for x in self.sent if x[0] >= bt - 20 * self.tf_ms}

        # medias moviles (valores confirmados)
        close = float(self.c[-1])
        pc = self.prev_ctx
        if ctx["wbull_t"] and ctx["wbull_t"] not in self.seen_wcross:
            names.append("Confirmed Weekly EMA Bullish Cross")
            self.seen_wcross.add(ctx["wbull_t"])
        if ctx["wbear_t"] and ctx["wbear_t"] not in self.seen_wcross:
            names.append("Confirmed Weekly EMA Bearish Cross")
            self.seen_wcross.add(ctx["wbear_t"])
        for key, up_name, dn_name in (("s200d_c", "Price Above 200D SMA", "Price Below 200D SMA"),
                                      ("s200w_c", "Price Above 200W SMA", "Price Below 200W SMA")):
            cur, prv = ctx[key], pc[key]
            if not (isnan(cur) or isnan(prv) or isnan(self.prev_close)):
                if close > cur and self.prev_close <= prv:
                    names.append(up_name)
                if close < cur and self.prev_close >= prv:
                    names.append(dn_name)
        self.prev_ctx, self.prev_close = ctx, close

        flags = [
            (so["bull_breakout"], "Confirmed Bullish Breakout"), (so["bear_breakdown"], "Confirmed Bearish Breakdown"),
            (so["bull_retest"], "Confirmed Bullish Retest"), (so["bear_retest"], "Confirmed Bearish Retest"),
            (so["false_bull"], "False Bullish Breakout"), (so["false_bear"], "False Bearish Breakdown"),
            (so["support_reaction"], "Confirmed Support Reaction"), (so["resistance_reaction"], "Confirmed Resistance Reaction"),
            (lo["up_sweep"], "Confirmed Upside Liquidity Sweep"), (lo["down_sweep"], "Confirmed Downside Liquidity Sweep"),
            (lo["up_exceeded"], "Upside Liquidity Exceeded"), (lo["down_exceeded"], "Downside Liquidity Exceeded"),
            (lo["up_gap"], "Upside Liquidity Gap"), (lo["down_gap"], "Downside Liquidity Gap"),
            (bull, "Confirmed Bullish RSI Divergence"), (bear, "Confirmed Bearish RSI Divergence"),
            (_cross(d.meter, 20, i, False), "Price Meter Oversold"), (_cross(d.meter, 80, i, True), "Price Meter Overbought"),
            (_cross(d.meter, 20, i, True), "Price Meter Oversold Recovery"), (_cross(d.meter, 80, i, False), "Price Meter Overbought Weakening"),
            (_cross(d.meter, 50, i, True), "Price Meter Bullish Momentum"), (_cross(d.meter, 50, i, False), "Price Meter Bearish Momentum"),
            (_cross(d.macd, d.macd_sig, i, True), "Confirmed MACD Bullish Cross"), (_cross(d.macd, d.macd_sig, i, False), "Confirmed MACD Bearish Cross"),
            (_cross(d.adx, self.p.adx_threshold, i, True), "ADX Strong Trend"),
            (_cross(d.dip, d.dim, i, True), "DMI Bullish Cross"), (_cross(d.dip, d.dim, i, False), "DMI Bearish Cross"),
        ]
        names += [n for ok, n in flags if ok]
        self.snap = self._snapshot(ctx, i)
        self.last_t = bt
        return dict(t=bt, names=names, snap=self.snap)

    def live_check(self, high: float, low: float, t_open: int) -> list[str]:
        """Toque intrabarra de liquidez (una vez por lado y por vela)."""
        if not (self.ready and self.p.wick_mode):
            return []
        ai = self.d.abs0 + len(self.t)
        out = []
        for up, nm in ((True, "Upside Liquidity Reached"), (False, "Downside Liquidity Reached")):
            if (t_open, up) not in self.sent and self.liq.live_touch(up, high, low, ai):
                self.sent.add((t_open, up))
                out.append(nm)
        return out

    # ------------------------------------------------------------------
    def _snapshot(self, ctx, i) -> dict:
        d, close = self.d, float(self.c[i])

        def w(a, b, wt):
            return 0.0 if isnan(a) or isnan(b) else wt if a > b else wt * 0.5 if a == b else 0.0

        def aw(a, b, wt):
            return 0.0 if isnan(a) or isnan(b) else wt

        trend = nan
        if ctx:
            pairs = [(close, ctx["s200d_c"], 25), (close, ctx["e20w_c"], 20), (close, ctx["s50w_c"], 15),
                     (close, ctx["e50w_c"], 15), (ctx["e20w_c"], ctx["e50w_c"], 25)]
            den = sum(aw(a, b, x) for a, b, x in pairs)
            trend = 100 * sum(w(a, b, x) for a, b, x in pairs) / den if den > 0 else nan
        trend_status = ("NO DATA" if isnan(trend) else "STRONG BULLISH" if trend >= 80 else "BULLISH" if trend >= 60
                        else "NEUTRAL" if trend > 40 else "BEARISH" if trend > 20 else "STRONG BEARISH")

        num = den = 0.0
        if not isnan(trend):
            num += trend * 0.40
            den += 40
        hist = d.macd_hist[i]
        if not isnan(hist):
            num += 15 if hist > 0 else 0 if hist < 0 else 7.5
            den += 15
        if not isnan(d.rsi[i]):
            num += d.rsi[i] * 0.15
            den += 15
        dp, dm = d.dip[i], d.dim[i]
        if not isnan(dp) and not isnan(dm):
            num += 10 if dp > dm else 0 if dm > dp else 5
            den += 10
        if d.vol_ok[i] and not isnan(d.obv_avg[i]):
            num += 10 if d.obv[i] > d.obv_avg[i] else 0 if d.obv[i] < d.obv_avg[i] else 5
            den += 10
        if not isnan(d.vwap[i]):
            num += w(close, d.vwap[i], 10)
            den += 10
        conf = 100 * num / den if den >= 65 else nan
        conf_status = ("N/A" if isnan(conf) else "STRONG BULLISH" if conf >= 75 else "BULLISH" if conf >= 60
                       else "MIXED" if conf > 40 else "BEARISH" if conf > 25 else "STRONG BEARISH")

        m = d.meter[i]
        meter_status = ("NO DATA" if isnan(m) else "OVERSOLD" if m <= 20 else "NEAR OVERSOLD" if m < 40 else "NEUTRAL" if m <= 60
                        else "NEAR OVERBOUGHT" if m < 80 else "OVERBOUGHT")
        adx = d.adx[i]
        adx_status = "N/A" if isnan(adx) else "STRONG" if adx >= self.p.adx_threshold else "WEAK" if adx < 20 else "DEVELOPING"
        sup, res = self.structure.visible(d, i)
        poc, vah, val = ix.volume_profile(self.h, self.l, self.v, self.p.profile_lookback, self.p.profile_rows, self.p.value_area_percent)
        return dict(
            symbol=self.symbol, tf=self.tf, price=close, atr=_f(d.atr[i]), t=int(self.t[i]),
            trend=_f(trend), trend_status=trend_status, confluence=_f(conf), confluence_status=conf_status,
            macd_status="N/A" if isnan(hist) else "BULLISH" if hist > 0 else "BEARISH" if hist < 0 else "NEUTRAL",
            adx=_f(adx), adx_status=adx_status,
            dmi_status="N/A" if isnan(dp) or isnan(dm) else "BULLISH" if dp > dm else "BEARISH" if dm > dp else "NEUTRAL",
            rsi=_f(d.rsi[i]), meter=_f(m), meter_status=meter_status, rel_volume=_f(d.rv[i]),
            vwap=_f(d.vwap[i]), poc=_f(poc), vah=_f(vah), val=_f(val),
            support=[(a, b, c_) for a, b, c_ in sup], resistance=[(a, b, c_) for a, b, c_ in res],
            liq_up=self.liq.clusters(d, i, True), liq_down=self.liq.clusters(d, i, False),
            ma={k: _f(v) for k, v in (ctx or {}).items() if k.endswith("_c")},
        )
