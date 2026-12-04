"""Ticker -> sector lookup.

Alpaca's asset API reports an asset's class (us_equity or crypto) but not its
GICS sector, so sector resolution works in this order:

  1. A user-supplied override map (your own watchlist sectors).
  2. Alpaca asset class: anything Alpaca marks "crypto" is Crypto.
  3. The built-in map below.
  4. Fallback: classify by the ticker's own measured ATR% (volatility tier).

Step 4 means an unknown ticker is never handled one-size-fits-all: a quiet
unknown stock gets tight exits and a wild one gets wide exits.
"""

from typing import Dict, Optional, Tuple

from .config import ExitConfig, SectorProfile

# Built-in sector map. Extend or override it with your own dict.
BUILTIN_SECTOR_MAP: Dict[str, str] = {}


def _add(sector: str, tickers: str) -> None:
    for t in tickers.split():
        BUILTIN_SECTOR_MAP[t] = sector


_add("Consumer Staples", "COST WMT PG KO PEP PM MO MDLZ CL KMB GIS KR TGT DG DLTR "
                         "HSY KHC SYY STZ KDP EL CHD CLX MNST")
_add("Tech", "AAPL MSFT NVDA AMD INTC AVGO QCOM TXN MU ORCL CRM ADBE CSCO IBM NOW "
             "INTU AMAT LRCX KLAC SNPS CDNS PANW CRWD ZS FTNT NET DDOG SNOW PLTR "
             "MDB SHOP SQ XYZ PYPL UBER ABNB ARM SMCI DELL HPE ANET MRVL ON TSM "
             "ASML SOUN AI IONQ RGTI QBTS PATH U TWLO OKTA APP")
_add("Communication", "GOOGL GOOG META NFLX DIS CMCSA T VZ TMUS SPOT RBLX SNAP PINS")
_add("Consumer Discretionary", "AMZN TSLA HD LOW NKE SBUX MCD BKNG CMG LULU RIVN LCID "
                               "F GM NIO XPEV LI DKNG CVNA")
_add("Energy", "XOM CVX COP OXY EOG SLB HAL DVN MPC PSX VLO FANG APA MRO KMI WMB OKE "
               "LEU CCJ UEC UUUU NXE DNN SMR OKLO NNE BWXT VST CEG TLN FSLR ENPH "
               "SEDG RUN PLUG BE")
_add("Mining", "NEM GOLD AEM KGC FNV WPM RGLD AU HMY FCX SCCO TECK RIO BHP VALE MP "
               "ALB LAC SQM PAAS AG HL CDE EXK FSM MAG USAS CLF X AA")
_add("Biotech", "MRNA BNTX VRTX REGN BIIB GILD AMGN ILMN CRSP NTLA BEAM EDIT SRPT "
                "ALNY INCY EXEL IONS NBIX UTHR BMRN RARE VKTX HIMS RXRX")
_add("Healthcare", "UNH JNJ LLY PFE MRK ABBV TMO ABT DHR BMY CVS CI HUM ISRG SYK MDT "
                   "BSX ZTS ELV HCA")
_add("Financials", "JPM BAC WFC C GS MS SCHW BLK AXP V MA COF USB PNC TFC SOFI HOOD "
                   "AFRM UPST BRK.B")
_add("Industrials", "CAT DE BA GE HON UPS FDX LMT RTX NOC GD MMM EMR ETN UNP CSX NSC "
                    "RKLB ASTS JOBY ACHR")
_add("Utilities", "NEE DUK SO D AEP EXC SRE XEL ED PEG")
_add("Real Estate", "PLD AMT CCI EQIX PSA O SPG WELL DLR")
_add("Crypto", "COIN MSTR MARA RIOT CLSK HUT BITF CIFR WULF IREN BTBT GLXY")
_add("Index ETF", "SPY QQQ IWM DIA VOO VTI RSP XLK XLE XLF XLV XLP XLY XLI XLU XLB "
                  "XLC XLRE GLD SLV TLT")


def is_crypto_symbol(symbol: str) -> bool:
    """Alpaca crypto pairs are written with a slash, e.g. BTC/USD."""
    return "/" in symbol


def resolve_sector(
    symbol: str,
    atr_pct: float,
    config: ExitConfig,
    overrides: Optional[Dict[str, str]] = None,
    asset_class: Optional[str] = None,
) -> Tuple[str, SectorProfile, str]:
    """Return (sector name, profile, source) for a ticker.

    source is one of: override, alpaca_class, builtin, volatility_tier.
    """
    sym = symbol.upper()
    profiles = config.sector_profiles

    if overrides:
        name = overrides.get(sym) or overrides.get(symbol)
        if name and name in profiles:
            return name, profiles[name], "override"

    if (asset_class or "").lower() == "crypto" or is_crypto_symbol(sym):
        if "Crypto" in profiles:
            return "Crypto", profiles["Crypto"], "alpaca_class"

    name = BUILTIN_SECTOR_MAP.get(sym)
    if name and name in profiles:
        return name, profiles[name], "builtin"

    for upper, tier_name, profile in config.volatility_tiers:
        if atr_pct <= upper:
            return tier_name, profile, "volatility_tier"
    # Tiers always end with +inf, but stay safe if a user removes it.
    tier_name, profile = config.volatility_tiers[-1][1], config.volatility_tiers[-1][2]
    return tier_name, profile, "volatility_tier"
