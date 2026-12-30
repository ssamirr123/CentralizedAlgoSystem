#!/usr/bin/env python3
"""Weekly paper-vs-backtest check for NEP, SEP, Gold and NPT (no broker login; reads files only).

  python3 -m trading.weekly_check.check                     this week (Mon -> today)
  python3 -m trading.weekly_check.check --week-ending 2026-12-18 --send
  python3 -m trading.weekly_check.check --replay NEP=replay_week.csv     (on the Mac: trade-by-trade match)

Server: Friday 23:45 cron with --send (after Gold closes at 23:30, before the 00:05 shutdown; Telegram, same bot as the algos). Report also saved to
trading/data/weekly_check/<week-ending>.md and the sleeve statuses to trading/data/weekly_check/state.json.

Checks
  1. Result vs backtest: each sleeve's week net (journal.csv, closed by exit date) against its own backtest
     weekly distribution x live lots (baseline.json). GREEN inside p10..p90 (or above), AMBER below p10 or an
     odd trade count, RED worse than the worst backtest week, or the paper fall-from-peak > 1.5x backtest MDD.
     Standing rule: 2 RED weeks in a row -> cut that sleeve to 1 lot; 3 -> pause it.
  2. Execution: runtime/fills.csv - average slippage (fill vs LTP when sent), decision drift (LTP vs the price
     the rules used), latency on live orders.
  3. Health: per-day counts from logs/<date>/app.log - restarts, failed entries/exits, API failures, access-rate
     errors, websocket drops, feed gaps.
  4. (optional) --replay ALGO=trades.csv: the live code replayed on the week's data (replay/replay.py output)
     vs the paper legs: matched / missed / extra.
"""
from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRADING = HERE.parent
ALGOS_DIR = TRADING / "algos"
OUT_DIR = TRADING / "data" / "weekly_check"
BASELINE = HERE / "baseline.json"
ALGOS = ("NiftyEdgePortfolio", "SensexEdgePortfolio", "MCX_Gold_Trend", "NiftyPositionTrade", "MCX_Gold_Straddle")
SHORT = {"NiftyEdgePortfolio": "NEP", "SensexEdgePortfolio": "SEP", "MCX_Gold_Trend": "GOLD", "NiftyPositionTrade": "NPT",
         "MCX_Gold_Straddle": "GSTR"}
SINGLE = {"MCX_Gold_Trend": "gold_trend", "NiftyPositionTrade": "npt_condor", "MCX_Gold_Straddle": "gold_straddle"}
MCX_MULT = ("MCX_Gold_Trend", "MCX_Gold_Straddle")    # journal qty = lots x MULT (Rs per point), not lots x LOT_SIZE
# Second instruments inside an MCX algo trade a different contract size than the algo's MULT (journal qty = lots x their mult).
STRAT_UNITS = {"MCX_Gold_Trend/silver_trend": 5.0, "MCX_Gold_Straddle/crude_straddle": 100.0}
# Strategies that get a sheet/report column from day one when their name appears in the algo's config.py
DAY_ONE = {"MCX_Gold_Trend": ("silver_trend",), "MCX_Gold_Straddle": ("crude_straddle",)}
HEALTH = {
    "starts": r"\[STARTUP\].*DRY_RUN=",          # the one start banner (not the 15:31 stop/shutdown lines)
    "entry_failed": r"ENTRY FAILED",
    "exit_failed": r"EXIT FAILED",
    "api_failed": r"\[API FAILED\]|\[ORDER FAILED\]",
    "access_rate": r"(?i)access rate",
    "ws_drops": r"\[WS\] disconnected|Connection closed",
    "feed_gaps": r"\[WS\] feed gap",
    "errors": r"\[ERROR\]",
    "recovery": r"\[CRITICAL\] \[RECOVERY\]",
    "position_mismatch": r"\[POSITION CHECK\].*(MISMATCH|unavailable)",
}


# ---------------------------------------------------------------- inputs
def _literal(path: Path, name: str):
    """Value of a top-level `NAME = <literal>` in a config file, without importing it."""
    try:
        for node in ast.parse(path.read_text()).body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
                return ast.literal_eval(node.value)
    except Exception:
        pass
    return None


def lot_units(algos_dir: Path = ALGOS_DIR) -> dict[str, float]:
    """Journal qty per lot: LOT_SIZE (NEP/SEP/NPT option legs) or MULT (MCX Gold futures / GOLDM option legs: qty = lots x MULT)."""
    out = {}
    for algo in ALGOS:
        cfg = algos_dir / algo / "config.py"
        if cfg.exists():
            v = _literal(cfg, "MULT" if algo in MCX_MULT else "LOT_SIZE")
            if v:
                out[algo] = float(v)
    return out


def row_lots(r: dict, unit: float | None, default: int) -> float:
    """Lots this closed leg was actually traded with (journal qty / lot size); config lots if unknown."""
    q = _f(r.get("qty"), 0.0)
    return max(q / unit, 1e-9) if unit and q > 0 else float(default)


def sleeves(algos_dir: Path = ALGOS_DIR) -> dict[str, int]:
    """'Algo/strategy' -> live lots, enabled sleeves only."""
    out = {}
    for algo in ALGOS:
        cfg = algos_dir / algo / "config.py"
        if not cfg.exists():
            continue
        if algo in SINGLE:
            out[f"{algo}/{SINGLE[algo]}"] = int(_literal(cfg, "LOTS") or 1)
            txt = cfg.read_text(errors="ignore")
            for extra in DAY_ONE.get(algo, ()):
                if f'"{extra}"' in txt:
                    out[f"{algo}/{extra}"] = 1                      # column from day one, not only after its first trade
            for r in journal(algos_dir, algo):                      # e.g. MCX_Gold_Trend's silver_trend leg (Dec 2026)
                s = r.get("strategy") or ""
                if s and f"{algo}/{s}" not in out:
                    out[f"{algo}/{s}"] = 1
            continue
        for name, s in (_literal(cfg, "STRATEGIES") or {}).items():
            if s.get("enabled") and s.get("lots", 0) > 0:
                out[f"{algo}/{name}"] = int(s["lots"])
    return out


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path) as fh:
        return list(csv.DictReader(fh))


def journal(algos_dir: Path, algo: str) -> list[dict]:
    return _rows(algos_dir / algo / "runtime" / "journal.csv")


def fills(algos_dir: Path, algo: str, frm: str, to: str) -> list[dict]:
    return [r for r in _rows(algos_dir / algo / "runtime" / "fills.csv") if frm <= r["ts"][:10] <= to]


def health(algos_dir: Path, algo: str, days: list[str]) -> dict[str, dict[str, int]]:
    out = {}
    pats = {k: re.compile(v) for k, v in HEALTH.items()}
    for d in days:
        f = algos_dir / algo / "logs" / d / "app.log"
        if not f.exists():
            continue
        c = dict.fromkeys(HEALTH, 0)
        with open(f, errors="replace") as fh:
            for line in fh:
                for k, p in pats.items():
                    if p.search(line):
                        c[k] += 1
        out[d] = c
    return out


# ---------------------------------------------------------------- checks
def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def max_drawdown(rows: list[dict], unit: float | None = None, default_lots: int = 1) -> float:
    """Largest fall from peak of the cumulative PER-LOT net (each leg divided by the lots it was traded with)."""
    by_day = defaultdict(float)
    for r in rows:
        by_day[str(r.get("exit_dt", ""))[:10]] += _f(r.get("net_rs")) / row_lots(r, unit, default_lots)
    cum = peak = dd = 0.0
    for d in sorted(by_day):
        cum += by_day[d]; peak = max(peak, cum); dd = min(dd, cum - peak)
    return dd


def judge(net: float, n: int, lots: int, base: dict | None, dd_since_start: float, frac: float = 1.0) -> tuple[str, str]:
    """(GREEN/AMBER/RED/INFO, note) for one sleeve's week. frac = share of the week elapsed (trading days / 5)."""
    if not base:
        return "INFO", "no weekly baseline (health only)"
    notes = []
    status = "GREEN"
    if dd_since_start < 1.5 * base["mdd"]:            # both per lot
        status = "RED"; notes.append(f"fall from peak {dd_since_start:,.0f}/lot > 1.5x backtest MDD")
    if n and net < base["min"] * lots:
        status = "RED"; notes.append("worse than the worst backtest week")
    elif n and net < base["p10"] * lots and status != "RED":
        status = "AMBER"; notes.append("bottom 10% of backtest weeks")
    if n == 0 and base["trades_mean"] * frac >= 1.5:
        status = "AMBER" if status == "GREEN" else status
        notes.append(f"no trades (backtest ~{base['trades_mean']:.1f}/week) - missed signals?")
    elif base["trades_p90"] and n > 2 * base["trades_p90"] + 1:
        status = "AMBER" if status == "GREEN" else status
        notes.append(f"{n} closed legs vs usual <= {base['trades_p90']:.0f} - extra trades?")
    if n and net > base["p90"] * lots and not notes:
        notes.append("top 10% week")
    return status, "; ".join(notes)


def streak(state: dict, key: str, week: str, status: str) -> int:
    """Consecutive RED weeks for this sleeve ending at `week` (state['weeks'] = {week: {key: status}})."""
    weeks = state.setdefault("weeks", {})
    weeks.setdefault(week, {})[key] = status
    k = 0
    for w in sorted(weeks, reverse=True):
        if w > week:
            continue
        if weeks[w].get(key) == "RED":
            k += 1
        else:
            break
    return k


def replay_match(paper: list[dict], replay_csv: Path, frm: str, to: str) -> dict:
    """Live-code replay legs vs paper legs, keyed (strategy, entry date, strike, CE/PE)."""
    rep = [r for r in _rows(replay_csv) if frm <= r["entry_date"] <= to]
    key_r = lambda r: (r["strategy"], r["entry_date"], int(float(r["strike"])), r["leg"])
    key_p = lambda r: (r["strategy"], str(r["entry_dt"])[:10], int(float(r.get("strike") or 0)), r.get("opt", ""))
    R = {key_r(r) for r in rep}
    P = {key_p(r) for r in paper if frm <= str(r["entry_dt"])[:10] <= to}
    return {"matched": len(R & P), "missed": sorted(R - P), "extra": sorted(P - R)}


# ---------------------------------------------------------------- report
def run(week_end: date, algos_dir: Path = ALGOS_DIR, baseline_path: Path = BASELINE, state_path: Path | None = None,
        replays: dict[str, Path] | None = None) -> tuple[str, dict]:
    frm = (week_end - timedelta(days=week_end.weekday())).isoformat()
    to = week_end.isoformat()
    days = [(date.fromisoformat(frm) + timedelta(days=i)).isoformat() for i in range((week_end - date.fromisoformat(frm)).days + 1)]
    base = json.load(open(baseline_path))["sleeves"] if Path(baseline_path).exists() else {}
    state = json.load(open(state_path)) if state_path and Path(state_path).exists() else {}
    live = sleeves(algos_dir)
    units = lot_units(algos_dir)
    L = [f"WEEKLY CHECK  {frm} -> {to}", "",
         "1) RESULT vs BACKTEST (net Rs, live lots; normal = backtest p10..p90 week)",
         f"   {'sleeve':<28}{'lots':>4}{'legs':>5}{'net':>9}  {'normal range':>17}  status"]
    result = {"from": frm, "to": to, "sleeves": {}, "actions": []}
    jr = {a: journal(algos_dir, a) for a in ALGOS}
    has_journal = {a: (algos_dir / a / "runtime" / "journal.csv").exists() for a in ALGOS}
    frac = min(1.0, sum(date.fromisoformat(d).weekday() < 5 for d in days) / 5)
    for key, lots in live.items():
        algo, strat = key.split("/")
        rows = [r for r in jr[algo] if r.get("strategy") == strat]
        wk = [r for r in rows if frm <= str(r.get("exit_dt", ""))[:10] <= to]
        net = sum(_f(r.get("net_rs")) for r in wk)
        b = base.get(key)
        unit = STRAT_UNITS.get(key, units.get(algo))
        traded = max((row_lots(r, unit, lots) for r in wk), default=lots)
        lots_eff = max(1, round(traded))                  # judge the week at the size it was traded (lot changes)
        if has_journal[algo]:
            status, note = judge(net, len(wk), lots_eff, b, max_drawdown(rows, unit, lots), frac)
            if lots_eff != lots:
                note = "; ".join(x for x in (f"traded at {lots_eff} lots, now {lots}", note) if x)
        else:
            status, note = "INFO", "no journal.csv here yet (not running on this server, or no closed trade yet)"
        k = streak(state, key, to, status)
        rng = f"{b['p10'] * lots_eff:>8,.0f}..{b['p90'] * lots_eff:<8,.0f}" if b else f"{'-':>17}"
        L.append(f"   {SHORT[algo] + ' ' + strat:<28}{lots_eff:>4}{len(wk):>5}{net:>9,.0f}  {rng}  {status}"
                 + (f"  ({note})" if note else ""))
        result["sleeves"][key] = {"lots": lots, "legs": len(wk), "net": round(net, 2), "status": status, "note": note,
                                  "red_streak": k}
        if k >= 3:
            result["actions"].append(f"{SHORT[algo]} {strat}: 3 RED weeks in a row -> PAUSE it (enabled: False)")
        elif k == 2:
            result["actions"].append(f"{SHORT[algo]} {strat}: 2 RED weeks in a row -> cut to 1 lot")
    tot = sum(s["net"] for s in result["sleeves"].values())
    L.append(f"   {'TOTAL':<28}{'':>4}{sum(s['legs'] for s in result['sleeves'].values()):>5}{tot:>9,.0f}")

    L += ["", "2) EXECUTION (fills.csv; slip > 0 = worse than the price when the order went in)",
          f"   {'sleeve':<28}{'orders':>7}{'avg slip':>9}{'slip Rs':>9}{'drift':>7}{'latency':>9}"]
    any_fill = False
    for algo in ALGOS:
        by = defaultdict(list)
        for r in fills(algos_dir, algo, frm, to):
            by[r["strategy"]].append(r)
        for strat, rs in sorted(by.items()):
            any_fill = True
            sl = [_f(r["slip_pts"]) for r in rs if r["slip_pts"] != ""]
            srs = sum(_f(r["slip_rs"]) for r in rs if r["slip_rs"] != "")
            drift = [(_f(r["signal_px"]) - _f(r["ref_px"])) * (1 if r["side"].startswith("B") else -1)
                     for r in rs if r["ref_px"] != "" and r["signal_px"] != ""]
            lat = [_f(r["latency_ms"]) for r in rs if r["latency_ms"] != ""]
            L.append(f"   {SHORT[algo] + ' ' + strat:<28}{len(rs):>7}{(sum(sl) / len(sl) if sl else 0):>9.2f}{srs:>9,.0f}"
                     f"{(sum(drift) / len(drift) if drift else 0):>7.2f}{(str(int(sum(lat) / len(lat))) + 'ms') if lat else '-':>9}")
    if not any_fill:
        L.append("   (no fills.csv rows this week - fill logging starts with the next run of each algo)")

    L += ["", "3) HEALTH (from the logs; ! = needs a look)"]
    for algo in ALGOS:
        h = health(algos_dir, algo, days)
        if not h:
            L.append(f"   {SHORT[algo]:<5} no logs found for {frm}..{to} on this machine")
            continue
        t = {k: sum(d[k] for d in h.values()) for k in HEALTH}
        flag = "!" if (t["entry_failed"] or t["exit_failed"] or t["starts"] > len(h) + 1 or t["access_rate"] > 20) else " "
        L.append(f" {flag} {SHORT[algo]:<5} days {len(h)} | starts {t['starts']} | entry/exit failed {t['entry_failed']}/"
                 f"{t['exit_failed']} | API failed {t['api_failed']} | access-rate {t['access_rate']} | WS drops "
                 f"{t['ws_drops']} | feed gaps {t['feed_gaps']} | errors {t['errors']}")
        bad = [d for d, c in h.items() if c["entry_failed"] or c["exit_failed"]]
        if bad:
            L.append(f"         failed orders on: {', '.join(bad)}")
        result.setdefault("health", {})[algo] = t

    if replays:
        L += ["", "4) REPLAY MATCH (live code on the week's data vs paper legs)"]
        for name, path in replays.items():
            algo = {v: k for k, v in SHORT.items()}.get(name.upper(), name)
            m = replay_match(jr.get(algo, []), Path(path), frm, to)
            L.append(f"   {name}: matched {m['matched']} | missed {len(m['missed'])} | extra {len(m['extra'])}")
            for tag, items in (("missed", m["missed"]), ("extra", m["extra"])):
                for it in items[:8]:
                    L.append(f"      {tag}: {it[0]} {it[1]} {it[2]}{it[3]}")
            result.setdefault("replay", {})[name] = {"matched": m["matched"], "missed": len(m["missed"]), "extra": len(m["extra"])}

    L += ["", "ACTIONS"] + ([f" * {a}" for a in result["actions"]] or [" * none - keep the line-up"])
    L += ["", "Rule: 2 RED weeks in a row -> 1 lot; 3 -> pause. One bad week alone means nothing."]
    if state_path:
        Path(state_path).parent.mkdir(parents=True, exist_ok=True)
        json.dump(state, open(state_path, "w"), indent=1)
    return "\n".join(L), result


def _env(name: str) -> str:
    v = os.environ.get(name, "").strip()
    if v:
        return v
    envf = TRADING / ".env"
    if envf.exists():
        for line in envf.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#") and line.split("=", 1)[0].strip() == name:
                return line.split("=", 1)[1].strip().strip("'\"")
    return ""


def _report_target(kind: str = "weekly") -> tuple[str, str]:
    """Where a report goes. kind "weekly" (check.py) or "daily" (daily.py).
    First match wins: TELEGRAM_WEEKLY_* / TELEGRAM_DAILY_* (each report its own bot or chat),
    then TELEGRAM_REPORT_* (one bot or chat for both reports), then the algos' TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID."""
    k = "DAILY" if kind == "daily" else "WEEKLY"
    return (_env(f"TELEGRAM_{k}_BOT_TOKEN") or _env("TELEGRAM_REPORT_BOT_TOKEN") or _env("TELEGRAM_BOT_TOKEN"),
            _env(f"TELEGRAM_{k}_CHAT_ID") or _env("TELEGRAM_REPORT_CHAT_ID") or _env("TELEGRAM_CHAT_ID"))


def send_telegram(text: str, kind: str = "weekly") -> bool:
    token, chat = _report_target(kind)
    if not (token and chat):
        print("[TELEGRAM] not configured (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID in trading/.env) - report saved only")
        return False
    import html
    import requests
    ok = True
    for i in range(0, len(text), 3500):
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=15,
                              data={"chat_id": chat, "text": f"<pre>{html.escape(text[i:i + 3500])}</pre>", "parse_mode": "HTML"})
            j = r.json() if r.content else {}
            if not j.get("ok"):
                ok = False
                print(f"[TELEGRAM] failed: {j.get('description', r.status_code)}")
        except Exception as e:                          # never print the URL (it contains the token)
            ok = False
            print(f"[TELEGRAM] failed: {type(e).__name__}")
    if ok:
        print(f"[TELEGRAM] sent ({kind})")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--week-ending", help="YYYY-MM-DD (default today); the week runs Monday -> this day")
    ap.add_argument("--send", action="store_true", help="send to Telegram")
    ap.add_argument("--replay", action="append", default=[], help="ALGO=path to replay trades csv (NEP=..., SEP=...)")
    ap.add_argument("--algos-dir", default=str(ALGOS_DIR))
    ap.add_argument("--out", default=str(OUT_DIR))
    a = ap.parse_args()
    we = date.fromisoformat(a.week_ending) if a.week_ending else date.today()
    out = Path(a.out)
    text, _ = run(we, Path(a.algos_dir), BASELINE, out / "state.json",
                  dict(x.split("=", 1) for x in a.replay) if a.replay else None)
    print(text)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{we.isoformat()}.md").write_text("```\n" + text + "\n```\n")
    if a.send:
        send_telegram(text, kind="weekly")


if __name__ == "__main__":
    main()
