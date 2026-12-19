"""Cliente minimo de BingX Perpetual Swap (USDT-M) v2: firma HMAC-SHA256 y ordenes."""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from urllib.parse import urlencode

import aiohttp

log = logging.getLogger("bingx")


class BingXError(Exception):
    pass


def num(x) -> str:
    s = f"{float(x):.12f}".rstrip("0").rstrip(".")
    return s or "0"


class BingX:
    def __init__(self, session: aiohttp.ClientSession, cfg):
        self.s, self.key, self.secret, self.base = session, cfg.bingx_key, cfg.bingx_secret, cfg.bingx_base

    def _sign(self, params: dict) -> str:
        params = dict(params)
        params["timestamp"] = int(time.time() * 1000)
        params.setdefault("recvWindow", 5000)
        qs = "&".join(f"{k}={params[k]}" for k in sorted(params))
        sig = hmac.new(self.secret.encode(), qs.encode(), hashlib.sha256).hexdigest()
        return f"{qs}&signature={sig}"

    async def _req(self, method: str, path: str, params: dict | None = None, signed: bool = True):
        params = {k: v for k, v in (params or {}).items() if v is not None}
        if signed:
            if not (self.key and self.secret):
                raise BingXError("Faltan BINGX_API_KEY / BINGX_API_SECRET")
            qs, headers = self._sign(params), {"X-BX-APIKEY": self.key}
        else:
            qs, headers = urlencode(params), {}
        url = f"{self.base}{path}" + (f"?{qs}" if qs else "")
        async with self.s.request(method, url, headers=headers) as r:
            data = await r.json(content_type=None)
        if isinstance(data, dict) and data.get("code") not in (0, None):
            raise BingXError(f"{path}: code={data.get('code')} msg={data.get('msg')}")
        return data.get("data") if isinstance(data, dict) else data

    # ---------------- publico ----------------
    async def contracts(self) -> dict:
        data = await self._req("GET", "/openApi/swap/v2/quote/contracts", signed=False)
        return {c["symbol"]: c for c in data or []}

    # ---------------- cuenta ----------------
    async def balance(self) -> tuple[float, float]:
        data = await self._req("GET", "/openApi/swap/v2/user/balance")
        b = data.get("balance") if isinstance(data, dict) else data
        if isinstance(b, list):
            b = b[0]
        equity = float(b.get("equity") or b.get("balance") or 0)
        avail = float(b.get("availableMargin") or 0)
        return equity, avail

    async def positions(self, symbol: str | None = None) -> list[dict]:
        data = await self._req("GET", "/openApi/swap/v2/user/positions", {"symbol": symbol})
        return [p for p in (data or []) if abs(float(p.get("positionAmt") or 0)) > 0]

    async def hedge_mode(self) -> bool:
        data = await self._req("GET", "/openApi/swap/v1/positionSide/dual")
        v = data.get("dualSidePosition") if isinstance(data, dict) else data
        return str(v).lower() == "true"

    async def set_margin_type(self, symbol: str, margin_type: str):
        return await self._req("POST", "/openApi/swap/v2/trade/marginType", {"symbol": symbol, "marginType": margin_type})

    async def set_leverage(self, symbol: str, side: str, leverage: int):
        return await self._req("POST", "/openApi/swap/v2/trade/leverage", {"symbol": symbol, "side": side, "leverage": leverage})

    # ---------------- ordenes ----------------
    async def order(self, symbol: str, side: str, position_side: str, otype: str, quantity: float,
                    stop_price: float | None = None, reduce_only: bool = False):
        params = {
            "symbol": symbol, "side": side, "positionSide": position_side, "type": otype,
            "quantity": num(quantity),
            "stopPrice": num(stop_price) if stop_price is not None else None,
            "workingType": "MARK_PRICE" if stop_price is not None else None,
            "reduceOnly": "true" if reduce_only else None,
        }
        return await self._req("POST", "/openApi/swap/v2/trade/order", params)

    async def cancel_all(self, symbol: str):
        return await self._req("DELETE", "/openApi/swap/v2/trade/allOpenOrders", {"symbol": symbol})
