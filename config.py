# ─── Capital ───────────────────────────────────────────────────────────────────
TOTAL_CAPITAL    = 2_500_000   # ₹25,00,000  — 25 lakhs
EQUITY_CAPITAL   = 2_000_000   # ₹20,00,000  — 20 lakhs
OPTIONS_CAPITAL  =   500_000   # ₹ 5,00,000  —  5 lakhs

# ─── Equity watchlist ──────────────────────────────────────────────────────────
EQUITY_TICKERS = [
    "RELIANCE.NS",
    "TCS.NS",
    "HDFCBANK.NS",
    "INFY.NS",
    "TATAMOTORS.NS",
    "SBIN.NS",
    "ADANIENT.NS",
    "WIPRO.NS",
    "NEULANDLAB.NS",
    "GODFRYPHLP.NS",
]

# ─── BANK NIFTY ────────────────────────────────────────────────────────────────
BANKNIFTY_TICKER  = "^NSEBANK"
BANKNIFTY_LOT_SIZE = 15          # simplified lot size for demo

# ─── MA crossover strategy ─────────────────────────────────────────────────────
SHORT_MA         = 5
LONG_MA          = 13
VOLUME_MA_PERIOD = 20

# ─── RSI fallback signal thresholds (equity) ───────────────────────────────────
RSI_EQUITY_OVERSOLD  = 40   # fallback BUY  when RSI < this
RSI_EQUITY_OVERBOUGHT = 60  # fallback SELL when RSI > this
RSI_FALLBACK_MINUTES = 15   # use fallback if no MA signal in this many minutes

# ─── Force-trade interval ──────────────────────────────────────────────────────
FORCE_TRADE_MINUTES  = 2    # if no position opened yet, force entry after this

# ─── Simulation mode ───────────────────────────────────────────────────────────
SIM_DRIFT_PCT        = 0.001  # ±0.1% random walk per refresh when market closed

# ─── Equity risk parameters ────────────────────────────────────────────────────
EQUITY_SL_PCT          = 0.02   # 2%  stop-loss
EQUITY_TP_PCT          = 0.04   # 4%  take-profit
EQUITY_MAX_HOLD_MINUTES = 30
MAX_EQUITY_POSITIONS   = 3
MAX_EQUITY_POSITION_PCT = 0.20   # 20% of equity capital per stock

# ─── Options risk parameters ───────────────────────────────────────────────────
OPTIONS_SL_PCT          = 0.40   # 40% drop in premium  → stop-loss
OPTIONS_TP_PCT          = 0.80   # 80% gain in premium  → take-profit
OPTIONS_MAX_HOLD_MINUTES = 3
MAX_OPTIONS_POSITIONS   = 2

# ─── Portfolio-level limits ────────────────────────────────────────────────────
MAX_TOTAL_EXPOSURE_PCT  = 0.40   # 40% of total capital in open positions
DAILY_LOSS_LIMIT_PCT    = 0.05   # 5%  daily loss → halt trading

# ─── Options pricing ───────────────────────────────────────────────────────────
DEFAULT_IV          = 0.15       # 15% implied volatility
IV_MIN              = 0.10
IV_MAX              = 0.30
RISK_FREE_RATE      = 0.065      # 6.5% risk-free rate (India)

# ─── RSI thresholds ────────────────────────────────────────────────────────────
RSI_PERIOD          = 14
RSI_CALL_THRESHOLD  = 55
RSI_PUT_THRESHOLD   = 45

# ─── Averaging down ────────────────────────────────────────────────────────────
AVG_DOWN_LOSS_MIN   = 1.0    # % loss floor before averaging down
AVG_DOWN_LOSS_MAX   = 3.0    # % loss ceiling — don't avg into disaster
AVG_DOWN_RSI_MAX    = 45     # RSI must be below this to avg down
AVG_DOWN_SIZE_RATIO = 0.50   # buy 50% of original qty

# ─── Options bid-ask spread ─────────────────────────────────────────────────────
OPT_SPREAD_PCT      = 0.003  # 0.3% each side (buy at ask, sell at bid)

# ─── IV dynamics ───────────────────────────────────────────────────────────────
IV_JITTER_MIN       = 0.005  # minimum random IV jitter per refresh
IV_JITTER_MAX       = 0.015  # maximum random IV jitter per refresh
IV_SPIKE_THRESHOLD  = 0.003  # BNF move % that triggers an IV spike
IV_SPIKE_MIN        = 0.02   # spike adds at least 2%
IV_SPIKE_MAX        = 0.04   # spike adds at most 4%
IV_FLOOR            = 0.08   # hard floor for effective IV
IV_CEIL             = 0.35   # hard ceiling for effective IV
IV_SPIKE_DECAY      = 3      # refreshes to decay spike back to normal

# ─── Execution ─────────────────────────────────────────────────────────────────
SLIPPAGE_PCT        = 0.0005     # 0.05% slippage on every entry & exit
REFRESH_SECONDS     = 5

# ─── Database ──────────────────────────────────────────────────────────────────
DB_PATH             = "trading_data.db"
DB_SAVE_INTERVAL_S  = 30    # auto-save portfolio every 30 seconds
DB_ANALYTICS_INTERVAL_S = 300  # snapshot to analytics every 5 minutes
