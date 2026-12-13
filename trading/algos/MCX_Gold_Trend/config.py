"""
MCX_Gold_Trend configuration - Prithvi M3 trend rules on MCX Gold Mini futures,
09:00-23:30, flat at 23:30 (research: COMMODITY/MCX_C5_RESEARCH M3 + M6 W3).

PAPER ONLY. GOLD_LIVE=true is reserved for later and is refused at start-up until
live order handling is built and the paper run has passed (see README).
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
ALGO_NAME = "MCX_Gold_Trend"          # must equal the name registered in the control centre
DRY_RUN = not _env_flag("GOLD_LIVE", default="false")
clientid = os.environ.get("ANGELONE_CLIENT_ID", "").strip()
apikey = os.environ.get("ANGELONE_API_KEY", "").strip()
mpin = (os.environ.get("ANGELONE_MPIN") or os.environ.get("ANGELONE_PASSWORD") or "").strip()
token = os.environ.get("ANGELONE_TOTP_SECRET", "").strip()

# ============================ INSTRUMENT ============================
SYMBOL_NAME = "GOLDM"                 # Gold Mini, 100 g, quoted per 10 g
EXCH = "MCX"
WS_EXCH_TYPE = 5                      # SmartWebSocketV2 exchange type for MCX
MULT = 10                             # rupees per 1-point move per lot
LOTS = 1
TICK = 1.0
ROLL_DAYS = 5                         # trade the nearest contract with more than this many calendar days to expiry

# ============================ STRATEGY ============================
WINDOW_START = 9 * 60                 # 09:00
WINDOW_END = 23 * 60 + 30             # 23:30 - flat here
RSI_N, ATR_N, RSI_UP, RSI_DN = 14, 14, 60.0, 40.0
ROUND = 10.0
WARMUP_BARS = 220                     # hourly candles before signals count
HISTORY_DAYS = 45                     # calendar days of hourly history for the warm-up

# ============================ RUNTIME ============================
SESSION_END = (23, 56)                # stop after the MCX close (23:30 summer / 23:55 winter)
ALGO_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = ALGO_DIR / "runtime"
STATE_FILE = RUNTIME_DIR / "state.json"
JOURNAL_FILE = RUNTIME_DIR / "journal.csv"
LOG_DIR = ALGO_DIR / "logs"
monitoring_enabled = True
objconn = None                        # SmartConnect session, set by main.py
kill_switch = False
