"""Soporte / resistencia con rupturas, retests, falsas rupturas y reacciones
(puerto fiel de la seccion 14 del Pine Script V46)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .indicators import clamp, isnan, pivot_high, pivot_low


@dataclass
class Structure:
    price: float
    role: int  # 1 = soporte, -1 = resistencia
    created: int
    last_evidence: int
    reactions: int = 0
    retests: int = 0
    last_reaction: int = -1_000_000
    daily: bool = False
    weekly: bool = False
    monthly: bool = False
    major: bool = False
    rejection: float = 0.0
    vol_ev: float = 0.0
    break_count: int = 0
    last_break: int = -1
    prev_role: int = 0
    breakout_quality: bool = False
    awaiting_retest: bool = False
    watching_false: bool = False
    provisional: bool = False
    prev_provisional: bool = False


def _vol_score(rv: float) -> float:
    return 0.0 if isnan(rv) else clamp((rv - 1) * 10, 0, 15)


class StructureEngine:
    def __init__(self, p):
        self.p = p
        self.items: list[Structure] = []

    def score(self, s: Structure, ai: int) -> float:
        p = self.p
        source = (5.0 if s.daily else 0) + (8.0 if s.weekly else 0) + (12.0 if s.monthly else 0) + (10.0 if s.major else 0)
        recency = 5 * (1 - clamp((ai - s.last_evidence) / p.sr_lookback, 0, 1))
        return clamp(
            source + min(20, s.reactions * 5) + clamp(s.rejection * 10, 0, 15) + clamp(s.vol_ev, 0, 15)
            + min(10, s.retests * 5) + recency,
            0, 100,
        )

    def _evict(self, ai: int):
        if len(self.items) >= self.p.sr_capacity:
            weakest, mn = 0, 1e20
            for k, s in enumerate(self.items):
                sc = -100.0 if ai - s.last_evidence > self.p.sr_lookback else self.score(s, ai)
                if sc < mn:
                    weakest, mn = k, sc
            del self.items[weakest]

    def register(self, d, i, raw, role, source, rejection, rv):
        if isnan(raw):
            return
        p = self.p
        ai = d.abs0 + i
        price = d.rt(raw)
        tol = max(d.ref_atr[i] * p.sr_merge_atr, d.tick)
        best, bd = -1, 1e20
        for k, s in enumerate(self.items):
            dist = abs(s.price - price)
            if ai - s.last_evidence <= p.sr_lookback and dist <= tol and dist < bd:
                best, bd = k, dist
        if best < 0:
            self._evict(ai)
            self.items.append(Structure(price, role, ai, ai))
            best = len(self.items) - 1
        s = self.items[best]
        s.last_evidence = ai
        s.major = s.major or source == 1
        s.daily = s.daily or source == 2
        s.weekly = s.weekly or source == 3
        s.monthly = s.monthly or source == 4
        s.rejection = max(s.rejection, rejection)
        s.vol_ev = max(s.vol_ev, _vol_score(rv))

    def on_bar(self, d, i) -> dict:
        p = self.p
        ai = d.abs0 + i
        n = p.sr_pivot_strength
        ev = dict(bull_breakout=False, bear_breakdown=False, bull_retest=False, bear_retest=False,
                  false_bull=False, false_bear=False, support_reaction=False, resistance_reaction=False,
                  bull_breakout_price=math.nan, bear_breakdown_price=math.nan)

        # --- registro de niveles (pivotes y apertura de dia/semana/mes) ---
        ph, pl = pivot_high(d.h, i, n), pivot_low(d.l, i, n)
        post_low = d.l[max(0, i - n + 1): i + 1].min()
        post_high = d.h[max(0, i - n + 1): i + 1].max()
        patr = max(d.atr[i - n] if i - n >= 0 and not isnan(d.atr[i - n]) else d.safe_atr[i], d.tick)
        rv_p = d.rv[i - n] if i - n >= 0 else math.nan
        if not isnan(ph):
            self.register(d, i, ph, -1, 1, max(0.0, (ph - post_low) / patr), rv_p)
        if not isnan(pl):
            self.register(d, i, pl, 1, 1, max(0.0, (post_high - pl) / patr), rv_p)
        if p.sr_include_daily and d.new_day[i]:
            self.register(d, i, d.prev_dh[i], -1, 2, 0, math.nan)
            self.register(d, i, d.prev_dl[i], 1, 2, 0, math.nan)
        if p.sr_include_weekly and d.new_week[i]:
            self.register(d, i, d.prev_wh[i], -1, 3, 0, math.nan)
            self.register(d, i, d.prev_wl[i], 1, 3, 0, math.nan)
        if p.sr_include_monthly and d.new_month[i]:
            self.register(d, i, d.prev_mh[i], -1, 4, 0, math.nan)
            self.register(d, i, d.prev_ml[i], 1, 4, 0, math.nan)

        if not self.items:
            return ev

        o, h, l, c = d.o[i], d.h[i], d.l[i], d.c[i]
        pc = d.c[i - 1] if i > 0 else math.nan
        ref = d.ref_atr[i]
        touch_tol = ref * p.reaction_tolerance_atr
        close_buf = ref * p.breakout_atr
        rej_buf = ref * p.reaction_minimum_atr
        rt_tol = ref * p.retest_tolerance_atr
        rt_buf = ref * p.retest_close_atr
        rv = d.rv[i]
        vol_ok = bool(d.vol_ok[i])
        quality = d.body[i] >= p.breakout_body_atr and (not p.breakout_volume_required or (vol_ok and rv >= p.breakout_volume_threshold))

        for idx in range(len(self.items) - 1, -1, -1):
            s = self.items[idx]
            level = s.price
            if ai - s.last_evidence > p.sr_lookback:
                del self.items[idx]
                continue
            if ai <= s.created:
                continue
            skip = False

            if s.watching_false:
                elapsed = ai - s.last_break
                if elapsed > p.false_breakout_window:
                    s.watching_false = False
                elif elapsed > 0:
                    f_bull = s.role == 1 and s.prev_role == -1 and c < level - close_buf
                    f_bear = s.role == -1 and s.prev_role == 1 and c > level + close_buf
                    if f_bull or f_bear:
                        ev["false_bull"] = ev["false_bull"] or f_bull
                        ev["false_bear"] = ev["false_bear"] or f_bear
                        s.role = s.prev_role
                        s.awaiting_retest = False
                        s.watching_false = False
                        s.provisional = s.prev_provisional
                        s.break_count = 0
                        s.breakout_quality = False
                        s.last_evidence = ai
                        skip = True

            if s.awaiting_retest and not skip:
                elapsed = ai - s.last_break
                if elapsed > p.retest_window:
                    s.awaiting_retest = False
                elif elapsed > 0:
                    sup = s.role == 1 and abs(l - level) <= rt_tol and c > level + rt_buf
                    res = s.role == -1 and abs(h - level) <= rt_tol and c < level - rt_buf
                    if sup or res:
                        s.retests += 1
                        s.last_evidence = ai
                        s.awaiting_retest = False
                        s.provisional = False
                        if sup:
                            ev["bull_retest"] = True
                        if res:
                            ev["bear_retest"] = True

            if not skip:
                up = s.role == -1 and c > level + close_buf
                down = s.role == 1 and c < level - close_buf
                if up or down:
                    dq = quality and ((c > o) if up else (c < o))
                    if s.break_count == 0:
                        fresh = (not isnan(pc)) and ((pc <= level + close_buf) if up else (pc >= level - close_buf))
                        if fresh:
                            s.break_count = 1
                            s.breakout_quality = dq
                    else:
                        s.break_count += 1
                        s.breakout_quality = s.breakout_quality or dq
                    if s.break_count >= p.breakout_confirm_bars and s.breakout_quality:
                        old = s.role
                        s.prev_role = old
                        s.prev_provisional = s.provisional
                        s.role = -old
                        s.last_break = ai
                        s.last_evidence = ai
                        s.awaiting_retest = True
                        s.watching_false = True
                        s.provisional = True
                        s.break_count = 0
                        s.breakout_quality = False
                        if old == -1:
                            ev["bull_breakout"] = True
                            ev["bull_breakout_price"] = level
                        else:
                            ev["bear_breakdown"] = True
                            ev["bear_breakdown_price"] = level
                else:
                    s.break_count = 0
                    s.breakout_quality = False

            if ai - s.last_reaction >= p.reaction_gap and not skip and s.last_break != ai and not s.provisional:
                sup = s.role == 1 and abs(l - level) <= touch_tol and c >= level + rej_buf
                res = s.role == -1 and abs(h - level) <= touch_tol and c <= level - rej_buf
                if sup or res:
                    s.reactions += 1
                    s.last_reaction = ai
                    s.last_evidence = ai
                    s.rejection = max(s.rejection, (c - l) / ref if sup else (h - c) / ref)
                    s.vol_ev = max(s.vol_ev, _vol_score(rv))
                    ev["support_reaction"] = ev["support_reaction"] or sup
                    ev["resistance_reaction"] = ev["resistance_reaction"] or res
        return ev

    def visible(self, d, i):
        """Niveles visibles: los mejores N por lado, ordenados por evidencia y cercania."""
        p = self.p
        ai = d.abs0 + i
        close, safe = d.c[i], d.safe_atr[i]
        cand = []
        for s in self.items:
            sc = self.score(s, ai)
            if ai - s.last_evidence <= p.sr_lookback and (s.price < close if s.role == 1 else s.price > close) and sc >= p.sr_minimum_score:
                cand.append((sc - abs(s.price - close) / safe * p.sr_distance_weight, sc, s))
        cand.sort(key=lambda x: -x[0])
        sep = max(safe * p.sr_separation_atr, d.tick)
        sup, res = [], []
        for _, sc, s in cand:
            lst = sup if s.role == 1 else res
            if len(lst) < p.sr_levels_per_side and all(abs(x[0] - s.price) > sep for x in lst):
                lst.append((s.price, sc, s.provisional))
        return sorted(sup, key=lambda x: -x[0]), sorted(res, key=lambda x: x[0])
