"""Liquidez estimada (evidencia tecnica, NO ordenes reales). Puerto de las secciones 15-16."""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

from .indicators import clamp, isnan, pivot_high, pivot_low


@dataclass
class Liq:
    price: float
    last: int
    order: int
    minor: bool = False
    major: bool = False
    equal: bool = False
    daily: bool = False
    weekly: bool = False
    monthly: bool = False
    vol: bool = False
    disp: bool = False
    base: float = 0.0


class Book:
    def __init__(self):
        self.levels: list[Liq] = []
        self.seq = 0


class LiquidityEngine:
    def __init__(self, p):
        self.p = p
        self.up = Book()
        self.down = Book()
        self.prev_minor_high = math.nan
        self.prev_minor_low = math.nan
        self.prev_high_bar = -1
        self.prev_low_bar = -1

    # ---------------- puntuacion y registro ----------------
    def score(self, s: Liq, ai: int) -> float:
        return clamp(s.base + 5 * (1 - clamp((ai - s.last) / self.p.liquidity_lookback, 0, 1)), 0, 100)

    @staticmethod
    def _refresh(s: Liq):
        s.base = ((20 if s.monthly else 0) + (20 if s.weekly else 0) + (15 if s.equal else 0) + (10 if s.major else 0)
                  + (10 if s.daily else 0) + (5 if s.minor else 0) + (10 if s.vol else 0) + (5 if s.disp else 0))

    def _register(self, book: Book, d, i, raw, source, vol_ev, disp_ev):
        if isnan(raw):
            return
        ai = d.abs0 + i
        price = d.rt(raw)
        lv = book.levels
        idx = bisect.bisect_left(lv, price, key=lambda s: s.price)
        exists = idx < len(lv) and lv[idx].price == price
        if not exists:
            if len(lv) >= self.p.liquidity_capacity:
                w = min(range(len(lv)), key=lambda k: (self.score(lv[k], ai), lv[k].order))
                del lv[w]
                idx = bisect.bisect_left(lv, price, key=lambda s: s.price)
            book.seq += 1
            lv.insert(idx, Liq(price, ai, book.seq))
        s = lv[idx]
        s.last = ai
        s.minor = s.minor or source == 1
        s.major = s.major or source == 2
        s.equal = s.equal or source == 3
        s.daily = s.daily or source == 4
        s.weekly = s.weekly or source == 5
        s.monthly = s.monthly or source == 6
        s.vol = s.vol or vol_ev
        s.disp = s.disp or disp_ev
        self._refresh(s)

    def _expire(self, book: Book, ai: int):
        lb = self.p.liquidity_lookback
        if book.levels and any(ai - s.last > lb for s in book.levels):
            book.levels = [s for s in book.levels if ai - s.last <= lb]

    # ---------------- consumo (toque / barrido) ----------------
    def _consume(self, book: Book, upside: bool, d, i):
        p = self.p
        ai = d.abs0 + i
        touched = swept = exceeded = gap = False
        self._expire(book, ai)
        o, h, l, c = d.o[i], d.h[i], d.l[i], d.c[i]
        pc = d.c[i - 1] if i > 0 else math.nan
        ref = d.ref_atr[i]
        trigger = (h if upside else l) if p.wick_mode else c
        while book.levels:
            idx = 0 if upside else len(book.levels) - 1
            lp = book.levels[idx].price
            if not ((trigger >= lp) if upside else (trigger <= lp)):
                break
            gap_through = (not isnan(pc)) and ((pc < lp and o > lp) if upside else (pc > lp and o < lp))
            within = l <= lp <= h
            pen = (h - lp) if upside else (lp - l)
            rej = (lp - c) if upside else (c - lp)
            gap = gap or gap_through
            touched = touched or within
            swept = swept or (p.wick_mode and not gap_through and within
                              and pen >= ref * p.sweep_penetration_atr and rej >= ref * p.sweep_rejection_atr)
            exceeded = exceeded or (within and pen > 0)
            book.levels.pop(idx)
        return touched, swept, exceeded, gap

    def live_touch(self, upside: bool, high: float, low: float, ai: int) -> bool:
        """Toque intrabarra del nivel mas cercano (equivale a liveTouch del script)."""
        book = self.up if upside else self.down
        n = len(book.levels)
        for k in range(n):
            s = book.levels[k if upside else n - 1 - k]
            if (high < s.price) if upside else (low > s.price):
                break
            if low <= s.price <= high and ai - s.last <= self.p.liquidity_lookback:
                return True
        return False

    # ---------------- paso por barra ----------------
    def on_bar(self, d, i) -> dict:
        p = self.p
        ai = d.abs0 + i
        if p.detect_daily and d.new_day[i]:
            self._register(self.up, d, i, d.prev_dh[i], 4, False, False)
            self._register(self.down, d, i, d.prev_dl[i], 4, False, False)
        if p.detect_weekly and d.new_week[i]:
            self._register(self.up, d, i, d.prev_wh[i], 5, False, False)
            self._register(self.down, d, i, d.prev_wl[i], 5, False, False)
        if p.detect_monthly and d.new_month[i]:
            self._register(self.up, d, i, d.prev_mh[i], 6, False, False)
            self._register(self.down, d, i, d.prev_ml[i], 6, False, False)

        ut, us, ue, ug = self._consume(self.up, True, d, i)
        dt, ds, de, dg = self._consume(self.down, False, d, i)

        mi, ma = p.minor_strength, p.major_strength

        def vol_ev(k):
            return bool(p.use_volume and i - k >= 0 and not isnan(d.rv[i - k]) and d.rv[i - k] >= p.volume_threshold)

        def disp_ev(k):
            return bool(p.use_displacement and i - k >= 0 and not isnan(d.body[i - k]) and d.body[i - k] >= p.displacement_threshold)

        def post(arr, k, fn):
            return fn(arr[max(0, i - k + 1): i + 1])

        minor_high, minor_low = pivot_high(d.h, i, mi), pivot_low(d.l, i, mi)
        major_high, major_low = pivot_high(d.h, i, ma), pivot_low(d.l, i, ma)

        if p.detect_minor:
            if not isnan(minor_high) and post(d.h, mi, max) < minor_high:
                self._register(self.up, d, i, minor_high, 1, vol_ev(mi), disp_ev(mi))
            if not isnan(minor_low) and post(d.l, mi, min) > minor_low:
                self._register(self.down, d, i, minor_low, 1, vol_ev(mi), disp_ev(mi))
        if p.detect_major:
            if not isnan(major_high) and post(d.h, ma, max) < major_high:
                self._register(self.up, d, i, major_high, 2, vol_ev(ma), disp_ev(ma))
            if not isnan(major_low) and post(d.l, ma, min) > major_low:
                self._register(self.down, d, i, major_low, 2, vol_ev(ma), disp_ev(ma))

        a_ref = d.atr[i - mi] if i - mi >= 0 and not isnan(d.atr[i - mi]) else d.safe_atr[i]
        tol = max(a_ref * p.equal_tolerance, d.tick)
        if not isnan(minor_high):
            pb = ai - mi
            eq = (not isnan(self.prev_minor_high) and self.prev_high_bar >= 0 and pb - self.prev_high_bar >= mi
                  and pb - self.prev_high_bar <= p.liquidity_lookback and abs(minor_high - self.prev_minor_high) <= tol)
            if p.detect_equal and eq and post(d.h, mi, max) < minor_high:
                self._register(self.up, d, i, minor_high, 3, vol_ev(mi), disp_ev(mi))
            self.prev_minor_high, self.prev_high_bar = minor_high, pb
        if not isnan(minor_low):
            pb = ai - mi
            eq = (not isnan(self.prev_minor_low) and self.prev_low_bar >= 0 and pb - self.prev_low_bar >= mi
                  and pb - self.prev_low_bar <= p.liquidity_lookback and abs(minor_low - self.prev_minor_low) <= tol)
            if p.detect_equal and eq and post(d.l, mi, min) > minor_low:
                self._register(self.down, d, i, minor_low, 3, vol_ev(mi), disp_ev(mi))
            self.prev_minor_low, self.prev_low_bar = minor_low, pb

        return dict(up_touched=ut, up_sweep=us, up_exceeded=ue, up_gap=ug,
                    down_touched=dt, down_sweep=ds, down_exceeded=de, down_gap=dg)

    def clusters(self, d, i, upside: bool, limit: int = 3):
        """Zonas de liquidez visibles mas cercanas: [(precio_cercano, precio_lejano, evidencia)]."""
        p = self.p
        ai = d.abs0 + i
        close = d.c[i]
        half = max(d.safe_atr[i] * p.box_thickness * 0.5, d.tick)
        gd = max(d.safe_atr[i] * p.merge_atr, half * 2)
        book = self.up if upside else self.down
        n = len(book.levels)
        out, near, far, best = [], None, None, 0.0
        for k in range(n):
            s = book.levels[k if upside else n - 1 - k]
            sc = self.score(s, ai)
            ok = (ai - s.last <= p.liquidity_lookback and (s.price > close if upside else s.price < close)
                  and (not p.wick_mode or (d.h[i] < s.price if upside else d.l[i] > s.price)) and sc >= p.minimum_liquidity_score)
            if not ok:
                continue
            if near is None:
                near, far, best = s.price, s.price, sc
            elif p.merge_nearby and abs(s.price - near) <= gd:
                far, best = s.price, max(best, sc)
            else:
                out.append((near, far, best))
                if len(out) >= limit:
                    return out
                near, far, best = s.price, s.price, sc
        if near is not None and len(out) < limit:
            out.append((near, far, best))
        return out
