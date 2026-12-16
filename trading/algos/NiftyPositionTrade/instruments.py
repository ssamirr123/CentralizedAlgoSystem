"""NIFTY option contracts from Angel One's scrip master (expiries come from the exchange master, holiday-accurate)."""
from __future__ import annotations

from datetime import date, datetime

import config

_INDEX: dict[tuple[str, int, str], tuple[str, str]] = {}   # (expiry_iso, strike, opt) -> (symbol, token)
EXPIRIES: list[date] = []


def load(rows=None) -> int:
    if rows is None:
        from trading.common.scrip_master import load_scrip_master
        rows = load_scrip_master()
    _INDEX.clear(); exps = set()
    for r in rows:
        if r.get("exch_seg") != config.OPT_EXCH or r.get("name") != config.INDEX_NAME or r.get("instrumenttype") != "OPTIDX":
            continue
        sym = str(r.get("symbol", "")); opt = sym[-2:]
        if opt not in ("CE", "PE"):
            continue
        try:
            exp = datetime.strptime(r["expiry"], "%d%b%Y").date()
            strike = int(round(float(r["strike"]) / 100))      # master stores strike x 100
        except (KeyError, ValueError):
            continue
        _INDEX[(exp.isoformat(), strike, opt)] = (sym, str(r["token"])); exps.add(exp)
    EXPIRIES[:] = sorted(exps)
    return len(_INDEX)


def lookup(expiry: str, strike: int, opt: str):
    """(symbol, token) or None."""
    return _INDEX.get((expiry, int(strike), opt))
