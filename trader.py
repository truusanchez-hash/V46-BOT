"""Gestion de operaciones: señal -> riesgo -> orden en BingX (o paper trading si DRY_RUN)."""
from __future__ import annotations

import asyncio
import logging
import math

from .feeds import to_bingx

log = logging.getLogger("trader")


def decide(cfg, names: list[str], snap: dict):
    """Convierte eventos del indicador en una direccion operable (o None)."""
    ns = set(names)
    longs, shorts = ns & cfg.long_triggers, ns & cfg.short_triggers
    if bool(longs) == bool(shorts):  # ninguno, o señales contradictorias
        return None, []
    conf, adx = snap.get("confluence"), snap.get("adx")
    if conf is None:
        return None, []
    if cfg.min_adx > 0 and (adx is None or adx < cfg.min_adx):
        return None, []
    if longs and conf >= cfg.min_conf_long:
        return "LONG", sorted(longs)
    if shorts and conf <= cfg.min_conf_short:
        return "SHORT", sorted(shorts)
    return None, []


class Trader:
    def __init__(self, cfg, bx, tg, contracts: dict):
        self.cfg, self.bx, self.tg, self.contracts = cfg, bx, tg, contracts
        self.paused = False
        self.paper: dict[str, dict] = {}
        self.live_pos: dict[str, dict] = {}
        self.paper_equity = cfg.paper_equity
        self.last_trade: dict[str, int] = {}
        self.day, self.day_trades = -1, 0
        self.prepared: set[str] = set()
        self._hedge: bool | None = None

    # ---------------- utilidades ----------------
    def mode(self) -> str:
        if not self.cfg.trading_enabled:
            return "SOLO SEÑALES"
        return "REAL (BingX)" if self.cfg.live else "PAPER (DRY_RUN)"

    def info(self, sym: str):
        c = self.contracts.get(to_bingx(sym), {})
        pp, qp = int(c.get("pricePrecision", 2)), int(c.get("quantityPrecision", 3))
        return pp, qp, float(c.get("tradeMinQuantity") or 0), float(c.get("tradeMinUSDT") or 0)

    async def _is_hedge(self) -> bool:
        if self._hedge is None:
            mode = self.cfg.position_mode
            self._hedge = (mode == "hedge") if mode in ("hedge", "oneway") else await self.bx.hedge_mode()
            log.info("Modo de posicion: %s", "HEDGE" if self._hedge else "ONE-WAY")
        return self._hedge

    async def _open_symbols(self) -> set[str]:
        if self.cfg.live:
            return {p["symbol"].replace("-", "") for p in await self.bx.positions()}
        return set(self.paper)

    async def _equity(self) -> float:
        if self.cfg.live:
            eq, _ = await self.bx.balance()
            return eq
        return self.paper_equity

    # ---------------- apertura ----------------
    async def open_trade(self, sym: str, side: str, snap: dict, bar_t: int, tf_ms: int, triggers: list[str]):
        cfg, long = self.cfg, side == "LONG"
        if not cfg.trading_enabled:
            return f"➡️ Señal <b>{side}</b> (TRADING_ENABLED=false: no se opera)"
        if self.paused:
            return f"⏸ Bot en pausa: señal {side} ignorada"
        day = bar_t // 86_400_000
        if day != self.day:
            self.day, self.day_trades = day, 0
        if self.day_trades >= cfg.max_daily_trades:
            return "⛔ Límite diario de operaciones alcanzado"
        if bar_t - self.last_trade.get(sym, -10**18) < cfg.cooldown_bars * tf_ms:
            return f"⏳ {side} ignorada: enfriamiento activo ({cfg.cooldown_bars} velas)"
        try:
            open_syms = await self._open_symbols()
            if sym in open_syms:
                return f"↔️ Señal {side} ignorada: ya hay posición abierta en {sym}"
            if len(open_syms) >= cfg.max_open_positions:
                return "⛔ Máximo de posiciones abiertas alcanzado"
            equity = await self._equity()
        except Exception as e:  # noqa: BLE001
            log.exception("consulta de cuenta")
            return f"⚠️ No pude consultar la cuenta de BingX: {e}"

        price, atr = snap["price"], snap["atr"]
        if not atr or atr <= 0:
            return None
        pp, qp, min_qty, min_usdt = self.info(sym)
        sl_dist = atr * cfg.sl_atr_mult
        sl = round(price - sl_dist if long else price + sl_dist, pp)
        tp = round(price + sl_dist * cfg.rr if long else price - sl_dist * cfg.rr, pp)
        risk = equity * cfg.risk_pct / 100
        qty = min(risk / sl_dist, equity * cfg.max_margin_pct / 100 * cfg.leverage / price)
        step = 10 ** -qp
        qty = round(math.floor(qty / step + 1e-9) * step, qp)
        if qty <= 0 or qty < min_qty or qty * price < min_usdt:
            return f"⚠️ {side} omitida: tamaño {qty} por debajo del mínimo de BingX (equity {equity:,.2f})"

        entry = price
        try:
            if cfg.live:
                entry = await self._open_live(sym, long, qty, sl, tp, pp, price)
            else:
                self.paper[sym] = dict(side=side, entry=price, sl=sl, tp=tp, qty=qty, t=bar_t)
        except Exception as e:  # noqa: BLE001
            log.exception("apertura")
            return f"❌ Error abriendo {side} {sym}: {e}"

        self.last_trade[sym] = bar_t
        self.day_trades += 1
        self.live_pos[sym] = dict(side=side, entry=entry, sl=sl, tp=tp, qty=qty) if cfg.live else {}
        tag = "ORDEN REAL" if cfg.live else "PAPER"
        return (f"✅ <b>{tag}: {side} {sym}</b> x{qty}\n"
                f"Entrada ≈ {entry:,.{pp}f} | SL {sl:,.{pp}f} | TP {tp:,.{pp}f}\n"
                f"Riesgo {risk:,.2f} USDT ({cfg.risk_pct}%) | RR 1:{cfg.rr} | {cfg.leverage}x | Trigger: {', '.join(triggers)}")

    async def _open_live(self, sym, long, qty, sl, tp, pp, ref_price) -> float:
        bx, cfg, bsym = self.bx, self.cfg, to_bingx(sym)
        hedge = await self._is_hedge()
        if bsym not in self.prepared:
            for fn, args in ((bx.set_margin_type, (bsym, cfg.margin_mode)),
                             (bx.set_leverage, (bsym, "LONG", cfg.leverage)),
                             (bx.set_leverage, (bsym, "SHORT", cfg.leverage))):
                try:
                    await fn(*args)
                except Exception as e:  # noqa: BLE001
                    log.info("preparar %s (se ignora): %s", bsym, e)
            self.prepared.add(bsym)
        pos_side = ("LONG" if long else "SHORT") if hedge else "BOTH"
        entry_side, exit_side = ("BUY", "SELL") if long else ("SELL", "BUY")
        res = await bx.order(bsym, entry_side, pos_side, "MARKET", qty)
        fill = ref_price
        try:
            o = (res or {}).get("order", res) or {}
            fill = float(o.get("avgPrice") or 0) or ref_price
        except Exception:  # noqa: BLE001
            pass
        try:
            await bx.order(bsym, exit_side, pos_side, "STOP_MARKET", qty, stop_price=sl, reduce_only=not hedge)
            await bx.order(bsym, exit_side, pos_side, "TAKE_PROFIT_MARKET", qty, stop_price=tp, reduce_only=not hedge)
        except Exception as e:  # noqa: BLE001
            log.error("SL/TP fallo, cierro la posicion por seguridad: %s", e)
            try:
                await bx.order(bsym, exit_side, pos_side, "MARKET", qty, reduce_only=not hedge)
                await bx.cancel_all(bsym)
            except Exception as e2:  # noqa: BLE001
                raise RuntimeError(f"SL/TP falló ({e}) y el cierre de emergencia también ({e2}). REVISA BINGX YA.") from e2
            raise RuntimeError(f"SL/TP falló ({e}); posición cerrada por seguridad") from e
        return fill

    # ---------------- seguimiento ----------------
    async def on_bar_closed(self, sym: str, bar: dict):
        """Paper trading: comprueba SL/TP con el rango de la vela (si ambos, se asume SL primero)."""
        pos = self.paper.get(sym)
        if not pos or bar["t"] <= pos["t"]:
            return
        long = pos["side"] == "LONG"
        hit = None
        if long:
            hit = ("SL", pos["sl"]) if bar["l"] <= pos["sl"] else ("TP", pos["tp"]) if bar["h"] >= pos["tp"] else None
        else:
            hit = ("SL", pos["sl"]) if bar["h"] >= pos["sl"] else ("TP", pos["tp"]) if bar["l"] <= pos["tp"] else None
        if not hit:
            return
        why, ex = hit
        gross = (ex - pos["entry"]) * pos["qty"] * (1 if long else -1)
        fees = (pos["entry"] + ex) * pos["qty"] * self.cfg.fee_pct / 100
        net = gross - fees
        self.paper_equity += net
        del self.paper[sym]
        icon = "🎯" if why == "TP" else "🛑"
        await self.tg.send(f"{icon} <b>PAPER cerrada {why}: {pos['side']} {sym}</b>\n"
                           f"Entrada {pos['entry']:,.4f} → Salida {ex:,.4f}\n"
                           f"PnL neto {net:+,.2f} USDT | Equity paper {self.paper_equity:,.2f}")

    async def monitor(self):
        """Modo real: avisa cuando BingX cierra una posicion (SL/TP) y limpia ordenes pendientes."""
        while True:
            await asyncio.sleep(20)
            if not (self.cfg.live and self.live_pos):
                continue
            try:
                open_syms = await self._open_symbols()
                for sym in list(self.live_pos):
                    if sym in open_syms:
                        continue
                    pos = self.live_pos.pop(sym)
                    try:
                        await self.bx.cancel_all(to_bingx(sym))
                    except Exception as e:  # noqa: BLE001
                        log.info("cancel_all %s: %s", sym, e)
                    await self.tg.send(f"🏁 <b>Posición cerrada {pos['side']} {sym}</b> (SL/TP o manual)\n"
                                       f"Entrada {pos['entry']} | SL {pos['sl']} | TP {pos['tp']}")
            except Exception as e:  # noqa: BLE001
                log.warning("monitor: %s", e)

    async def positions_text(self) -> str:
        if self.cfg.live:
            try:
                ps = await self.bx.positions()
            except Exception as e:  # noqa: BLE001
                return f"No pude leer posiciones: {e}"
            if not ps:
                return "Sin posiciones abiertas en BingX."
            return "\n".join(f"{p['symbol']} {p.get('positionSide')} qty {p.get('positionAmt')} @ {p.get('avgPrice')} "
                             f"uPnL {p.get('unrealizedProfit', '?')}" for p in ps)
        if not self.paper:
            return f"Sin posiciones paper. Equity paper: {self.paper_equity:,.2f}"
        return "\n".join(f"{s} {p['side']} x{p['qty']} @ {p['entry']} SL {p['sl']} TP {p['tp']}" for s, p in self.paper.items())
