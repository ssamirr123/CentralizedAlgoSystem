"""Send the daily per-strategy P&L to a Google Sheet ("Daily PnL" tab) through an Apps Script web app.

One row per day: Date | Total | one column per strategy ("NEP st10", "SEP btst150", "GOLD silver_trend" ...) plus
"ETF momentum (MTM)" / "STK momentum (MTM)" (day mark-to-market of the portfolio algos, only when marked that day).
The Apps Script (see README "Google Sheet") overwrites the row when the same date is sent again, so the
15:40 run (NEP/SEP) and the 23:40 run (+ MCX) both write the same row.

Configuration (trading/.env only, never in code or git):
  GSHEET_WEBHOOK_URL   the web app URL ending in /exec
  GSHEET_TOKEN         the password stored as TOKEN in the script's Script Properties
Not configured -> skipped quietly. Errors never stop the daily report and never print the URL or token.
"""
from __future__ import annotations

from trading.weekly_check.check import SHORT, _env


def payload(res: dict) -> dict:
    """res = daily.report(...)[1] -> {date, total, values{label: net today}} (no token)."""
    values = {}
    for key, s in (res.get("sleeves") or {}).items():
        algo, strat = key.split("/", 1)
        values[f"{SHORT.get(algo, algo)} {strat}"] = round(float(s.get("today") or 0), 2)
    total = float(res.get("total_today") or 0)
    from trading.weekly_check.daily import PORTFOLIOS
    for algo, v in (res.get("portfolios") or {}).items():           # ETF / stock momentum: day mark-to-market
        values[f"{PORTFOLIOS.get(algo, algo)} (MTM)"] = round(float(v.get("today") or 0), 2)
        total += float(v.get("today") or 0)
    return {"date": res["day"], "total": round(total, 2), "values": values}


def push(res: dict, url: str | None = None, token: str | None = None, post=None) -> bool:
    url = url if url is not None else _env("GSHEET_WEBHOOK_URL")
    token = token if token is not None else _env("GSHEET_TOKEN")
    if not (url and token):
        print("[GSHEET] not configured (GSHEET_WEBHOOK_URL / GSHEET_TOKEN in trading/.env) - skipped")
        return False
    body = dict(payload(res), token=token)
    if post is None:
        import requests
        post = requests.post
    try:
        r = post(url, json=body, timeout=30, allow_redirects=True)   # Apps Script answers via a 302 -> GET
        j = r.json()
    except Exception as e:
        print(f"[GSHEET] failed: {type(e).__name__}")
        return False
    if not j.get("ok"):
        print(f"[GSHEET] failed: {j.get('error', 'unknown')}")
        return False
    print(f"[GSHEET] {'updated' if j.get('updated') else 'added'} {body['date']} (row {j.get('row')}, {len(body['values'])} strategies)")
    return True
