"""
SensexEdgePortfolio entry point. Same startup contract as NiftyEdgePortfolio (it runs NEP's
engine with SEP's config and strategies). Paper unless SEP_LIVE=true.
Start it before 09:15 on each trading day; it stops after 15:31 and resumes overnight legs
from runtime/state.json.
"""
import _paths
_paths.setup()

import config  # noqa: E402
import log_setup  # noqa: E402  (NEP's) - logs go to SEP's own folder
log_setup._LOG_ROOT = str(config.LOG_DIR)
log_setup.init()

import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import warnings  # noqa: E402
from datetime import date  # noqa: E402

warnings.filterwarnings("ignore")
from trading.common.utils import write_pid_file  # noqa: E402

write_pid_file(config.ALGO_NAME)

import connectapi  # noqa: E402
import engine  # noqa: E402
import feed  # noqa: E402
import instruments  # noqa: E402
import monitor  # noqa: E402


def main():
    today = date.today()
    if not instruments.is_trading_day(today):
        print(f"[STARTUP] Not a trading day - exiting without touching the broker.")
        return 0
    print(f"[STARTUP] {config.ALGO_NAME} | SENSEX ({config.OPT_EXCH}) | DRY_RUN={config.DRY_RUN} | strategies="
          f"{[(n, c['lots']) for n, c in config.STRATEGIES.items() if c['enabled']]}")
    monitor.start()
    if instruments.load() == 0:
        print("[ERROR] [STARTUP] no SENSEX options in the scrip master (check INDEX_NAME/OPT_EXCH) - exiting")
        return 1
    config.objconn = connectapi.makeconnection()
    while config.objconn is None:
        print("[STARTUP] no broker session yet - retrying in 5s")
        time.sleep(5)
        config.objconn = connectapi.makeconnection()
    threading.Thread(target=feed.connect, daemon=True).start()
    time.sleep(3)
    ctx = engine.run()
    monitor.stop("STOPPED", ctx)
    print("[STARTUP] SHUTTING DOWN - engine finished for the day")
    return 0


if __name__ == "__main__":
    sys.exit(main())
