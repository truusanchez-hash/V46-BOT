"""Telegram: envio de señales y comandos (/status /positions /pause /resume)."""
from __future__ import annotations

import asyncio
import html
import logging
import math

import aiohttp

log = logging.getLogger("telegram")

BULL_KW = ("Bullish", "Support", "Above", "Oversold Recovery", "Downside Liquidity Sweep", "Strong Trend")
BEAR_KW = ("Bearish", "Resistance", "Below", "Overbought Weakening", "Upside Liquidity Sweep", "Breakdown")


def decimals(tick: float) -> int:
    return max(0, int(round(-math.log10(tick)))) if tick > 0 else 2


def px(v, dec: int) -> str:
    return "N/A" if v is None else f"{v:,.{dec}f}"


def sc(v, nd=1) -> str:
    return "N/A" if v is None else f"{v:.{nd}f}"


def event_icon(name: str) -> str:
    if any(k in name for k in BEAR_KW):
        return "🔴"
    if any(k in name for k in BULL_KW):
        return "🟢"
    return "⚪"


def signal_message(snap: dict, names: list[str], dec: int, trade_line: str | None = None) -> str:
    e = html.escape
    lines = [f"<b>V46 | {e(snap['symbol'])} | {e(snap['tf'])}</b>  <code>{px(snap['price'], dec)}</code>"]
    lines += [f"{event_icon(n)} {e(n)}" for n in names]
    lines.append("")
    lines.append(f"Confluence: <b>{e(snap['confluence_status'])} {sc(snap['confluence'])}</b> | Trend: {e(snap['trend_status'])} {sc(snap['trend'], 0)}")
    lines.append(f"MACD {e(snap['macd_status'])} | ADX {sc(snap['adx'])} ({e(snap['adx_status'])}) | DMI {e(snap['dmi_status'])}")
    lines.append(f"RSI {sc(snap['rsi'])} | Meter {sc(snap['meter'])} ({e(snap['meter_status'])}) | RelVol {sc(snap['rel_volume'], 2)}x")
    if snap["support"]:
        lines.append("Soporte: " + " · ".join(px(p, dec) for p, _, _ in snap["support"]))
    if snap["resistance"]:
        lines.append("Resistencia: " + " · ".join(px(p, dec) for p, _, _ in snap["resistance"]))
    if snap["liq_up"]:
        lines.append("Liquidez ↑ (est.): " + " · ".join(px(a, dec) if a == b else f"{px(a, dec)}–{px(b, dec)}" for a, b, _ in snap["liq_up"]))
    if snap["liq_down"]:
        lines.append("Liquidez ↓ (est.): " + " · ".join(px(a, dec) if a == b else f"{px(a, dec)}–{px(b, dec)}" for a, b, _ in snap["liq_down"]))
    lines.append(f"POC {px(snap['poc'], dec)} | VAH {px(snap['vah'], dec)} | VAL {px(snap['val'], dec)}")
    if trade_line:
        lines += ["", trade_line]
    return "\n".join(lines)


class Telegram:
    def __init__(self, session: aiohttp.ClientSession, token: str, chat_id: str):
        self.s, self.token, self.chat_id = session, token, chat_id

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    async def send(self, text: str, chat_id: str | None = None):
        cid = chat_id or self.chat_id
        if not (self.token and cid):
            log.info("[Telegram desactivado] %s", text.replace("\n", " | ")[:300])
            return
        for i in range(0, len(text), 3900):
            try:
                async with self.s.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage",
                    json={"chat_id": cid, "text": text[i:i + 3900], "parse_mode": "HTML", "disable_web_page_preview": True},
                ) as r:
                    if r.status != 200:
                        log.warning("Telegram HTTP %s: %s", r.status, (await r.text())[:200])
            except Exception as e:  # noqa: BLE001
                log.warning("Telegram fallo: %s", e)

    async def commands(self, handler):
        """Long-polling de comandos. Si TELEGRAM_CHAT_ID esta vacio, responde con el chat_id del remitente."""
        if not self.token:
            return
        offset = 0
        while True:
            try:
                async with self.s.get(
                    f"https://api.telegram.org/bot{self.token}/getUpdates",
                    params={"timeout": 25, "offset": offset, "allowed_updates": '["message"]'},
                    timeout=aiohttp.ClientTimeout(total=40),
                ) as r:
                    data = await r.json()
                for u in data.get("result", []):
                    offset = u["update_id"] + 1
                    msg = u.get("message") or {}
                    text, cid = (msg.get("text") or "").strip(), str(msg.get("chat", {}).get("id", ""))
                    if not text.startswith("/"):
                        continue
                    if not self.chat_id:
                        await self.send(f"Tu chat_id es <code>{cid}</code>. Ponlo en TELEGRAM_CHAT_ID y reinicia.", cid)
                        continue
                    if cid != self.chat_id:
                        continue
                    reply = await handler(text.split()[0].split("@")[0].lower())
                    if reply:
                        await self.send(reply, cid)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("getUpdates fallo: %s", e)
                await asyncio.sleep(5)
