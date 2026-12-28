"""GOLDM options and futures from Angel One's scrip master."""
from __future__ import annotations

from datetime import date, datetime

import config


def _exp(r):
    return datetime.strptime(r["expiry"], "%d%b%Y").date()


def options(rows, name: str | None = None) -> list[dict]:
    """[{expiry, strike, opt, symbol, token}] for every MCX option of `name` (default GOLDM)."""
    name = name or config.NAME
    out = []
    for r in rows:
        if r.get("exch_seg") != config.EXCH or r.get("name") != name or r.get("instrumenttype") != "OPTFUT":
            continue
        sym = str(r.get("symbol", ""))
        opt = sym[-2:]
        if opt not in ("CE", "PE"):
            continue
        try:
            strike = float(r["strike"]) / 100.0          # Angel stores strike x 100
            out.append(dict(expiry=_exp(r), strike=int(round(strike)), opt=opt, symbol=sym, token=str(r["token"])))
        except (KeyError, ValueError):
            continue
    return out


def futures(rows, name: str | None = None) -> list[tuple[date, str, str]]:
    name = name or config.NAME
    out = []
    for r in rows:
        if r.get("exch_seg") == config.EXCH and r.get("name") == name and r.get("instrumenttype") == "FUTCOM":
            try:
                out.append((_exp(r), str(r["symbol"]), str(r["token"])))
            except (KeyError, ValueError):
                continue
    return sorted(out)


def nearest_expiry(opts: list[dict], today: date | None = None):
    """Nearest option expiry on or after today (backtest rule; the expiry day itself trades the expiring contract)."""
    today = today or date.today()
    exps = sorted({o["expiry"] for o in opts if o["expiry"] >= today})
    return exps[0] if exps else None


def chain(opts: list[dict], expiry) -> dict:
    """{(strike, opt): option row} for one expiry."""
    return {(o["strike"], o["opt"]): o for o in opts if o["expiry"] == expiry}


def underlying_future(futs, expiry):
    """The GOLDM future the options settle into: the first future expiring on or after the option expiry."""
    for exp, sym, tok in futs:
        if exp >= expiry:
            return exp, sym, tok
    return futs[-1] if futs else None
