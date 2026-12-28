"""
MCX_Gold_Straddle configuration - evening short ATM straddle on GOLDM (research: COMMODITY/MCX_C5_RESEARCH M14 row A)
and CRUDEOIL (M17, added 28 Dec 2026).

Rules (exactly as backtested, 1 lot each leg):
  17:30 candle close  ATM = the 100-pt strike with the smallest |CE - PE| (put-call parity) among strikes whose CE and PE
                      both traded in the last 60 minutes, nearest GOLDM option expiry on or after today.
                      SELL 1 lot ATM CE + 1 lot ATM PE at their last traded price.
  every 1-min close   a leg whose price >= 1.725 x its entry is bought back on its own (the other leg carries on).
  23:29 candle close  buy back whatever is still open.
Backtest (Apr 2022 - Nov 2026, 1 lot, 0.5% slippage): +Rs5.37L over 1,106 evenings, t 5.5, win 69%, worst day -Rs31.6k,
max DD -Rs40.1k; 1% slippage +Rs2.55L (t 2.6). 2023 only ~Rs46k - most of the profit is 2025-26.

PAPER ONLY. GOLD_STRADDLE_LIVE=true is refused at start-up until live order handling is built and the paper run passes.
The paper run also records bid/ask at every fill so the real spread cost can be measured (see README).
"""
import os
from pathlib import Path


def _env_flag(*names, default="false"):
    for name in names:
        val = os.getenv(name)
        if val is not None:
            return str(val).strip().lower() in ("1", "true", "yes", "on", "y")
    return str(default).strip().lower() in ("1", "true", "yes", "on", "y")


def _load_env():
    """Credentials come from the environment or the git-ignored trading/.env - never from this file."""
    envf = Path(__file__).resolve().parents[3] / "trading" / ".env"
    if envf.is_file():
        for raw in envf.read_text(encoding="utf-8", errors="ignore").splitlines():
            raw = raw.strip()
            if raw and not raw.startswith("#") and "=" in raw:
                k, _, v = raw.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


_load_env()
ALGO_NAME = "MCX_Gold_Straddle"       # must equal the name registered in the control centre
STRATEGY = "gold_straddle"
DRY_RUN = not _env_flag("GOLD_STRADDLE_LIVE", default="false")
clientid = os.environ.get("ANGELONE_CLIENT_ID", "").strip()
apikey = os.environ.get("ANGELONE_API_KEY", "").strip()
mpin = (os.environ.get("ANGELONE_MPIN") or os.environ.get("ANGELONE_PASSWORD") or "").strip()
token = os.environ.get("ANGELONE_TOTP_SECRET", "").strip()

# ============================ INSTRUMENTS ============================
EXCH = "MCX"
# One evening straddle per instrument, same rules. Each has its own option chain, legs, journal strategy name.
#   GOLDM    (M14 A)            Apr 2022 - Nov 2026, 1 lot: +Rs5.37L, t 5.5, worst day -Rs31.6k; 1% slippage +Rs2.55L (t 2.6)
#   CRUDEOIL (M17, added 28 Dec) Jan 2021 - Nov 2026, 1 lot: +Rs12.07L, t 9.0, every year positive, worst day -Rs23.2k,
#                               max DD -Rs36.2k; 1% slippage +Rs5.52L (t 4.1); last 2 years thinner (+Rs3.42L, 1%: +Rs0.80L)
# Turn crude off with MCX_STRADDLE_CRUDE_ENABLED=false in trading/.env (gold carries on unchanged).
CRUDE_ENABLED = _env_flag("MCX_STRADDLE_CRUDE_ENABLED", default="true")
INSTRUMENTS = [
    dict(key="gold", name="GOLDM", strategy="gold_straddle", mult=10, lots=1, step=100, half_width=1500),
]
if CRUDE_ENABLED:
    # Crude Oil options, 100 bbl: Rs 100 per 1-point move per lot; strikes every 50
    INSTRUMENTS.append(dict(key="crude", name="CRUDEOIL", strategy="crude_straddle", mult=100, lots=1, step=50, half_width=500))
STRATEGY = "gold_straddle"            # gold's journal name (kept for older code paths)
NAME = "GOLDM"
MULT = 10
LOTS = 1
STRIKE_STEP = 100
STRIKE_HALF_WIDTH = 1500

# ============================ STRATEGY (M14 A) ============================
ENTRY_AT = (17, 31, 0)                # act at 17:31:00 = on the 17:30 candle's close (backtest: 17:30 one-minute close)
ENTRY_LATEST = (17, 36, 0)            # if the process was late (restart), still enter until here; never after
LIQUIDITY_MIN = 60                    # both ATM legs must have traded within this many minutes before entry
SL_MULT = 1.725                       # per-leg stop on 1-minute closes
EXIT_AT = (23, 29, 30)                # buy back at the 23:29 candle's close (MCX shuts 23:30 in summer)
SESSION_END = (23, 56)                # process stops after the MCX close

# Spread filter: LOG-ONLY in paper (records "would skip"). Skip the evening if bid-ask > this % of the mid on either leg.
SPREAD_MAX_PCT = 1.0
SPREAD_FILTER_ACTIVE = False

# ============================ RUNTIME ============================
ALGO_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = ALGO_DIR / "runtime"
STATE_FILE = RUNTIME_DIR / "state.json"
JOURNAL_FILE = RUNTIME_DIR / "journal.csv"
LOG_DIR = ALGO_DIR / "logs"
QUOTE_BATCH = 50                      # tokens per getMarketData call (Angel limit)
monitoring_enabled = True
objconn = None                        # SmartConnect session, set by main.py
kill_switch = False
TOTAL_LOTS = sum(2 * i["lots"] for i in INSTRUMENTS)
