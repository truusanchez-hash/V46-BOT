"""Orquestador: Binance WS (datos) -> motor V46 -> Telegram -> BingX."""
from __future__ import annotations

import asyncio
import logging
import math
import os
import time

import aiohttp
from aiohttp import web

from . import __version__
from .bingx import BingX
from .config import Config
from .engine import SymbolEngine, is_selected
from .feeds import HTF, MarketData, to_bingx
from .notify import Telegram, decimals, px, sc, signal_message
from .params import Params
from .trader import Trader, decide

log = logging.getLogger("v46")


def guess_tick(price: float) -> float:
    return 10.0 ** -max(0, 5 - math.floor(math.log10(max(price, 1e-12))))


class App:
    def __init__(self, cfg: Config, p: Params, session: aiohttp.ClientSession):
        self.cfg, self.p, self.s = cfg, p, session
        self.md = MarketData(session, cfg)
        self.tg = Telegram(session, cfg.telegram_token, cfg.chat_id)
        self.bx = BingX(session, cfg)
        self.engines: dict[str, SymbolEngine] = {}
        self.htfs: dict[str, HTF] = {}
        self.locks: dict[str, asyncio.Lock] = {s: asyncio.Lock() for s in cfg.symbols}
        self.dec: dict[str, int] = {}
        self.trader: Trader | None = None

    # ---------------- arranque ----------------
    async def start(self):
        cfg = self.cfg
        try:
            contracts = await self.bx.contracts()
        except Exception as e:  # noqa: BLE001
            log.warning("No pude leer contratos de BingX (%s); uso precision estimada", e)
            contracts = {}
        self.trader = Trader(cfg, self.bx, self.tg, contracts)
        self.contracts = contracts
        if cfg.live:
            try:
                eq, av = await self.bx.balance()
                log.info("Conexion BingX OK. Equity %.2f USDT (disponible %.2f)", eq, av)
            except Exception as e:  # noqa: BLE001
                raise SystemExit(f"BingX rechazó las credenciales o el acceso: {e}") from e
        for sym in cfg.symbols:
            try:
                await self.bootstrap(sym)
            except Exception as e:  # noqa: BLE001
                log.error("No se pudo iniciar %s: %s", sym, e)
        if not self.engines:
            raise SystemExit("Ningún símbolo pudo iniciarse. Revisa SYMBOLS, TIMEFRAME y el acceso a Binance/BingX.")
        if cfg.send_startup:
            await self.tg.send(
                f"🤖 <b>V46 Bot v{__version__} iniciado</b>\n"
                f"Símbolos: {', '.join(self.engines)} | TF {cfg.timeframe}\n"
                f"Modo: <b>{self.trader.mode()}</b> | Datos: {cfg.data_source}/{cfg.binance_market}\n"
                f"Comandos: /status /positions /pause /resume")
        tasks = [self.watchdog(), self.tg.commands(self.on_command), self.trader.monitor(), self.health()]
        if cfg.data_source == "binance":
            tasks.append(self.md.binance_ws(list(self.engines), cfg.timeframe, self.on_kline))
        await asyncio.gather(*tasks)

    async def bootstrap(self, sym: str):
        cfg = self.cfg
        now = int(time.time() * 1000)
        df = await self.md.klines(sym, cfg.timeframe, cfg.history_bars + 1)
        df = df[df.ct <= now].reset_index(drop=True)
        if len(df) < 100:
            raise RuntimeError(f"historial insuficiente ({len(df)} velas)")
        c = self.contracts.get(to_bingx(sym))
        tick = 10.0 ** -int(c["pricePrecision"]) if c and "pricePrecision" in c else guess_tick(float(df.c.iloc[-1]))
        htf = self.htfs.get(sym) or HTF(self.md, sym)
        await htf.refresh()
        eng = SymbolEngine(sym, cfg.timeframe, self.p, tick, cfg.history_bars)
        t0 = time.time()
        eng.bootstrap(df, htf, now)
        self.htfs[sym], self.engines[sym], self.dec[sym] = htf, eng, decimals(tick)
        log.info("%s listo: %d velas, tick %s, precalentamiento %.1fs", sym, len(df), tick, time.time() - t0)

    # ---------------- flujo de velas ----------------
    async def on_kline(self, sym: str, k: dict):
        eng = self.engines.get(sym)
        if not eng or not eng.ready:
            return
        if not k["x"]:
            names = [n for n in eng.live_check(float(k["h"]), float(k["l"]), int(k["t"])) if is_selected(self.cfg.alert_selection, n)]
            if names:
                snap = dict(eng.snap, price=float(k["c"]))
                await self.tg.send(signal_message(snap, names, self.dec[sym]))
            return
        bar = dict(t=int(k["t"]), o=float(k["o"]), h=float(k["h"]), l=float(k["l"]), c=float(k["c"]), v=float(k["v"]), ct=int(k["T"]))
        await self.on_bar(sym, bar)

    async def on_bar(self, sym: str, bar: dict):
        async with self.locks[sym]:
            eng = self.engines[sym]
            if bar["t"] <= eng.last_t:
                return
            if bar["t"] > eng.last_t + eng.tf_ms:
                await self._catch_up(sym)
                return
            await self._process(sym, bar)

    async def catch_up(self, sym: str):
        async with self.locks[sym]:
            await self._catch_up(sym)

    async def _catch_up(self, sym: str):
        eng = self.engines[sym]
        now = int(time.time() * 1000)
        df = await self.md.klines(sym, self.cfg.timeframe, 12)
        rows = df[(df.ct <= now) & (df.t > eng.last_t)].sort_values("t")
        if rows.empty:
            return
        if int(rows.t.iloc[0]) != eng.last_t + eng.tf_ms:
            log.warning("%s: hueco de velas; reconstruyo estado", sym)
            await self.bootstrap(sym)
            return
        for r in rows.itertuples():
            await self._process(sym, dict(t=int(r.t), o=r.o, h=r.h, l=r.l, c=r.c, v=r.v, ct=int(r.ct)))

    async def _process(self, sym: str, bar: dict):
        cfg, eng, htf = self.cfg, self.engines[sym], self.htfs[sym]
        now = int(time.time() * 1000)
        if htf.stale(now):
            try:
                await htf.refresh()
            except Exception as e:  # noqa: BLE001
                log.warning("%s: no pude refrescar velas D/W/M (%s); uso las anteriores", sym, e)
        try:
            res = eng.on_closed_bar(bar, htf, now)
        except Exception:  # noqa: BLE001
            log.exception("%s: error procesando vela", sym)
            return
        snap, names = res["snap"], res["names"]
        await self.trader.on_bar_closed(sym, bar)
        shown = [n for n in names if is_selected(cfg.alert_selection, n)]
        side, trig = decide(cfg, names, snap)
        trade_line = await self.trader.open_trade(sym, side, snap, bar["t"], eng.tf_ms, trig) if side else None
        log.info("%s %s | eventos=%d | confluence=%s", sym, time.strftime("%H:%M", time.gmtime(bar["t"] / 1000)), len(names), snap["confluence"])
        if shown or trade_line:
            await self.tg.send(signal_message(snap, shown or trig, self.dec[sym], trade_line))

    async def watchdog(self):
        """Si el WebSocket falla, recupera la vela por REST ~3 s despues del cierre."""
        last: dict[str, float] = {}
        while True:
            await asyncio.sleep(2)
            now = time.time() * 1000
            for sym, eng in list(self.engines.items()):
                if now > eng.last_t + 2 * eng.tf_ms + self.cfg.poll_grace_seconds * 1000 and now - last.get(sym, 0) > 3000:
                    last[sym] = now
                    try:
                        await self.catch_up(sym)
                    except Exception as e:  # noqa: BLE001
                        log.warning("%s watchdog: %s", sym, e)

    # ---------------- comandos de Telegram ----------------
    async def on_command(self, cmd: str) -> str:
        t = self.trader
        if cmd == "/pause":
            t.paused = True
            return "⏸ Operativa en pausa (las señales siguen llegando)."
        if cmd == "/resume":
            t.paused = False
            return "▶️ Operativa reanudada."
        if cmd == "/positions":
            return await t.positions_text()
        if cmd == "/status":
            lines = [f"<b>V46 Bot</b> | modo {t.mode()} | {'PAUSADO' if t.paused else 'activo'}"]
            for sym, e in self.engines.items():
                s, d = e.snap, self.dec[sym]
                lines.append(f"{sym}: {px(s['price'], d)} | conf {s['confluence_status']} {sc(s['confluence'])} | trend {s['trend_status']}")
            return "\n".join(lines)
        return "Comandos: /status /positions /pause /resume"

    async def health(self):
        port = os.getenv("PORT")
        if not port:
            return
        app = web.Application()
        app.router.add_get("/", lambda r: web.Response(text="ok"))
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(port)).start()
        await asyncio.Event().wait()


async def run():
    cfg, p = Config.load(), Params.from_env()
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if cfg.live:
        log.warning("MODO REAL ACTIVO: se enviaran ordenes a BingX (%s)", cfg.bingx_base)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        await App(cfg, p, session).start()
