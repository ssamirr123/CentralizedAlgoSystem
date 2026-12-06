"""Strategy-wise P&L for SensexEdgePortfolio (same as NEP's pnl.py, SEP's journal)."""
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths  # noqa: E402

_paths.setup()
runpy.run_path(str(_paths.NEP_DIR / "pnl.py"), run_name="__main__")
