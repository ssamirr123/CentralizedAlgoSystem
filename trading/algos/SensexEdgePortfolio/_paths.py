"""Import order for SEP: its own config + strategies first, then NEP's engine modules (shared code)."""
import sys
from pathlib import Path

SEP_DIR = Path(__file__).resolve().parent
NEP_DIR = SEP_DIR.parent / "NiftyEdgePortfolio"
ROOT = SEP_DIR.parents[2]


def setup():
    for p in (str(SEP_DIR), str(NEP_DIR), str(ROOT)):
        while p in sys.path:
            sys.path.remove(p)
    for p in (str(ROOT), str(NEP_DIR), str(SEP_DIR)):      # final order: SEP, NEP, ROOT
        sys.path.insert(0, p)
    import config      # noqa: F401  - SEP's config is now `config` for every shared module
    import strategies  # noqa: F401  - SEP's strategies package is now `strategies`
    assert Path(sys.modules["config"].__file__).parent == SEP_DIR
    assert Path(sys.modules["strategies"].__file__).parent.parent == SEP_DIR
