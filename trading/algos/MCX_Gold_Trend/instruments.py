"""GOLDM futures from Angel One's scrip master: pick the trading contract (nearest with > ROLL_DAYS to expiry)."""
from __future__ import annotations

from datetime import date, datetime

import config


def gold_futures() -> list[tuple[date, str, str]]:
    from trading.common.scrip_master import load_scrip_master
    out = []
    for r in load_scrip_master():
        if r.get("exch_seg") == config.EXCH and r.get("name") == config.SYMBOL_NAME and r.get("instrumenttype") == "FUTCOM":
            try:
                out.append((datetime.strptime(r["expiry"], "%d%b%Y").date(), str(r["symbol"]), str(r["token"])))
            except (KeyError, ValueError):
                continue
    return sorted(out)


def pick(futs: list[tuple[date, str, str]], today: date | None = None):
    """(expiry, symbol, token) of the contract to trade today, or None."""
    today = today or date.today()
    for exp, sym, tok in futs:
        if (exp - today).days > config.ROLL_DAYS:
            return exp, sym, tok
    return None
