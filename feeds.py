"""Datos de mercado: Binance (REST + WebSocket) con respaldo automatico en BingX."""
from __future__ import annotations

import asyncio
import json
import logging
import time

import aiohttp
import numpy as np
import pandas as pd

from . import indicators as ix

log = logging.getLogger("feeds")

INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000,
    "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000, "8h": 28_800_000, "12h": 43_200_000,
    "1d": 86_400_000,
}
COLS = ["t", "o", "h", "l", "c", "v", "ct"]


def to_bingx(symbol: str) -> str:
    return f"{symbol[:-4]}-USDT" if symbol.endswith("USDT") else symbol


def close_time(t: int, interval: str) -> int:
    if interval == "1M":
        return int((pd.Timestamp(t, unit="ms") + pd.DateOffset(months=1)).value // 10**6) - 1
    if interval == "1w":
        return t + 604_800_000 - 1
    return t + INTERVAL_MS[interval] - 1


class MarketData:
    def __init__(self, session: aiohttp.ClientSession, cfg):
        self.s = session
        self.cfg = cfg
        self.dead: dict[str, float] = {}  # fuente -> instante hasta el que se evita

    # ---------------- REST ----------------
    async def _binance(self, symbol, interval, limit):
        if self.cfg.binance_market == "spot":
            url, lim = "https://api.binance.com/api/v3/klines", min(limit, 1000)
        else:
            url, lim = "https://fapi.binance.com/fapi/v1/klines", min(limit, 1500)
        async with self.s.get(url, params={"symbol": symbol, "interval": interval, "limit": lim}) as r:
            if r.status in (403, 418, 429, 451):
                raise RuntimeError(f"Binance HTTP {r.status} (bloqueo geografico o limite de peticiones)")
            r.raise_for_status()
            rows = await r.json()
        return pd.DataFrame(
            [[int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5]), int(k[6])] for k in rows],
            columns=COLS,
        )

    async def _bingx(self, symbol, interval, limit):
        url = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
        async with self.s.get(url, params={"symbol": to_bingx(symbol), "interval": interval, "limit": min(limit, 1440)}) as r:
            r.raise_for_status()
            js = await r.json(content_type=None)
        if js.get("code") not in (0, None):
            raise RuntimeError(f"BingX klines: {js.get('code')} {js.get('msg')}")
        out = []
        for k in js.get("data") or []:
            if isinstance(k, dict):
                t, o, h, l, c, v = k["time"], k["open"], k["high"], k["low"], k["close"], k["volume"]
            else:  # formato en lista [t, o, h, l, c, v]
                t, o, h, l, c, v = k[0], k[1], k[2], k[3], k[4], k[5]
            t = int(t)
            out.append([t, float(o), float(h), float(l), float(c), float(v), close_time(t, interval)])
        df = pd.DataFrame(out, columns=COLS).drop_duplicates("t").sort_values("t").reset_index(drop=True)
        return df

    async def klines(self, symbol: str, interval: str, limit: int) -> pd.DataFrame:
        order = [self.cfg.data_source] + [x for x in ("binance", "bingx") if x != self.cfg.data_source]
        err = None
        for src in order:
            if self.dead.get(src, 0) > time.time():
                continue
            try:
                df = await (self._binance if src == "binance" else self._bingx)(symbol, interval, limit)
                if len(df):
                    return df
                raise RuntimeError("respuesta vacia")
            except Exception as e:  # noqa: BLE001
                err = e
                log.warning("klines %s %s via %s fallo: %s", symbol, interval, src, e)
                if "HTTP" in str(e):
                    self.dead[src] = time.time() + 300
        raise RuntimeError(f"No se pudieron obtener velas de {symbol}: {err}")

    # ---------------- WebSocket Binance ----------------
    async def binance_ws(self, symbols, interval, on_kline):
        base = ("wss://stream.binance.com:9443/stream?streams=" if self.cfg.binance_market == "spot"
                else "wss://fstream.binance.com/stream?streams=")
        url = base + "/".join(f"{s.lower()}@kline_{interval}" for s in symbols)
        backoff = 1
        while True:
            try:
                async with self.s.ws_connect(url, heartbeat=20, receive_timeout=90) as ws:
                    log.info("WebSocket Binance conectado (%d simbolos)", len(symbols))
                    backoff = 1
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            data = json.loads(msg.data).get("data", {})
                            if data.get("e") == "kline":
                                await on_kline(data["s"], data["k"])
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("WebSocket Binance caido (%s); reintento en %ss. El watchdog REST cubre mientras tanto.", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)


class HTF:
    """Velas diaria / semanal / mensual para medias moviles y niveles de periodo."""

    def __init__(self, md: MarketData, symbol: str):
        self.md, self.symbol = md, symbol
        self.d1 = self.w1 = self.m1 = None
        self.loaded_at = 0

    async def refresh(self):
        d1, w1, m1 = await asyncio.gather(
            self.md.klines(self.symbol, "1d", 450),
            self.md.klines(self.symbol, "1w", 300),
            self.md.klines(self.symbol, "1M", 60),
        )
        self.d1, self.w1, self.m1 = d1, w1, m1
        self.loaded_at = int(time.time() * 1000)

    def stale(self, now_ms: int) -> bool:
        return self.d1 is None or now_ms - self.loaded_at > 1_800_000 or now_ms // 86_400_000 != self.loaded_at // 86_400_000

    def prev_hl(self, times):
        out = []
        for df in (self.d1, self.w1, self.m1):
            out.extend(ix.prev_period_hl(df.t.to_numpy(), df.h.to_numpy(), df.l.to_numpy(), df.ct.to_numpy(), times))
        return out  # dh, dl, wh, wl, mh, ml

    def ma_ctx(self, now_ms: int) -> dict:
        """Medias 'confirmadas' (valor de la vela cerrada anterior) y 'live' (incluye la vela en curso)."""

        def pick(df, fn):
            arr = fn(df.c.to_numpy())
            forming = 1 if df.ct.iloc[-1] > now_ms else 0
            conf = arr[-1 - forming] if len(arr) > forming else np.nan
            return float(conf), float(arr[-1])

        out = {}
        for k, (df, fn) in {
            "s200d": (self.d1, lambda a: ix.sma(a, 200)), "s50d": (self.d1, lambda a: ix.sma(a, 50)),
            "e20w": (self.w1, lambda a: ix.ema(a, 20)), "s50w": (self.w1, lambda a: ix.sma(a, 50)),
            "e50w": (self.w1, lambda a: ix.ema(a, 50)), "s200w": (self.w1, lambda a: ix.sma(a, 200)),
            "e21w": (self.w1, lambda a: ix.ema(a, 21)),
        }.items():
            out[k + "_c"], out[k + "_l"] = pick(df, fn)
        # cruce semanal EMA20/EMA50 en la ultima vela semanal cerrada
        wc = self.w1.c.to_numpy()
        e20, e50 = ix.ema(wc, 20), ix.ema(wc, 50)
        forming = 1 if self.w1.ct.iloc[-1] > now_ms else 0
        j = len(wc) - 1 - forming
        out["wbull_t"] = out["wbear_t"] = None
        if j >= 1:
            t = int(self.w1.t.iloc[j])
            if e20[j] > e50[j] and e20[j - 1] <= e50[j - 1]:
                out["wbull_t"] = t
            if e20[j] < e50[j] and e20[j - 1] >= e50[j - 1]:
                out["wbear_t"] = t
        return out
