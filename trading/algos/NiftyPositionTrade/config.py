"""
NiftyPositionTrade configuration - weekly-Supertrend quarterly NIFTY condor ("Next Level Leap"),
research: NIFTY_DTE_EDGE_RESEARCH REGISTRY P83 (independent retest pending - needs NSE daily bhavcopy).

PAPER ONLY. NPT_LIVE=true is reserved for later and is refused at start-up until live order handling is built
and the paper run has passed (see README).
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
ALGO_NAME = "NiftyPositionTrade"      # must equal the name registered in the control centre
DRY_RUN = not _env_flag("NPT_LIVE", default="false")
clientid = os.environ.get("ANGELONE_CLIENT_ID", "").strip()
apikey = os.environ.get("ANGELONE_API_KEY", "").strip()
mpin = (os.environ.get("ANGELONE_MPIN") or os.environ.get("ANGELONE_PASSWORD") or "").strip()
token = os.environ.get("ANGELONE_TOTP_SECRET", "").strip()

# ============================ INSTRUMENT ============================
INDEX_NAME = "NIFTY"
INDEX_EXCH, INDEX_TOKEN = "NSE", "99926000"     # NIFTY 50 spot
OPT_EXCH = "NFO"
LOT_SIZE = 65                         # NIFTY lot size (Jan 2026 onwards) - verify before live
LOTS = 1

# ============================ STRATEGY ============================
WIDTH = 1000                          # strike step of the condor and rounding of K
MIN_DTE = 45                          # nearest quarterly expiry at least this many calendar days away
TARGET_FRAC = 0.5                     # book at half of the maximum profit (W - debit)
BUDGET_EXTRA = ((2019, 7), (2024, 7))  # full Budgets after an election (February is always a Budget month) - add (2029, 7) when known
DECISION_TIME = (15, 20)              # one decision a day on the last price at this time (~the close)
HISTORY_DAYS = 1100                   # calendar days of daily candles for the Supertrends (weekly needs ~1 year)
PAPER_SLIPPAGE_PCT = 0.5              # paper fills: buy at LTP +0.5%, sell at LTP -0.5% (as the backtest)

# ============================ RUNTIME ============================
SESSION_END = (15, 26)                # report and stop after the decision (the 15:27 schedule stops everyone else)
ALGO_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = ALGO_DIR / "runtime"
STATE_FILE = RUNTIME_DIR / "state.json"
JOURNAL_FILE = RUNTIME_DIR / "journal.csv"
LOG_DIR = ALGO_DIR / "logs"
monitoring_enabled = True
objconn = None                        # SmartConnect session, set by main.py
kill_switch = False
