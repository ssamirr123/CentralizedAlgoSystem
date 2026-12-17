"""
Live LTP feed (Angel One SmartWebSocketV2), adapted from DoubleStraddelAlgo.

- Keeps a set of subscribed tokens and re-subscribes ALL of them after every
  reconnect (each reconnect builds a fresh socket with an empty subscription list).
- get_ltp() falls back to REST; snapshot() batches REST quotes 50 at a time.
- Stale guard (Dec 2026): Angel's socket drops several times a day. If no tick has arrived for
  WS_STALE_SEC, cached prices are frozen, so get_ltp()/snapshot() fetch fresh REST quotes instead
  (stops keep working during an outage); a gap longer than WS_GAP_LOG_SEC is logged on recovery.
"""
from __future__ import annotations

import threading
import time

import config

try:
    from trading.common.angel_rate_limit import wait as _angel_wait
except Exception:            # pacing is best effort
    def _angel_wait(kind):
        return 0.0

_subs: dict[str, int] = {}        # token -> exchangeType (1 = NSE cash/index, 2 = NFO, 3 = BSE cash/index, 4 = BFO)


def _ws_types():
    """(index, option) WebSocket exchange types. NIFTY: (1, 2). SensexEdgePortfolio sets (3, 4) in its config."""
    return getattr(config, "INDEX_WS_TYPE", 1), getattr(config, "OPT_WS_TYPE", 2)
_lock = threading.Lock()
_last_tick = 0.0
WS_STALE_SEC = 5.0          # older than this (no tick at all) -> treat cached LTPs as stale, use REST
WS_GAP_LOG_SEC = 5.0        # log feed gaps longer than this (market hours only)


def _stale_after() -> float:
    return float(getattr(config, "WS_STALE_SEC", WS_STALE_SEC))


def feed_stale() -> bool:
    """True when the socket has gone quiet (no tick for WS_STALE_SEC) - cached prices may be frozen."""
    return feed_age() > _stale_after()


def _in_market(now=None) -> bool:
    from datetime import datetime
    n = now or datetime.now(); m = n.hour * 60 + n.minute
    return 9 * 60 + 15 <= m <= 15 * 60 + 30

# ---- "is the market actually trading today?" (calendar-independent holiday guard)
# On an exchange holiday the index price never changes. Orders sent anyway are
# queued by Angel One as AMOs and execute at the next open - so nothing may be
# sent until the NIFTY index has changed price a few times today.
MIN_INDEX_CHANGES = 3
_idx = {"day": None, "last": None, "changes": 0, "rest": [], "live": False}


def _idx_today():
    from datetime import date
    d = date.today().isoformat()
    if _idx["day"] != d:
        _idx.update(day=d, last=None, changes=0, rest=[], live=False)


def _note_index_price(px: float):
    _idx_today()
    if _idx["last"] is not None and px != _idx["last"]:
        _idx["changes"] += 1
    _idx["last"] = px


def market_live() -> bool:
    """True once today's NIFTY index price has really moved (websocket ticks, or two
    different REST quotes taken a minute apart if the websocket is down)."""
    _idx_today()
    if _idx["live"]:
        return True
    if _idx["changes"] >= MIN_INDEX_CHANGES:
        _idx["live"] = True
        return True
    if config.objconn is not None:
        try:
            _angel_wait("quote")
            v = float(config.objconn.ltpData(config.INDEX_EXCH, "", config.INDEX_TOKEN)["data"]["ltp"])
            _idx["rest"].append(v)
            if len(set(_idx["rest"])) >= 2:
                _idx["live"] = True
        except Exception as e:
            print(f"[WS] REST index quote failed: {e}")
    return _idx["live"]


# ---- 1-min NIFTY bars built from WebSocket ticks (no API calls; getCandleData only backfills gaps) ----
_bars = {"day": None, "m": {}, "partial": set(), "last_ts": None}
_fut = {"token": None, "bars": {"day": None, "m": {}, "partial": set(), "last_ts": None}}   # NIFTY near-month future


def _note_bar(store: dict, px: float, now=None):
    """Add one tick to a tick-built 1-min bar store (index or future)."""
    from datetime import datetime
    now = now or datetime.now()
    m = now.hour * 60 + now.minute - 555
    if not 0 <= m <= 374:
        return
    d = now.date()
    if store["day"] != d:
        store.update(day=d, m={}, partial=set(), last_ts=None)
    last = store["last_ts"]
    if last is None or (now - last).total_seconds() > 60:
        store["partial"].add(m)          # first tick after a start / outage: this minute may be incomplete
    store["last_ts"] = now
    b = store["m"].get(m)
    if b is None:
        store["m"][m] = [px, px, px, px]
    else:
        if px > b[1]:
            b[1] = px
        if px < b[2]:
            b[2] = px
        b[3] = px


def _note_index_bar(px: float, now=None):
    _note_bar(_bars, px, now)


def _store_bars(store: dict, day=None):
    from datetime import date
    if store["day"] != (day or date.today()):
        return {}, set()
    return {k: tuple(v) for k, v in list(store["m"].items())}, set(store["partial"])


def index_bars(day=None):
    """{minute: (o, h, l, c)} of tick-built bars for today, and the set of minutes that may be incomplete."""
    return _store_bars(_bars, day)


def set_future(token: str):
    """Track the NIFTY near-month future: subscribe it (NFO) and build its 1-min bars from ticks.
    A new token (monthly roll) starts a fresh bar store."""
    token = str(token)
    if _fut["token"] != token:
        _fut["token"] = token
        _fut["bars"] = {"day": None, "m": {}, "partial": set(), "last_ts": None}
    subscribe([token], exchange_type=2)


def future_token():
    return _fut["token"]


def future_bars(day=None):
    """Same as index_bars() for the tracked NIFTY future."""
    return _store_bars(_fut["bars"], day)


def _on_data(wsapp, message):
    global _last_tick
    try:
        tok = str(message["token"])
        px = message["last_traded_price"] / 100.0
        config.ltp[tok] = px
        now = time.time()
        if _last_tick and now - _last_tick > float(getattr(config, "WS_GAP_LOG_SEC", WS_GAP_LOG_SEC)) and _in_market():
            print(f"[WS] feed gap {now - _last_tick:.0f}s - ticks resumed (prices were fetched by REST meanwhile)")
        _last_tick = now
        if tok == config.INDEX_TOKEN:
            _note_index_price(px)
            _note_index_bar(px)
        elif tok == _fut["token"]:
            _note_bar(_fut["bars"], px)
    except Exception as e:
        print(f"[WS ERROR] on_data: {e}")


def _on_open(wsapp):
    print("[WS] socket open - resubscribing", len(_subs) + 1, "tokens")
    _send_subscribe({config.INDEX_TOKEN: _ws_types()[0], **_subs})


def _send_subscribe(tokmap: dict[str, int]):
    if config.sws is None or not tokmap:
        return
    groups = {}
    for t, ex in tokmap.items():
        groups.setdefault(ex, []).append(str(t))
    try:
        config.sws.subscribe("nep", 1, [{"exchangeType": ex, "tokens": toks} for ex, toks in groups.items()])
    except Exception as e:
        print(f"[WS] subscribe failed: {e}")


def connect():
    """Reconnect forever (run on a daemon thread)."""
    from SmartApi.smartWebSocketV2 import SmartWebSocketV2
    while not config.kill_switch:
        try:
            config.sws = SmartWebSocketV2(config.token, config.apikey, config.clientid, config.objconn.getfeedToken())
            config.sws.on_open = _on_open
            config.sws.on_data = _on_data
            config.sws.on_error = lambda w, e: print(f"[WS ERROR] {e}")
            config.sws.on_close = lambda w: print("[WS] closed - will reconnect")
            config.sws.connect()
        except Exception as e:
            print(f"[WS] connection error: {e}")
        time.sleep(5)


def subscribe(tokens, exchange_type: int | None = None):
    if exchange_type is None:
        exchange_type = _ws_types()[1]
    new = {}
    with _lock:
        for t in tokens:
            t = str(t)
            if t not in _subs:
                _subs[t] = exchange_type
                new[t] = exchange_type
    if new:
        _send_subscribe(new)


def feed_age() -> float:
    return time.time() - _last_tick if _last_tick else 1e9


def get_ltp(token, exchange=None, fallback_rest=True):
    """Websocket price; REST when the token has no cached price or the feed has gone quiet (stale guard).
    If REST fails too, the last cached price is returned (better than nothing for a stop check)."""
    t = str(token)
    cached = config.ltp.get(t)
    if cached is not None and not feed_stale():
        return cached
    if fallback_rest and config.objconn is not None:
        try:
            _angel_wait("quote")
            v = float(config.objconn.ltpData(exchange or config.OPT_EXCH, "", t)["data"]["ltp"])
            if cached is not None:
                config.ltp[t] = v          # refresh the cache so the next caller sees the REST price
            return v
        except Exception as e:
            print(f"[WS] REST LTP failed for {t}: {e}")
    return cached


def snapshot(tokens) -> dict[str, float]:
    """LTP for every token: websocket cache first, then batched REST quotes."""
    out, missing = {}, []
    stale = feed_stale()
    for t in tokens:
        t = str(t)
        v = config.ltp.get(t)
        if v is not None:
            out[t] = v                     # kept as a fallback if the REST refresh below fails
        if v is None or stale:
            missing.append(t)
    for i in range(0, len(missing), 50):
        chunk = missing[i:i + 50]
        try:
            _angel_wait("quote")
            r = config.objconn.getMarketData("LTP", {config.OPT_EXCH: chunk})
            for q in (r or {}).get("data", {}).get("fetched", []) or []:
                out[str(q["symbolToken"])] = float(q["ltp"])
                if stale:
                    config.ltp[str(q["symbolToken"])] = float(q["ltp"])
        except Exception as e:
            print(f"[WS] REST batch quote failed: {e}")
        time.sleep(0.35)
    return out
