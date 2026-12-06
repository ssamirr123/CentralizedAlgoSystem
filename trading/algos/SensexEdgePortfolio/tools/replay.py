"""Replay SEP's live strategy code on the SENSEX 1-min data (NEP's replay engine, SEP config).
  python tools/replay.py --data "/Users/samirkuila/Trading Strategy/Obsidian/data/SENSEX_Options_&_Spot_Data" \
      --strategies strangle100_dte1 --from 2023-08-01 --out tools/out/replay_trades.csv
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _paths  # noqa: E402

_paths.setup()
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("nep_replay", _paths.NEP_DIR / "replay" / "replay.py")
_r = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_r)

if __name__ == "__main__":
    _r.main()
