"""Live GOLDM ticks (Angel One SmartWebSocketV2, MCX = exchange type 5) -> 1-minute OHLC bars; REST LTP polling when the socket is quiet."""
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
_tok = {"token": None, "symbol": None}
_bars: dict[datetime, list] = {}          # minute start -> [o, h, l, c]
_last_tick = 0.0
_sws = None


def note(px: float, now: datetime | None = None):
    now = now or datetime.now()
    m = now.replace(second=0, microsecond=0)
    with _lock:
        b = _bars.get(m)
        if b is None: _bars[m] = [px, px, px, px]
        else: b[1] = max(b[1], px); b[2] = min(b[2], px); b[3] = px


def completed(after: datetime | None, now: datetime | None = None) -> list[tuple[datetime, float, float, float, float]]:
    """Bars whose minute has finished and that are later than `after`, oldest first."""
    cur = (now or datetime.now()).replace(second=0, microsecond=0)
    with _lock:
        ks = sorted(k for k in _bars if k < cur and (after is None or k > after))
        out = [(k, *_bars[k]) for k in ks]
        for k in [k for k in _bars if k < cur and (after is None or k <= after)]:
            del _bars[k]
    return out


def last_price():
    with _lock:
        if not _bars: return None
        return _bars[max(_bars)][3]


def _on_data(wsapp, message):
    global _last_tick
    try:
        if str(message.get("token")) == _tok["token"]:
            now = time.time()
            if _last_tick and now - _last_tick > 30:
                print(f"[WS] feed gap {now - _last_tick:.0f}s - ticks resumed (REST polled meanwhile)")
            note(message["last_traded_price"] / 100.0); _last_tick = now
    except Exception as e:
        print(f"[WS ERROR] on_data: {e}")


def _on_open(wsapp):
    print(f"[WS] socket open - subscribing {_tok['symbol']}")
    try:
        _sws.subscribe("gold", 1, [{"exchangeType": config.WS_EXCH_TYPE, "tokens": [_tok["token"]]}])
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
    """When no tick has arrived for 10 s, poll the REST LTP every 2 s into the same bars (daemon thread)."""
    while not config.kill_switch:
        if _tok["token"] and config.objconn is not None and time.time() - _last_tick > 10:
            try:
                _angel_wait("quote")
                note(float(config.objconn.ltpData(config.EXCH, _tok["symbol"], _tok["token"])["data"]["ltp"]))
            except Exception as e:
                print(f"[WS] REST LTP failed: {e}")
        time.sleep(2)


def start(symbol: str, token: str):
    _tok.update(symbol=symbol, token=str(token))
    threading.Thread(target=connect, daemon=True).start()
    threading.Thread(target=rest_poll, daemon=True).start()
