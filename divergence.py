"""Divergencia RSI confirmada (seccion 18)."""
from __future__ import annotations

import math

from .indicators import isnan, pivot_high, pivot_low


class DivergenceEngine:
    def __init__(self, p):
        self.p = p
        self.low_price = math.nan
        self.low_rsi = math.nan
        self.low_bar = -1
        self.high_price = math.nan
        self.high_rsi = math.nan
        self.high_bar = -1

    def on_bar(self, d, i):
        p = self.p
        bull = bear = False
        n = p.divergence_strength
        if not p.enable_divergence or i - n < 0:
            return bull, bear
        pivot_rsi = d.rsi[i - n]
        pb = d.abs0 + i - n
        dl, dh = pivot_low(d.l, i, n), pivot_high(d.h, i, n)
        if not isnan(dl) and not isnan(pivot_rsi):
            sp = pb - self.low_bar
            bull = (self.low_bar >= 0 and p.divergence_min_bars <= sp <= p.divergence_max_bars
                    and dl < self.low_price and pivot_rsi > self.low_rsi)
            self.low_price, self.low_rsi, self.low_bar = dl, pivot_rsi, pb
        if not isnan(dh) and not isnan(pivot_rsi):
            sp = pb - self.high_bar
            bear = (self.high_bar >= 0 and p.divergence_min_bars <= sp <= p.divergence_max_bars
                    and dh > self.high_price and pivot_rsi < self.high_rsi)
            self.high_price, self.high_rsi, self.high_bar = dh, pivot_rsi, pb
        return bull, bear
