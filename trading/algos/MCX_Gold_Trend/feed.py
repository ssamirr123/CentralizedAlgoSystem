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


def connect():
    """Reconnect forever (daemon thread)."""
    global _sws
    from SmartApi.smartWebSocketV2 import SmartWebSocketV2
    while not config.kill_switch:
        try:
            _sws = SmartWebSocketV2(config.token, config.apikey, config.clientid, config.objconn.getfeedToken())
            _sws.on_open = _on_open; _sws.on_data = _on_data
            _sws.on_error = lambda w, e: print(f"[WS ERROR] {e}")
            _sws.on_close = lambda w: print("[WS] closed - will reconnect")
            _sws.connect()
        except Exception as e:
            print(f"[WS] connection error: {e}")
        time.sleep(5)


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
