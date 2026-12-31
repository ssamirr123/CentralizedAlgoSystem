"""
NiftyEdgePortfolio configuration.

One process runs several independent NIFTY option-selling strategies (plug-ins
under strategies/). Each strategy has its own ENABLED flag, lots, order tag,
state section and P&L. Rules are the ones validated in the Nov 2026 backtests
(NIFTY_DTE_EDGE_RESEARCH); see README.md before changing any number here.
"""
import os
from pathlib import Path


def _env_flag(*names, default="false"):
    for name in names:
        val = os.getenv(name)
        if val is not None:
            return str(val).strip().lower() in ("1", "true", "yes", "on", "y")
    return str(default).strip().lower() in ("1", "true", "yes", "on", "y")


# ============================ RUN MODE ============================
# Paper by default. Real orders ONLY when NEP_LIVE=true is set (environment or
# trading/.env). This algo deliberately does NOT read BOT_DRY_RUN, so switching
# another algo (DoubleStraddelAlgo / CombinedVwapNifty) to live can never switch
# this one to live by accident.
ALGO_NAME = "NiftyEdgePortfolio"   # must equal the name registered in the control centre


# ============================ CREDENTIALS ============================
def _angel_creds() -> dict:
    """From the environment, falling back to the git-ignored trading/.env.
    NEVER hard-code real values in this file."""
    envf = Path(__file__).resolve().parents[3] / "trading" / ".env"
    if envf.is_file():
        for raw in envf.read_text(encoding="utf-8", errors="ignore").splitlines():
            raw = raw.strip()
            if raw and not raw.startswith("#") and "=" in raw:
                k, _, v = raw.partition("=")
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))

    def g(*names):
        for n in names:
            v = os.environ.get(n, "").strip()
            if v:
                return v
        return ""

    return {"clientid": g("ANGELONE_CLIENT_ID"), "apikey": g("ANGELONE_API_KEY"),
            "mpin": g("ANGELONE_MPIN", "ANGELONE_PASSWORD"), "token": g("ANGELONE_TOTP_SECRET")}


_ANGEL = _angel_creds()              # also loads trading/.env into os.environ
DRY_RUN = not _env_flag("NEP_LIVE", default="false")
clientid = _ANGEL["clientid"]
apikey = _ANGEL["apikey"]
mpin = _ANGEL["mpin"]
token = _ANGEL["token"]

# ============================ INSTRUMENT ============================
INDEX_NAME = "NIFTY"
INDEX_TOKEN = "99926000"     # NIFTY 50 spot (NSE)
INDEX_EXCH = "NSE"
OPT_EXCH = "NFO"
STRIKE_STEP = 50
LOT_SIZE = 65                # NIFTY lot size (Jan 2026 onwards) - verify before live
FREEZE_QTY = 1800            # exchange freeze quantity per order
CHAIN_HALF_WIDTH = 2000      # subscribe strikes ATM +/- this for chain scans

# ============================ STRATEGIES ============================
# Live plan (27 Nov 2026): P30 sizing strangle60 x2, otm4 x1, btst9 x2, st10 x1, stbt x1 on Rs20L.
# 6 Dec 2026: Tuesday split strangle60 x1 + straddle0920 x1 (same Rs6.3L margin; backtest max DD -Rs23.6k vs -Rs45.3k for strangle60 x2).
# Real margin is ~Rs1.58L per naked short leg per lot (user: 2-lot expiry strangle = Rs6.3L).
# margin_per_lot = margin for ONE entry call of that strategy (per lot): strangle60 / otm4 enter 2 legs at once,
# btst9 enters one side at a time, st10 / stbt one leg. Worst case all open (Tuesday) ~Rs19.2L, usually ~Rs16L;
# the live margin check (broker available margin) skips an entry if it does not fit.
# Rollout: strangle60 first, then otm4_1day + btst9, then st10 - flip "enabled" one at a time.
STRATEGIES = {
    "strangle60": {"enabled": True, "lots": 1, "tag": "NEP_S60",   "margin_per_lot": 315000},   # 2 short legs (expiry day); 1 lot from 6 Dec 2026 (other lot moved to straddle0920)
    "otm4_1day":  {"enabled": True, "lots": 1, "tag": "NEP_OTM4",  "margin_per_lot": 315000},   # 2 short legs
    "btst9":      {"enabled": True, "lots": 2, "tag": "NEP_BTST9", "margin_per_lot": 158000},   # per side (1 leg)
    "st10":       {"enabled": True, "lots": 1, "tag": "NEP_ST10",  "margin_per_lot": 158000},   # 1 short ATM leg
    "stbt":       {"enabled": True, "lots": 1, "tag": "NEP_STBT",  "margin_per_lot": 182000},   # 1 short 200-ITM leg
    # 09:20 expiry-day ATM straddle, 30% SL per leg (added 6 Dec 2026, paper first) - NIFTY_0DTE_STRADDLE_0920_SL30
    "straddle0920": {"enabled": True, "lots": 1, "tag": "NEP_STR920", "margin_per_lot": 315000},  # 2 short ATM legs (expiry day)
    # P44 Upsurge option BUYING (added 1 Dec 2026, paper): long options, so "margin" = premium paid (~Rs250 x 65 per lot)
    "upsurge_ce": {"enabled": True, "lots": 3, "tag": "NEP_UPCE", "margin_per_lot": 20000},
    "upsurge_pe": {"enabled": True, "lots": 1, "tag": "NEP_UPPE", "margin_per_lot": 20000},   # 3 -> 1 lot (17 Dec 2026): weakest sleeve (P82 recheck: t 1.62, one-day dependent)
    # P63 NIFTY_BTST_Option_Buy (added 9 Dec 2026, paper first): Sanket's BTST rules, Rs62.5 options.
    # Long options: "margin" = premium for one side (~Rs62.5 x 1.5 x 65 = Rs6.1k) with room; CE and PE can both be held.
    "nifty_btst_option_buy": {"enabled": True, "lots": 1, "tag": "NEP_BTSTOB", "margin_per_lot": 10000},
    # P111-B (added 23 Dec 2026, paper first): DTE2 12-delta strangle held to expiry, 25-delta stop. Judge on the
    # Tuesday-expiry era (backtest t 1.34 there) over 3-6 months before NEP_LIVE. Holds Fri/Mon/Tue - watch Tuesday margin.
    "delta12_dte2": {"enabled": True, "lots": 1, "tag": "NEP_D12", "margin_per_lot": 165000},   # 2 short OTM legs
    # P118 + P122 EMA Rocket (added 31 Dec 2026, paper first): 15-min EMA10/25 cross -> ~Rs100 monthly CE, roll at 10 days.
    # Long option: "margin" = premium (~Rs100 x 65). Keep ~Rs1.2L of capital per lot for its drawdowns (backtest worst -70k).
    "ema_rocket": {"enabled": True, "lots": 1, "tag": "NEP_EMAR", "margin_per_lot": 10000},
}

# Minute index m: 0 = 09:15 candle ... 374 = 15:29 candle.
# "Act at minute m" = decided on the CLOSE of candle m; the live order goes out
# ~1 s after that candle closes. All stops are checked on 1-min CLOSES (as tested).

# P63 NIFTY_BTST_Option_Buy - overnight option BUYING (Sanket's BTST rules). Every session; nearest weekly
# expiry, the next one on expiry day. Decided on 1-min closes (backtest: first touch) - see strategies/btst_option_buy.py.
# Backtest Feb 2019 - Dec 2026, 1 lot: +Rs5.38L, 1,397 trades, win 42%, MDD -Rs52.6k, every year positive, but
# fading (2023-26 +Rs1.54L, 2025 +Rs6k). The SENSEX version (SEP btst150) is the same trade (weekly corr 0.77).
NIFTY_BTST_OPTION_BUY = {
    "select_minute": 5,           # 09:20 close: pick CE and PE nearest Rs62.5
    "target_premium": 62.5,
    "min_premium": 50.0,          # arm a side only if its nearest premium is within Rs50-75
    "max_premium": 75.0,
    "strike_width": 2000,         # search OTM side ATM .. ATM +/- 2000 (= CHAIN_HALF_WIDTH)
    "itm_width": 300,             # and up to 300 points the other side of ATM
    "trigger_mult": 1.5,          # buy when a 1-min close >= 1.5 x the 09:20 premium (once per side per day)
    "last_entry_minute": 370,     # 15:25 close (backtest 15:29) so the market order fills before the close
    "sl_mult": 0.5,               # stop: 1-min close <= 0.5 x entry, overnight included
    "disaster_mult": 0.35,        # intrabar safety stop + resting broker SELL SL (protects overnight if the process dies)
    "exit_minute": 9,             # next session 09:24 close (= 09:25 open)
}

# Rs60 expiry-day strangle (backtest P10, exit 15:15)
STRANGLE60 = {
    "select_minute": 4,       # 09:19 close: ATM from spot, strikes nearest Rs60
    "entry_minute": 5,        # 09:20 close: sell both legs
    "exit_minute": 360,       # 15:15 close: time exit
    "target_premium": 60.0,
    "max_premium_diff": 18.0, # skip the day if a leg's best premium is > Rs18 from 60
    "sl_mult": 2.0,           # SL when a 1-min close >= 2 x entry premium
    "disaster_mult": 3.0,     # intrabar safety stop (live only) + resting broker SL
}

# 09:20 expiry-day ATM straddle (backtest: Obsidian/NIFTY/PODCAST_STRADDLE_STRANGLE_TEST, S2)
STRADDLE0920 = {
    "entry_minute": 5,        # 09:20 close: ATM = strike nearest spot, sell CE + PE
    "exit_minute": 360,       # 15:15 close: time exit
    "strike_step": 50,
    "min_premium": 1.0,       # skip the day if a leg is below this (as the backtest)
    "sl_mult": 1.3,           # SL when a 1-min close >= 1.3 x entry premium (each leg on its own, no trail)
    "disaster_mult": 2.0,     # intrabar safety stop (live only) + resting broker SL
}

# OTM4 1-day strangle (backtest P14 OTM4_1day)
OTM4_1DAY = {
    "select_minute": 4,       # DTE1 09:19 close: ATM from spot
    "entry_minute": 5,        # 09:20 close: sell CE ATM+200 and PE ATM-200 (legs independent)
    "offset": 200,
    "exit_minute": 360,       # expiry day 15:15 close
    "sl_mult": 1.5,           # SL 50% on 1-min closes, overnight included
    "disaster_mult": 2.25,
}

# P111-B: two sessions before expiry, 09:20 sell CE/PE nearest 12 delta; stop a leg at |delta| >= 0.25 on 1-min
# closes (overnight included); expiry-day 15:20 close exits the rest.
DELTA12_DTE2 = {
    "entry_minute": 5,        # 09:20 close
    "exit_minute": 365,       # expiry day 15:20 close
    "target_delta": 0.12,
    "stop_delta": 0.25,
    "min_premium": 0.5,
    "strike_width": 2000,     # search ATM .. ATM +/- 2000 (= CHAIN_HALF_WIDTH)
    "disaster_mult": 6.0,     # intrabar safety stop (live only) + resting broker SL; the delta stop normally fires at ~2.5-3x
}

# EMA Rocket (P118 rules, P122 roll): 15-min EMA10/25 on NIFTY spot, calls only, no stop, no target
EMA_ROCKET = {
    "bar_minutes": 15,
    "fast": 10,
    "slow": 25,
    "history_days": 20,       # live warm-up: 20 sessions x 25 bars (EMA25 fully converged)
    "target_premium": 100.0,  # monthly CE nearest Rs100
    "strike_range": 2000,     # search ATM-500 .. ATM+2000
    "roll_days": 10,          # roll when <= 10 calendar days are left (P122; video: 5)
    "roll_minute": 0,         # first candle of the session
    "roll_retry_minutes": 15, # no replacement priced yet: keep holding, try again every 15 min
    "expiry_exit_minute": 360,  # held contract's expiry day, still unrolled: close at the 15:15 close
    "disaster_mult": None,    # tested without a stop; a long option can lose only its premium
}

# BTST 9 (backtest P12/P14 BTST9)
BTST9 = {
    "ref_minute": 5,          # 09:20 close: per side, strike with premium closest to Rs100
    "target_premium": 100.0,
    "fall": 0.5,              # sell when a close <= 50% of the 09:20 premium (one trade per side per day)
    "last_trigger_minute": 373,
    "sl_mult": 1.5,
    "disaster_mult": 2.25,
    "exit_minute": 5,         # next session 09:20 close
}

# ST10 (backtest P12 ST10 / P13 H0): 10-min Supertrend(10,3) on NIFTY spot, naked
ST10 = {
    "bar_minutes": 10,
    "atr_period": 10,
    "multiplier": 3.0,
    "roll_minute": 5,         # expiry day 09:20: roll a position in the expiring weekly
    "history_days": 20,       # live warm-up history for the indicator
    "enter_on_start": False,  # False: wait for the next flip after a fresh start (no open position)
    "disaster_mult": None,    # tested naked; set e.g. 3.0 for a catastrophe stop (changes the strategy)
}

# STBT "Sell Today Buy Tomorrow" (backtest P27, SELL reading): 09:15-11:15 range breakout, sell 200-ITM option against it
STBT = {
    "range_end_minute": 120,  # range = minutes 0..119 (09:15-11:14); scan from the 11:15 candle
    "last_entry_minute": 360, # 15:15 close is the last candle that can trigger
    "min_range_bars": 100,    # skip the day if the morning bars are missing
    "itm_points": 200,        # UP -> SELL PE ATM+200, DOWN -> SELL CE ATM-200
    "sl_pct": 0.005,          # spot 0.5% against the trade (1-min high/low), overnight included
    "exit_minute": 20,        # next session 09:35 close
    "max_late_minutes": 2,    # a breakout found later than this (restart/lag) is skipped
    "disaster_mult": 2.0,     # broker-resting safety stop on the option (spot SL normally fires near ~1.4-1.7x)
}

# ============================ ORDERS ============================

# Upsurge option-buying systems (backtest P44: NIFTY_DTE_EDGE_RESEARCH/code/p44_upsurge_option_buying.py)
UPSURGE_CE = {
    "bar_minutes": 3, "history_days": 10,      # indicators warmed on the previous 10 sessions of 3-min futures bars
    "st_mult": 3.0, "bb_k": 3.5, "rsi_level": 75, "wr_level": -10,
    "target_premium": 250.0, "strike_range": 1500,
    "sl_mult": 0.85, "trail_step": 0.15,       # 15% stop on 1-min option closes, trailed 15/15
    "disaster_mult": 0.70,                     # resting broker SELL stop if this process dies
    "exit_minute": 360, "max_entries": 10, "first_bar_close_minute": 2,
}
UPSURGE_PE = {
    "bar_minutes": 3, "history_days": 10,      # spot chart
    "st_mult": 4.0, "bb_k": 3.0, "rsi_level": 25, "adx_max": 30,
    "target_premium": 250.0, "strike_range": 1500,
    "sl_mult": 0.80, "trail_step": None,       # 20% stop, no trail
    "disaster_mult": 0.65,
    "exit_minute": 360, "max_entries": 10, "first_bar_close_minute": 5,   # skip the 09:15-09:17 bar
}
PRODUCT_TYPE = "CARRYFORWARD"  # NRML: no broker auto square-off; needed for overnight legs
ORDER_MAX_RETRIES = 5
# Indicator-history downloads (getCandleData) wait this long after start-up, so they do not
# collide with the login / instrument / chain calls and hit Angel's "exceeding access rate".
WARMUP_DELAY_SEC = int(os.getenv("NEP_WARMUP_DELAY_SEC", "300"))
# getCandleData (history) pacing: Angel refuses bursts ("exceeding access rate") well below its published
# 3 req/s, so history calls are spaced HISTORY_MIN_INTERVAL apart and retried with 2/4/8 s back-off.
HISTORY_MIN_INTERVAL = 1.0
HISTORY_RETRIES = 4
HISTORY_RETRY_DELAY = 2.0
# End-of-day backfill (15:31, after the close): every session of the last N that is not saved yet is
# downloaded once and saved, so the next morning's warm-up reads only files (no getCandleData).
HISTORY_BACKFILL_DAYS = 20       # spot: st10 uses 20 sessions, upsurge_pe 10
HISTORY_BACKFILL_FUT_DAYS = 10   # future: upsurge_ce uses 10 sessions
ORDER_RETRY_DELAY = 2
LIMIT_SLIPPAGE = 0.50          # Rs the limit walks toward the market on each re-price
FILL_TIMEOUT = 20              # seconds to wait for a fill (re-pricing every PENDING_TIMEOUT)
PENDING_TIMEOUT = 4
ALLOW_MARKET_EMERGENCY = True  # market orders only for emergency square-off
PLACE_BROKER_SL = True         # resting STOPLOSS_LIMIT BUY at the disaster level
SL_LIMIT_BUFFER = 2.0
PAPER_SLIPPAGE = 0.5           # DRY_RUN fill = LTP -/+ this (backtest assumption)

# ============================ RISK ============================
CAPITAL = 2_000_000
DAILY_LOSS_LIMIT = 25_000      # day P&L <= -this -> DAILY_LOSS_ACTION
DAILY_LOSS_ACTION = "BLOCK_NEW"  # "BLOCK_NEW" (keep open legs, no new entries) | "FLATTEN"
PORTFOLIO_DD_STOP = 170_000    # drawdown from equity peak -> flatten + HALT. Was 140k (Monte Carlo 95%); raised 9 Dec 2026
                               # with nifty_btst_option_buy: MC95 of NEP+BTST daily P&L is ~21% deeper than NEP alone (2.41L vs 1.99L)
MARGIN_CHECK = True
MARGIN_BUFFER = 1.10           # need available margin >= estimate x this
RECONCILE_INTERVAL = 60        # seconds between broker reconciliation runs
MANUAL_GUARD = {
    "enabled": True,
    "auto_exit": False,        # True = close positions this algo did not open (never in DRY_RUN).
                               # Turn on ONLY when no other algo trades NIFTY options on this account.
    "grace_seconds": 120,      # a mismatch must persist this long before action
}

# ============================ SCHEDULE ============================
MARKET_OPEN = (9, 15)
LAST_MINUTE = 374              # 15:29 candle
SHUTDOWN_AFTER = (15, 31)      # save state, write report, exit (restarted next morning)

HOLIDAYS = []                  # extra non-trading days (YYYY-MM-DD) on top of trading.common.market_calendar

# ============================ FILES ============================
ALGO_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = ALGO_DIR / "runtime"       # git-ignored
STATE_FILE = RUNTIME_DIR / "state.json"  # multi-day (overnight legs survive restarts)
JOURNAL_FILE = RUNTIME_DIR / "journal.csv"
BARS_DIR = RUNTIME_DIR / "bars"          # 1-min NIFTY bars per day (tick-built), reused for restarts and ST10 history
BARS_FUT_DIR = RUNTIME_DIR / "bars_fut"  # same for the NIFTY near-month future (upsurge_ce)
CHAIN_WS_RANGE = 2000                      # pre-subscribe CE/PE strikes ATM +/- this on the WebSocket (nearest 2 expiries)
HALT_FILE = RUNTIME_DIR / "HALTED"       # created by the portfolio stop; delete by hand to resume
# Shared daily loss limit with SensexEdgePortfolio (same account): each algo publishes its day P&L here and
# adds the peer's to its own before checking DAILY_LOSS_LIMIT. No peer file = NIFTY-only behaviour (unchanged).
DAY_PNL_FILE = RUNTIME_DIR / "day_pnl.json"
PEER_DAY_PNL_FILES = [ALGO_DIR.parent / "SensexEdgePortfolio" / "runtime" / "day_pnl.json"]

# ============================ MONITOR / TELEGRAM ============================
monitoring_enabled = True
telegram_enabled = True
telegram_bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
telegram_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")

# ============================ SHARED RUNTIME STATE ============================
objconn = None
sws = None
ltp = {}
orderbook = []
positions = []
kill_switch = False
