#!/usr/bin/env python3
"""Daily Telegram summary for NEP, SEP, MCX_Gold_Trend, NiftyPositionTrade and MCX_Gold_Straddle (files only, no broker login).

  python3 -m trading.weekly_check.daily                 today
  python3 -m trading.weekly_check.daily --day 2026-12-18 --send

Cron on the algo server (IST): 15:40 Mon-Fri (NEP/SEP done at 15:31) and 23:40 Mon-Fri (Gold flat at 23:30).
Sends to TELEGRAM_DAILY_BOT_TOKEN / TELEGRAM_DAILY_CHAT_ID if set, else TELEGRAM_REPORT_*, else TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID.
Saved to trading/data/daily_report/<day>.md. With --send (or --sheet) also writes one row per day to the
Google Sheet if GSHEET_WEBHOOK_URL / GSHEET_TOKEN are in trading/.env (see gsheet.py).
"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from trading.weekly_check.check import (ALGOS, ALGOS_DIR, HEALTH, SHORT, SINGLE, TRADING, _env, _f, fills, health,
                                        journal, send_telegram, sleeves)

OUT_DIR = TRADING / "data" / "daily_report"


def open_legs(algos_dir: Path, algo: str) -> list[str]:
    """Open legs from runtime/state.json. NEP/SEP: "legs" is a list of leg dicts. MCX_Gold_Trend (Dec 2026):
    "legs" is {instrument: {contract, pos, pend, ...}} and an old file has a single top-level "pos"."""
    try:
        st = json.load(open(algos_dir / algo / "runtime" / "state.json"))
    except Exception:
        return []
    out = []
    books = st.get("books") if isinstance(st.get("books"), dict) else ({"gold": st["book"]} if isinstance(st.get("book"), dict) else None)
    if books is not None:                                       # MCX_Gold_Straddle: {"day", "books": {gold|crude: {"legs": [...]}}}
        for key, book in books.items():
            for g in (book or {}).get("legs") or []:
                if isinstance(g, dict) and g.get("open"):
                    strat = g.get("strategy") or ("gold_straddle" if key == "gold" else f"{key}_straddle")
                    out.append(f"{SHORT[algo]} {strat}: SELL {g.get('symbol', '')} x{g.get('qty', '')} @ {g.get('entry', '')} SL {g.get('sl', '')}")
        return out
    legs = st.get("legs") or []
    if isinstance(legs, dict):                                  # MCX: one entry per instrument
        items = list(legs.items())
    elif st.get("pos") and not legs:                            # MCX, older single-instrument file
        items = [("gold", st)]
    else:
        items = None
    if items is not None:
        for key, v in items:
            p = (v or {}).get("pos") if isinstance(v, dict) else None
            if isinstance(p, dict) and p:
                side = "BUY" if p.get("dir") == 1 else "SELL"
                out.append(f"{SHORT[algo]} {key}: {side} {v.get('contract', '')} @ {p.get('entry', '')} stop {p.get('stop', '')}")
        return out
    for g in legs:
        if isinstance(g, dict) and g.get("status") == "OPEN":
            out.append(f"{SHORT[algo]} {g.get('strategy', '')}: {g.get('side', 'SELL')} {g.get('symbol', '')} x{g.get('qty', '')} @ {g.get('entry_price', '')}")
    return out


def report(day: date, algos_dir: Path = ALGOS_DIR) -> tuple[str, dict]:
    d = day.isoformat()
    wk = (day - timedelta(days=day.weekday())).isoformat()
    live = sleeves(algos_dir)
    jr = {a: journal(algos_dir, a) for a in ALGOS}
    L = [f"DAILY REPORT  {d} ({day:%a})", "", f"   {'sleeve':<28}{'lots':>4}{'legs':>5}{'today':>9}{'week':>9}"]
    tot_d = tot_w = legs = 0
    res = {"day": d, "sleeves": {}}
    for key, lots in live.items():
        algo, strat = key.split("/")
        rows = [r for r in jr[algo] if r.get("strategy") == strat]
        td = [r for r in rows if str(r.get("exit_dt", ""))[:10] == d]
        nd = sum(_f(r.get("net_rs")) for r in td)
        nw = sum(_f(r.get("net_rs")) for r in rows if wk <= str(r.get("exit_dt", ""))[:10] <= d)
        tot_d += nd; tot_w += nw; legs += len(td)
        res["sleeves"][key] = {"legs": len(td), "today": round(nd, 2), "week": round(nw, 2)}
        if td or nw:
            L.append(f"   {SHORT[algo] + ' ' + strat:<28}{lots:>4}{len(td):>5}{nd:>9,.0f}{nw:>9,.0f}")
    L.append(f"   {'TOTAL':<28}{'':>4}{legs:>5}{tot_d:>9,.0f}{tot_w:>9,.0f}")
    res.update(total_today=round(tot_d, 2), total_week=round(tot_w, 2))
    if not any(s["legs"] or s["week"] for s in res["sleeves"].values()):
        L.append("   (no closed trades this week)")
    opens = [x for a in ALGOS for x in open_legs(algos_dir, a)]
    L += ["", f"OPEN LEGS ({len(opens)})"] + ([f"   {x}" for x in opens] or ["   none"])
    L += ["", "HEALTH (today; ! = needs a look)"]
    for algo in ALGOS:
        h = health(algos_dir, algo, [d]).get(d)
        if h is None:
            continue
        flag = "!" if (h["entry_failed"] or h["exit_failed"] or h["starts"] > 1 or h["api_failed"]
                       or h.get("recovery") or h.get("position_mismatch")) else " "
        L.append(f" {flag} {SHORT[algo]:<5} starts {h['starts']} | entry/exit failed {h['entry_failed']}/{h['exit_failed']} | "
                 f"API failed {h['api_failed']} | WS drops {h['ws_drops']} | feed gaps {h['feed_gaps']} | errors {h['errors']}"
                 + (f" | RESTART ORDERS {h['recovery']}" if h.get("recovery") else "")
                 + (f" | POSITION MISMATCH {h['position_mismatch']}" if h.get("position_mismatch") else ""))
        res.setdefault("health", {})[algo] = h
    fl = [(a, fills(algos_dir, a, d, d)) for a in ALGOS]
    if any(r for _, r in fl):
        L += ["", "FILLS (slip > 0 = worse than the price when sent)"]
        for a, rs in fl:
            sl = [_f(r["slip_pts"]) for r in rs if r["slip_pts"] != ""]
            if rs:
                L.append(f"   {SHORT[a]:<5} {len(rs)} orders | avg slip {sum(sl) / len(sl) if sl else 0:.2f} pts | "
                         f"{sum(_f(r['slip_rs']) for r in rs if r['slip_rs'] != ''):,.0f} Rs")
    return "\n".join(L), res


def tcc_rows(day: date, algos_dir: Path = ALGOS_DIR) -> dict[str, list[dict]]:
    """Algo -> per-strategy realised P&L (after charges) and closed legs for the day, from the journals:
    the same figures as the Telegram summary and the Google Sheet. Enabled sleeves with no trade appear as 0."""
    d = day.isoformat()
    out: dict[str, dict[str, dict]] = {}
    for key in sleeves(algos_dir):
        algo, strat = key.split("/")
        out.setdefault(algo, {})[strat] = {"name": strat, "realised": 0.0, "trades": 0}
    for algo in ALGOS:
        for r in journal(algos_dir, algo):
            if str(r.get("exit_dt", ""))[:10] != d:
                continue
            strat = r.get("strategy") or SINGLE.get(algo, "")
            row = out.setdefault(algo, {}).setdefault(strat, {"name": strat, "realised": 0.0, "trades": 0})
            row["realised"] = round(row["realised"] + _f(r.get("net_rs")), 2)
            row["trades"] += 1
    return {a: list(v.values()) for a, v in out.items() if v}


def push_tcc(day: date, algos_dir: Path = ALGOS_DIR, only_traded: bool = False) -> int:
    """POST the day's per-strategy rows to the control centre (history mode: no intraday point, keeps the
    algo's own open figures). Algo names = folder names unless TCC_NAME_<FOLDER> is set. Returns algos sent."""
    from trading.common.reporting import report_strategy_pnl
    url, key, server = _env("API_BASE_URL"), _env("CONTROL_API_KEY"), _env("SERVER_NAME")
    if not (url and key and server):
        print("[TCC] API_BASE_URL / CONTROL_API_KEY / SERVER_NAME not set - strategy P&L not sent")
        return 0
    sent = 0
    for algo, rows in tcc_rows(day, algos_dir).items():
        if only_traded and not any(r["trades"] for r in rows):
            continue
        name = _env(f"TCC_NAME_{algo}") or algo
        if report_strategy_pnl(url, key, name, server, rows, realised=round(sum(r["realised"] for r in rows), 2),
                               for_date=day, history=True):
            sent += 1
    return sent


def main():
    ap = argparse.ArgumentParser(description="Daily Telegram summary")
    ap.add_argument("--day", help="YYYY-MM-DD (default today)")
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--sheet", action="store_true", help="also write the day's per-strategy P&L to the Google Sheet (implied by --send)")
    ap.add_argument("--no-sheet", action="store_true", help="with --send: Telegram only")
    ap.add_argument("--algos-dir", default=str(ALGOS_DIR))
    ap.add_argument("--out", default=str(OUT_DIR))
    ap.add_argument("--no-tcc", action="store_true", help="with --send: do not post per-strategy P&L to the control centre")
    ap.add_argument("--tcc-backfill", type=int, metavar="DAYS",
                    help="post per-strategy P&L of the last DAYS days to the control centre (one-off history load) and exit")
    a = ap.parse_args()
    if a.tcc_backfill:
        n = 0
        for i in range(a.tcc_backfill, -1, -1):
            n += push_tcc(date.today() - timedelta(days=i), Path(a.algos_dir), only_traded=True)
        print(f"[TCC] backfill: {n} algo-day(s) sent")
        return
    day = date.fromisoformat(a.day) if a.day else date.today()
    text, res = report(day, Path(a.algos_dir))
    print(text)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / f"{day.isoformat()}.md").write_text("```\n" + text + "\n```\n")
    if a.send:
        send_telegram(text, kind="daily")
    if (a.send or a.sheet) and not a.no_sheet:
        if res.get("health"):                  # at least one algo ran today (skips holidays / weekends)
            from trading.weekly_check import gsheet
            gsheet.push(res)
        else:
            print("[GSHEET] no algo ran on this day - nothing written")
    if a.send and not a.no_tcc and res.get("health"):
        print(f"[TCC] per-strategy P&L sent for {push_tcc(day, Path(a.algos_dir))} algo(s)")


if __name__ == "__main__":
    main()
