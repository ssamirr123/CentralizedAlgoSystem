"""Live GOLDM / SILVERM ticks (Angel One SmartWebSocketV2, MCX = exchange type 5) -> 1-minute OHLC bars; REST LTP polling when the socket is quiet."""
from __future__ import annotations

import threading
import time
from datetime import datetime

import config

try:
    from trading.common.angel_rate_limit import wait as _angel_wait
except Exception:            # pacing is best effort
    def _angel_wait(kind):
        return 0.0

_lock = threading.Lock()
_tok = {"token": None, "symbol": None}    # first instrument (the default for note/completed/last_price)
_syms: dict[str, str] = {}                # token -> trading symbol, every subscribed instrument
_all_bars: dict[str, dict] = {}           # token -> {minute start -> [o, h, l, c]}
_bars: dict[datetime, list] = {}          # the first instrument's bars (same object as _all_bars[first token])
_tick_at: dict[str, float] = {}           # token -> time of its last tick
_last_tick = 0.0                          # any instrument (socket-level watchdog)
_sws = None


def _book(token):
    if token is None or str(token) == _tok["token"]:
        return _bars
    return _all_bars.setdefault(str(token), {})


def note(px: float, now: datetime | None = None, token: str | None = None):
    now = now or datetime.now()
    m = now.replace(second=0, microsecond=0)
    with _lock:
        bars = _book(token)
        b = bars.get(m)
        if b is None: bars[m] = [px, px, px, px]
        else: b[1] = max(b[1], px); b[2] = min(b[2], px); b[3] = px


def completed(after: datetime | None, now: datetime | None = None, token: str | None = None) -> list[tuple[datetime, float, float, float, float]]:
    """Bars whose minute has finished and that are later than `after`, oldest first (one instrument: `token`, default the first)."""
    cur = (now or datetime.now()).replace(second=0, microsecond=0)
    with _lock:
        bars = _book(token)
        ks = sorted(k for k in bars if k < cur and (after is None or k > after))
        out = [(k, *bars[k]) for k in ks]
        for k in [k for k in bars if k < cur and (after is None or k <= after)]:
            del bars[k]
    return out


def last_price(token: str | None = None):
    with _lock:
        bars = _book(token)
        if not bars: return None
        return bars[max(bars)][3]


def _on_data(wsapp, message):
    global _last_tick
    try:
        tok = str(message.get("token"))
        if tok in _syms:
            now = time.time(); prev = _tick_at.get(tok, 0.0)
            if prev and now - prev > 30:
                print(f"[WS] feed gap {now - prev:.0f}s on {_syms[tok]} - ticks resumed (REST polled meanwhile)")
            note(message["last_traded_price"] / 100.0, token=tok); _tick_at[tok] = now; _last_tick = now
    except Exception as e:
        print(f"[WS ERROR] on_data: {e}")


def _on_open(wsapp):
    print(f"[WS] socket open - subscribing {', '.join(_syms.values())}")
    try:
        _sws.subscribe("mcx_trend", 1, [{"exchangeType": config.WS_EXCH_TYPE, "tokens": list(_syms)}])
    except Exception as e:
        print(f"[WS] subscribe failed: {e}")


# Reconnect handling as NEP's feed (Dec 2026): smartapi's own retry is switched off (it never resets its
# counter and reconnects by nesting); this loop reconnects with a fresh socket, 2 s -> 30 s back-off, and a
# watchdog forces a reconnect if the socket is open but silent for WS_STALL_SEC during the MCX window.
WS_STALL_SEC = 60.0
_ws = {"day": None, "reconnects": 0, "up_since": 0.0, "forced_at": 0.0}


def next_delay(prev: float, uptime: float) -> float:
    return 2.0 if uptime > 120 else min(30.0, max(2.0, prev * 2))


def _in_window() -> bool:
    n = datetime.now(); m = n.hour * 60 + n.minute
    return config.WINDOW_START <= m < config.WINDOW_END


def _watchdog():
    while not config.kill_switch:
        time.sleep(5)
        now = time.time(); up = _ws["up_since"]
        if up and _in_window() and now - max(_last_tick, up) > WS_STALL_SEC and now - _ws["forced_at"] > 60:
            print(f"[WS] no ticks for {now - max(_last_tick, up):.0f}s with the socket open - forcing a reconnect")
            _ws["forced_at"] = now
            try:
                _sws.close_connection()
            except Exception as e:
                print(f"[WS] force close failed: {e}")


def connect():
    """Reconnect forever (daemon thread)."""
    global _sws
    from datetime import date
    from SmartApi.smartWebSocketV2 import SmartWebSocketV2
    threading.Thread(target=_watchdog, daemon=True).start()
    delay = 2.0
    while not config.kill_switch:
        t0 = time.time(); _ws["up_since"] = t0
        try:
            _sws = SmartWebSocketV2(config.token, config.apikey, config.clientid, config.objconn.getfeedToken(),
                                    max_retry_attempt=0)
            _sws.on_open = _on_open; _sws.on_data = _on_data
            _sws.on_error = lambda *a: None; _sws.on_close = lambda *a: None
            _sws.connect()
        except Exception as e:
            print(f"[WS] connection error: {e}")
        _ws["up_since"] = 0.0
        if config.kill_switch:
            break
        up = time.time() - t0; delay = next_delay(delay, up)
        d = date.today().isoformat()
        if _ws["day"] != d: _ws.update(day=d, reconnects=0)
        _ws["reconnects"] += 1
        print(f"[WS] disconnected after {up:,.0f}s - reconnect #{_ws['reconnects']} today in {delay:.0f}s")
        time.sleep(delay)


def rest_poll():
    """For each instrument with no tick for 10 s, poll the REST LTP every 2 s into its bars (daemon thread)."""
    while not config.kill_switch:
        for tok, sym in list(_syms.items()):
            if config.objconn is not None and time.time() - _tick_at.get(tok, 0.0) > 10:
                try:
                    _angel_wait("quote")
                    note(float(config.objconn.ltpData(config.EXCH, sym, tok)["data"]["ltp"]), token=tok)
                except Exception as e:
                    print(f"[WS] REST LTP failed ({sym}): {e}")
        time.sleep(2)


def register(symbol: str, token: str):
    """Add an instrument to the feed (call before start())."""
    token = str(token)
    with _lock:
        if _tok["token"] is None:
            _tok.update(symbol=symbol, token=token); _all_bars[token] = _bars
        _all_bars.setdefault(token, {}); _syms[token] = symbol


def start(symbol: str | None = None, token: str | None = None):
    """Start the socket + REST poller for every registered instrument (or just symbol/token, as before)."""
    if symbol is not None and token is not None:
        register(symbol, token)
    threading.Thread(target=connect, daemon=True).start()
    threading.Thread(target=rest_poll, daemon=True).start()
