"""Strategy plug-ins. Add a module here and register it in REGISTRY (name must match config.STRATEGIES)."""
from strategies.strangle60 import Strangle60
from strategies.straddle0920 import Straddle0920
from strategies.otm4_1day import Otm4OneDay
from strategies.btst9 import Btst9
from strategies.st10 import St10
from strategies.stbt import Stbt
from strategies.upsurge import UpsurgeCE, UpsurgePE
from strategies.btst_option_buy import NiftyBtstOptionBuy
from strategies.delta12_dte2 import Delta12Dte2
from strategies.ema_rocket import EmaRocket

REGISTRY = {
    "strangle60": Strangle60,
    "straddle0920": Straddle0920,
    "otm4_1day": Otm4OneDay,
    "btst9": Btst9,
    "st10": St10,
    "stbt": Stbt,
    "upsurge_ce": UpsurgeCE,
    "upsurge_pe": UpsurgePE,
    "nifty_btst_option_buy": NiftyBtstOptionBuy,
    "delta12_dte2": Delta12Dte2,
    "ema_rocket": EmaRocket,
}
