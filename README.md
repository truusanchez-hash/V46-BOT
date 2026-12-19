# V46 Bot — Advanced Market Intelligence → Telegram + BingX

Port a Python del indicador **V46 Advanced Market Intelligence Pro** (Pine Script v6).
Lee velas de **Binance** (WebSocket, latencia de milisegundos), ejecuta toda la lógica del indicador
al cierre de cada vela, envía las señales por **Telegram** y puede operar en **BingX** (perpetuos USDT-M).

> ⚠️ **Riesgo.** Esto es software, no asesoramiento financiero. La estrategia por defecto es un punto de partida
> **sin backtest**. Empieza siempre en `DRY_RUN=true` (paper), luego en la cuenta demo de BingX y solo después con dinero real y poco capital.

## Qué hace

| Pieza | Descripción |
|---|---|
| Datos | Binance Futures/Spot por WebSocket (`kline_<tf>`). Si falla o Binance bloquea la región, recupera la vela por REST ~3 s tras el cierre y cae automáticamente a BingX |
| Indicador | Medias 200D/50D/20W/50W/200W/21W · S/R con rupturas, retests, falsas rupturas y reacciones · liquidez estimada (toques, barridos, gaps) · divergencia RSI · Price Meter · MACD · ADX/DMI · VWAP · POC/VAH/VAL · confluencia y tendencia |
| Alertas | Los **35 eventos** del router de alertas del Pine, con el mismo selector (`ALERT_SELECTION`) |
| Telegram | Mensaje por señal con contexto (confluencia, soportes/resistencias, liquidez, POC) + comandos `/status /positions /pause /resume` |
| Trading | Señal → filtro de confluencia → tamaño por riesgo → orden de mercado + SL + TP en BingX. Paper trading integrado |

## Estrategia de trading incluida (configurable)

El Pine es un indicador y no define entradas, así que el bot añade esta regla simple:

- **LONG** si ocurre alguno de: `Confirmed Bullish Breakout`, `Confirmed Bullish Retest`, `Confirmed Support Reaction`, `Confirmed Downside Liquidity Sweep`, `Confirmed Bullish RSI Divergence` **y** confluencia ≥ `MIN_CONFLUENCE_LONG` (60).
- **SHORT** con los eventos espejo y confluencia ≤ `MIN_CONFLUENCE_SHORT` (40).
- Si en la misma vela hay señales long y short a la vez, no opera.
- **Stop** = ATR × `SL_ATR_MULT` (1.5) · **Take profit** = riesgo × `RR` (2.0).
- **Tamaño** = `RISK_PCT`% del equity / distancia al stop, limitado por `MAX_MARGIN_PCT` × `LEVERAGE`.
- Límites: `MAX_OPEN_POSITIONS`, `MAX_DAILY_TRADES`, `COOLDOWN_BARS`, y `/pause` desde Telegram.
- Si el SL/TP no se puede colocar tras abrir, **cierra la posición al instante** y te avisa.

Cambia los eventos con `LONG_TRIGGERS` / `SHORT_TRIGGERS` (nombres exactos del Pine).

## Puesta en marcha

### 1. Telegram
1. En Telegram habla con **@BotFather** → `/newbot` → copia el token (`TELEGRAM_BOT_TOKEN`).
2. Despliega el bot (paso 4) y escríbele `/start`: si `TELEGRAM_CHAT_ID` está vacío te responde con tu chat_id. Ponlo en la variable y reinicia.

### 2. BingX (solo si vas a operar)
1. BingX → *API Management* → crea una clave con permisos **Lectura + Trading**. **Nunca** actives retiros.
2. Recomendado: usa una **subcuenta** con poco saldo. Para pruebas usa la demo VST con `BINGX_BASE_URL=https://open-api-vst.bingx.com`.

### 3. Subir a GitHub
```bash
git init && git add . && git commit -m "V46 bot"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/v46-bot.git
git push -u origin main
```
El `.env` está en `.gitignore`: **nunca subas tus claves**.

### 4. Desplegar en Railway
1. Railway → **New Project → Deploy from GitHub repo** → elige el repo (usa el `Dockerfile` y `railway.json`).
2. Pestaña **Variables** → pega el contenido de `.env.example` (Raw Editor) y rellena al menos `TELEGRAM_BOT_TOKEN`.
3. **Settings → Deploy → Region: Europe West (Amsterdam) o Asia Southeast (Singapore).**
   ⚠️ Binance Futures devuelve HTTP 451 a IPs de EE. UU.; si Railway te asigna una región de EE. UU. el bot usará el respaldo de BingX (funciona, pero sin WebSocket).
4. Mira **Deployments → Logs**: verás `WebSocket Binance conectado` y el mensaje de inicio llegará a Telegram.

### 5. Orden recomendado
1. `TRADING_ENABLED=false` → solo señales, unos días.
2. `TRADING_ENABLED=true`, `DRY_RUN=true` → paper trading con seguimiento de SL/TP.
3. `DRY_RUN=false` + demo VST de BingX → comprueba que entradas, SL y TP aparecen bien en la app.
4. Dinero real con `RISK_PCT` bajo (0.25–0.5 %).

## Variables principales
Todas están documentadas en `.env.example`. Los parámetros del indicador (pivotes, ATR, umbrales…) tienen los
mismos valores por defecto que el Pine y se pueden cambiar con `V46_PARAMS` (JSON, nombres en `v46bot/params.py`).

## Ejecutar en local
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # edita tus valores
python -m v46bot
python -m tests.smoke_test && python -m tests.app_test   # pruebas offline
```

## Fidelidad respecto al Pine y límites conocidos

- Todo el cálculo se hace **sobre velas cerradas**, igual que las alertas `Confirmed…`. Los eventos "Reached" de liquidez también se avisan intrabarra (una vez por lado y vela).
- Las medias usan el modo **Confirmed** (valor de la vela D/W anterior) para tendencia y cruces.
- Los datos de Binance **no son idénticos** a los del gráfico de TradingView (otro exchange, perpetuo vs spot): niveles y medias pueden diferir ligeramente. `BINANCE_MARKET=spot` da más historial para la 200W.
- ATR, RSI y DMI usan RMA con semilla SMA como Pine; tras el precalentamiento coinciden con TradingView a varios decimales.
- **No portado** (es solo visual o necesita feeds propios): cajas/líneas/tablas del gráfico, Bollinger, VWAP anclado y feeds externos de OI/funding/liquidaciones. El dashboard se sustituye por el mensaje de Telegram y `/status`.
- Las posiciones **paper** viven en memoria: se pierden si Railway reinicia. En modo real el estado está en BingX (el bot consulta posiciones antes de abrir).
- Código de BingX escrito según su API v2 pública; si tu cuenta tiene una configuración distinta (modo de posición, símbolo con otro nombre) revisa los logs.

## Estructura
```
v46bot/
  main.py        orquestador (WS, watchdog, comandos)
  engine.py      motor por símbolo, eventos, confluencia
  structure.py   S/R: rupturas, retests, reacciones
  liquidity.py   liquidez estimada y barridos
  divergence.py  divergencia RSI
  indicators.py  ta.* de Pine (RMA, ATR, RSI, DMI, MFI, VWAP, perfil)
  feeds.py       Binance REST/WS + respaldo BingX + velas D/W/M
  trader.py      riesgo, órdenes, paper trading
  bingx.py       cliente firmado de BingX
  notify.py      Telegram
tests/           pruebas offline con datos sintéticos
```
