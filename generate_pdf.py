"""Generate project summary PDF for the India Paper Trading Simulator."""

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.units import cm
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    HRFlowable, KeepTogether,
)
from reportlab.platypus import PageBreak
from datetime import datetime

OUTPUT = "India_Paper_Trading_Simulator_Summary.pdf"

# ─── Colour palette ────────────────────────────────────────────────────────────
C_BG       = HexColor("#0e1117")   # dark background (used in section headers)
C_ACCENT   = HexColor("#00c853")   # green accent
C_BLUE     = HexColor("#42a5f5")   # blue accent
C_ORANGE   = HexColor("#ff9800")   # orange
C_RED      = HexColor("#ff5252")   # red
C_GOLD     = HexColor("#ffd600")   # gold / highlight
C_HEADER   = HexColor("#1a1a2e")   # card header bg
C_ROW_ALT  = HexColor("#f0f4ff")   # alternating table row
C_DARK_TXT = HexColor("#1a1a2e")
W          = A4[0] - 3 * cm        # usable width

# ─── Styles ────────────────────────────────────────────────────────────────────
base = getSampleStyleSheet()

def S(name, **kw):
    return ParagraphStyle(name, parent=base["Normal"], **kw)

TITLE    = S("TITLE",   fontSize=26, textColor=C_ACCENT, spaceAfter=4,
             fontName="Helvetica-Bold", alignment=TA_CENTER, leading=32)
SUBTITLE = S("SUBTITLE",fontSize=13, textColor=C_DARK_TXT, spaceAfter=2,
             fontName="Helvetica", alignment=TA_CENTER)
DATE_ST  = S("DATE",    fontSize=10, textColor=HexColor("#555555"),
             fontName="Helvetica-Oblique", alignment=TA_CENTER, spaceAfter=20)

SEC_HEAD = S("SH", fontSize=14, textColor=white, fontName="Helvetica-Bold",
             backColor=C_BG, borderPadding=(6, 10, 6, 10),
             spaceBefore=18, spaceAfter=6, leading=20)
SUB_HEAD = S("SUB", fontSize=11, textColor=C_DARK_TXT, fontName="Helvetica-Bold",
             spaceBefore=10, spaceAfter=4, leading=15)
BODY     = S("BODY", fontSize=9.5, textColor=C_DARK_TXT, fontName="Helvetica",
             alignment=TA_JUSTIFY, leading=15, spaceAfter=4)
BULLET   = S("BULLET", fontSize=9.5, textColor=C_DARK_TXT, fontName="Helvetica",
             leftIndent=14, bulletIndent=4, leading=15, spaceAfter=2)
CODE     = S("CODE", fontSize=8.5, textColor=HexColor("#1a237e"),
             fontName="Courier", backColor=HexColor("#e8eaf6"),
             borderPadding=(3, 6, 3, 6), leading=13, spaceAfter=4)
CAPTION  = S("CAP", fontSize=8, textColor=HexColor("#777777"),
             fontName="Helvetica-Oblique", alignment=TA_CENTER, spaceAfter=6)
LABEL    = S("LBL", fontSize=8.5, textColor=white, fontName="Helvetica-Bold",
             backColor=C_ACCENT, borderPadding=(2, 6, 2, 6))

def hr():
    return HRFlowable(width="100%", thickness=0.5, color=HexColor("#cccccc"),
                      spaceAfter=6, spaceBefore=2)

def section(title):
    return Paragraph(f"  {title}", SEC_HEAD)

def sub(title):
    return Paragraph(title, SUB_HEAD)

def body(text):
    return Paragraph(text, BODY)

def bullet(text):
    return Paragraph(f"\u2022  {text}", BULLET)

def code(text):
    return Paragraph(text, CODE)

def sp(h=6):
    return Spacer(1, h)


def kv_table(rows, col_widths=None):
    """Two-column key-value table with alternating rows."""
    if col_widths is None:
        col_widths = [5.5 * cm, W - 5.5 * cm]
    data = []
    for i, (k, v) in enumerate(rows):
        data.append([
            Paragraph(f"<b>{k}</b>", S("TK", fontSize=9, fontName="Helvetica-Bold",
                                        textColor=C_DARK_TXT)),
            Paragraph(v, S("TV", fontSize=9, fontName="Helvetica",
                           textColor=C_DARK_TXT, leading=13)),
        ])
    style = TableStyle([
        ("BACKGROUND",  (0, 0), (-1, 0),  HexColor("#e3f2fd")),
        ("VALIGN",      (0, 0), (-1, -1), "TOP"),
        ("GRID",        (0, 0), (-1, -1), 0.3, HexColor("#cccccc")),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING",(0, 0), (-1, -1), 8),
        ("TOPPADDING",  (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING",(0,0), (-1, -1), 5),
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [white, C_ROW_ALT]),
    ])
    return Table(data, colWidths=col_widths, style=style, hAlign="LEFT",
                 repeatRows=0)


def full_table(headers, rows, col_widths=None):
    if col_widths is None:
        col_widths = [W / len(headers)] * len(headers)
    hdr_style = S("TH", fontSize=9, fontName="Helvetica-Bold",
                  textColor=white)
    cell_style = S("TC", fontSize=8.5, fontName="Helvetica",
                   textColor=C_DARK_TXT, leading=12)
    data = [[Paragraph(h, hdr_style) for h in headers]]
    for row in rows:
        data.append([Paragraph(str(c), cell_style) for c in row])
    style = TableStyle([
        ("BACKGROUND",   (0, 0), (-1, 0),  C_HEADER),
        ("ROWBACKGROUNDS",(0,1), (-1,-1),  [white, C_ROW_ALT]),
        ("GRID",         (0, 0), (-1, -1), 0.3, HexColor("#cccccc")),
        ("VALIGN",       (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING",  (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING",   (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 5),
    ])
    return Table(data, colWidths=col_widths, style=style, hAlign="LEFT",
                 repeatRows=1)


# ══════════════════════════════════════════════════════════════════════════════
# CONTENT
# ══════════════════════════════════════════════════════════════════════════════

story = []

# ─── Cover ────────────────────────────────────────────────────────────────────
story += [
    sp(30),
    Paragraph("India Paper Trading Simulator", TITLE),
    Paragraph("Technical Architecture & Strategy Summary", SUBTITLE),
    Paragraph(f"Generated: {datetime.now().strftime('%d %B %Y, %H:%M')}", DATE_ST),
    hr(),
    sp(10),
    body(
        "This document provides a comprehensive technical overview of the India Paper Trading Simulator "
        "— a real-time Streamlit dashboard that simulates equity and Bank Nifty options trading using "
        "live NSE market data, algorithmic signal generation, and Black-Scholes options pricing. "
        "Starting capital is <b>₹25,00,000</b> (₹20L equity + ₹5L options). "
        "All trades are simulated; no real money is involved."
    ),
    sp(6),
]

# Overview table
story.append(full_table(
    ["Component", "Technology / Detail"],
    [
        ["Language",         "Python 3.11+"],
        ["UI Framework",     "Streamlit with streamlit-autorefresh (5-second cycle)"],
        ["Market Data",      "yfinance — NSE real-time 1-minute OHLCV bars"],
        ["Options Pricing",  "Black-Scholes-Merton model (scipy.stats)"],
        ["Charts",           "Plotly (candlestick, line, bar, pie, scatter)"],
        ["Persistence",      "SQLite via Python sqlite3 standard library"],
        ["Risk Model",       "Stop-loss / Take-profit / Daily loss limit / Exposure cap"],
        ["Simulation Mode",  "Synthetic ±0.1% random-walk bars when market is closed"],
    ],
    col_widths=[4.5 * cm, W - 4.5 * cm],
))

story += [sp(14), PageBreak()]


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — DATA FETCHING
# ══════════════════════════════════════════════════════════════════════════════
story += [
    section("1.  Data Fetching — Sources, Refresh Rate & Effectiveness"),
    sp(4),
    sub("1.1  What Data Is Fetched"),
    body(
        "The simulator fetches <b>1-minute OHLCV (Open, High, Low, Close, Volume)</b> bars "
        "for 11 instruments — 10 NSE equity tickers and the Bank Nifty index — using the "
        "<b>yfinance</b> library. A 5-day lookback window provides enough history to compute "
        "technical indicators without overloading the free API."
    ),
    sp(4),
    full_table(
        ["Instrument", "Yahoo Finance Ticker", "Purpose"],
        [
            ["Reliance Industries", "RELIANCE.NS", "Equity watchlist / algo trading"],
            ["TCS",                 "TCS.NS",       "Equity watchlist / algo trading"],
            ["HDFC Bank",           "HDFCBANK.NS",  "Equity watchlist / algo trading"],
            ["Infosys",             "INFY.NS",      "Equity watchlist / algo trading"],
            ["Tata Motors",         "TATAMOTORS.NS","Equity watchlist / algo trading"],
            ["SBI",                 "SBIN.NS",      "Equity watchlist / algo trading"],
            ["Adani Enterprises",   "ADANIENT.NS",  "Equity watchlist / algo trading"],
            ["Wipro",               "WIPRO.NS",     "Equity watchlist / algo trading"],
            ["Neuland Labs",        "NEULANDLAB.NS","Equity watchlist / algo trading"],
            ["Godfrey Phillips",    "GODFRYPHLP.NS","Equity watchlist / algo trading"],
            ["Bank Nifty Index",    "^NSEBANK",     "Options signal generation + pricing"],
        ],
        col_widths=[4.5*cm, 4.5*cm, W-9*cm],
    ),
    sp(10),
    sub("1.2  Refresh Mechanism"),
    body(
        "The app uses <b>streamlit-autorefresh</b> to trigger a full page rerun every "
        "<b>5 seconds</b>. On each rerun, <code>@st.cache_data(ttl=5)</code> caches the "
        "yfinance download for 5 seconds so that rapid re-renders within the same second "
        "do not fire redundant HTTP requests. Each cache miss triggers a fresh bulk download."
    ),
    sp(4),
    code(
        "fetch_equity_data()   → yf.download(all_tickers, period='5d', interval='1m',  "
        "group_by='ticker')  [cached 5 s]\n"
        "fetch_banknifty_data() → yf.download('^NSEBANK', period='5d', interval='1m') "
        "[cached 5 s]"
    ),
    sp(4),
    kv_table([
        ("Refresh interval",   "5 seconds (autorefresh + cache TTL)"),
        ("Lookback window",    "5 calendar days of 1-minute bars (~375 bars/session)"),
        ("Bulk download",      "All 10 equity tickers downloaded in one HTTP call; "
                               "MultiIndex DataFrame split per ticker"),
        ("Fallback",           "If bulk download produces empty data for a ticker, "
                               "an individual yf.download() call is made for that ticker"),
        ("Staleness check",    "is_data_stale() — data older than 5 minutes triggers "
                               "Simulation Mode"),
        ("Market hours check", "is_market_open() — compares current IST time against "
                               "09:15–15:30 Mon–Fri using pytz Asia/Kolkata timezone"),
    ]),
    sp(10),
    sub("1.3  Simulation Mode (Market Closed / Stale Data)"),
    body(
        "When the NSE is closed (evenings, weekends, holidays) or data becomes stale, "
        "the simulator switches to <b>Simulation Mode</b>. A synthetic bar is appended "
        "to every DataFrame each refresh: the close price is randomly walked by "
        "<b>±0.1%</b> (SIM_DRIFT_PCT), with randomised Open, High, Low, and Volume. "
        "Indicators are then re-computed on the extended DataFrame. This keeps the "
        "algorithm generating live signals even outside market hours — ideal for demos."
    ),
    sp(4),
    code(
        "new_close = prev_close × (1 + random.uniform(-0.001, +0.001))\n"
        "new_bar   = OHLCV row appended to DataFrame\n"
        "Indicators re-run on extended DataFrame → MA / RSI / signal columns updated"
    ),
    sp(10),
    sub("1.4  Effectiveness Assessment"),
    kv_table([
        ("Live data quality",  "yfinance 1-minute data is reliable during NSE hours for "
                               "liquid large-caps. Volume data can be delayed by 1–2 "
                               "minutes on the free tier — this is why the volume filter "
                               "was removed from signal generation."),
        ("Latency",            "Typical round-trip for bulk download is 0.5–2 seconds. "
                               "Combined with Streamlit re-render, effective latency per "
                               "refresh is ~2–4 seconds — acceptable for 1-minute bar "
                               "strategies."),
        ("Gap risk",           "The 5-second refresh means at most ~5 s of data can be "
                               "missed between bar closes. For 1-minute bars this is "
                               "negligible."),
        ("Free-tier limits",   "yfinance's free API has no SLA. Extended or holiday "
                               "sessions, index re-compositions, and ticker renames can "
                               "silently return empty DataFrames — handled by the "
                               "individual fallback download."),
        ("Simulation quality", "Simulation mode is statistically neutral (zero drift on "
                               "average) and suitable for testing strategy logic, but "
                               "does not model real intraday microstructure."),
    ]),
    sp(6),
    PageBreak(),
]


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — CHARTS & INDICATORS
# ══════════════════════════════════════════════════════════════════════════════
story += [
    section("2.  Charts & Technical Indicators"),
    sp(4),
    sub("2.1  Chart Types Used"),
    full_table(
        ["Chart", "Library", "Where Used", "Description"],
        [
            ["Candlestick",       "Plotly",
             "Equity tab (main + mini cards)",
             "OHLC price bars — green = up candle, red = down candle. "
             "Shows price action at a glance."],
            ["Line Chart",        "Plotly",
             "Bank Nifty tab, Equity curve",
             "Continuous close-price line for BNF index and portfolio value over time."],
            ["Volume Bar",        "Plotly",
             "Equity main chart (subplot)",
             "Colour-coded volume bars matching the candle direction."],
            ["RSI Line",          "Plotly",
             "Bank Nifty tab (subplot)",
             "14-period RSI oscillator with threshold lines at 55 and 45."],
            ["Donut Pie",         "Plotly",
             "Analytics tab",
             "Capital allocation split: Equity positions / Options positions / Cash."],
            ["Area Curve",        "Plotly",
             "Analytics tab (×2)",
             "Session portfolio equity curve and historical DB-snapshot curve."],
            ["Mini Candlestick",  "Plotly",
             "Each open position card",
             "Compact 30-bar chart with entry, SL, and TP levels overlaid."],
        ],
        col_widths=[2.8*cm, 1.8*cm, 3.8*cm, W-8.4*cm],
    ),
    sp(10),
    sub("2.2  Technical Indicators — Computation & Meaning"),
    sp(4),
]

# MA table
story += [
    Paragraph("<b>Moving Averages (MA5 and MA13)</b>", SUB_HEAD),
    body(
        "Both MAs are simple arithmetic means of the closing price over the last N bars. "
        "They smooth out noise and reveal the short-term and medium-term trend direction."
    ),
    kv_table([
        ("MA5  (fast)",   "5-period simple moving average of Close. Reacts quickly to "
                          "price changes; shown in orange on charts. Nicknamed 'MA9' "
                          "in chart column names for legacy compatibility."),
        ("MA13 (slow)",   "13-period simple moving average of Close. Slower to react; "
                          "acts as trend anchor. Shown in blue. Nicknamed 'MA21' "
                          "internally."),
        ("Crossover up",  "MA5 crosses above MA13 → bullish momentum. Generates a BUY "
                          "signal marker (green triangle below bar)."),
        ("Crossover down","MA5 crosses below MA13 → bearish momentum. Generates a SELL "
                          "signal marker (red triangle above bar)."),
        ("Displayed as",  "Orange (MA5) and blue (MA13) lines overlaid on the "
                          "candlestick chart. Also plotted as dotted lines in every "
                          "30-bar mini position card."),
    ]),
    sp(8),
    Paragraph("<b>RSI — Relative Strength Index (14-period)</b>", SUB_HEAD),
    body(
        "RSI measures the speed and magnitude of recent price changes on a 0–100 scale. "
        "It is computed using an exponential weighted moving average (EWM) of gains and "
        "losses over the last 14 bars, matching the Wilder convention."
    ),
    code(
        "delta  = close.diff()\n"
        "gain   = delta.clip(lower=0).ewm(com=13, adjust=False).mean()\n"
        "loss   = (-delta).clip(lower=0).ewm(com=13, adjust=False).mean()\n"
        "RS     = gain / loss\n"
        "RSI    = 100 - (100 / (1 + RS))"
    ),
    kv_table([
        ("RSI > 55",  "Overbought / strong upward momentum → options algo buys a CALL"),
        ("RSI < 45",  "Oversold / strong downward momentum → options algo buys a PUT"),
        ("RSI < 40",  "Equity RSI fallback: if no MA crossover, buy equity on oversold"),
        ("RSI > 60",  "Equity RSI fallback: sell / avoid entry on overbought"),
        ("RSI < 45",  "Averaging-down condition: algo adds to losing equity positions "
                      "only when RSI signals the stock may still recover"),
        ("Chart",     "RSI plotted as orange line in the Bank Nifty chart's lower "
                      "subplot. Threshold lines at 55 (green dashed) and 45 (red dashed) "
                      "show entry zones visually."),
    ]),
    sp(8),
    Paragraph("<b>Volume MA20</b>", SUB_HEAD),
    body(
        "20-period simple moving average of bar volume. Displayed in the manual trade "
        "panel as a reference statistic. It was previously used as a volume-confirmation "
        "filter but was removed from signal logic because yfinance free-tier volume data "
        "is often delayed or zero during intraday for NSE stocks."
    ),
    sp(8),
    Paragraph("<b>Signal Column</b>", SUB_HEAD),
    body(
        "A categorical column ('buy', 'sell', 'hold') derived from MA crossover logic "
        "and RSI fallback, stored in the DataFrame after indicators are computed. "
        "The chart renders green upward triangles on 'buy' bars and red downward "
        "triangles on 'sell' bars."
    ),
    sp(8),
    Paragraph("<b>Position Level Lines</b>", SUB_HEAD),
    body(
        "Three horizontal reference lines are overlaid on every chart where an open "
        "position exists in that ticker:"
    ),
    bullet("<b>Green dotted</b> — Average Entry Price (adjusts after averaging-down)"),
    bullet("<b>Red dashed</b>  — Stop-Loss level in ₹"),
    bullet("<b>Teal dashed</b> — Take-Profit level in ₹"),
    sp(6),
    PageBreak(),
]


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 3 — TRADE EXECUTION LOGIC
# ══════════════════════════════════════════════════════════════════════════════
story += [
    section("3.  Trade Execution Logic"),
    sp(4),
    sub("3.1  Equity Trade Logic"),
    body(
        "All equity trades are long-only. The algorithm scans every ticker in the watchlist "
        "on each 5-second refresh and applies the following decision tree:"
    ),
    sp(6),
]

story.append(full_table(
    ["Step", "Condition / Check", "Action"],
    [
        ["1. Guard checks",
         "trading_halted = True  OR  algo_running = False",
         "Skip all entries and exits immediately"],
        ["2. Entry — MA signal",
         "df['signal'].iloc[-1] == 'buy'  AND  ticker not already held  "
         "AND  positions < 3  AND  bar not already processed",
         "BUY at market + 0.05% slippage. Position sized at 20% of equity cash "
         "(auto) or user-specified qty (manual)."],
        ["3. Entry — RSI fallback",
         "No MA buy signal in this bar; RSI < 40 (oversold)",
         "Treated as implicit buy signal via fallback logic in _add_indicators()"],
        ["4. Exit — MA signal",
         "df['signal'].iloc[-1] == 'sell'  AND  holding the ticker",
         "SELL full position at market − 0.05% slippage"],
        ["5. Exit — Stop-Loss",
         "current_price ≤ position['stop_loss']  (entry × 0.98)",
         "SELL full position; logs reason='stop_loss'"],
        ["6. Exit — Take-Profit",
         "current_price ≥ position['take_profit']  (entry × 1.04)",
         "SELL full position; logs reason='take_profit'"],
        ["7. Exit — Time Limit",
         "Position held ≥ 30 minutes",
         "SELL full position; logs reason='time_limit'"],
        ["8. Avg-Down",
         "1% ≤ loss ≤ 3%  AND  RSI < 45  AND  avg_down_done = False",
         "Buy 50% of original quantity at market. Recalculate weighted average "
         "entry price, reset SL/TP to new avg. Set avg_down_done = True."],
        ["9. Force Trade",
         "No equity position ever opened  AND  app running ≥ 2 minutes",
         "Pick ticker with most extreme RSI; force buy entry regardless of "
         "MA signal to guarantee activity"],
    ],
    col_widths=[2.2*cm, 7.5*cm, W-9.7*cm],
))

story += [
    sp(10),
    sub("3.2  Equity Position Sizing & Cost Model"),
    kv_table([
        ("Algo position size", "min(20% of equity_cash, available_cash) ÷ entry_price "
                               "= number of shares (integer floor)"),
        ("Manual position size","User specifies quantity directly; bypasses 20% cap. "
                                "Only hard limit is available cash balance."),
        ("Entry price",        "market_close × (1 + 0.0005) — buys at a 0.05% premium "
                               "to simulate market-order slippage"),
        ("Exit price",         "market_close × (1 − 0.0005) — receives 0.05% less to "
                               "simulate market-order slippage"),
        ("P&L calculation",    "(exit_price − avg_entry_price) × quantity"),
        ("Cash accounting",    "equity_cash reduced on buy, restored on sell + profit/loss"),
    ]),
    sp(10),
    sub("3.3  Bank Nifty Options Trade Logic"),
    body(
        "Options positions are taken on Bank Nifty (lot size = 15 units) using a pure "
        "directional (buy-only) strategy. Puts and Calls are purchased at-the-money "
        "(ATM) rounded to the nearest ₹100 strike. The algorithm applies the following "
        "priority hierarchy every refresh:"
    ),
    sp(6),
]

story.append(full_table(
    ["Priority", "Condition", "Signal", "Reason Logged"],
    [
        ["1 — RSI Bull",    "BNF RSI > 55",
         "BUY CALL",       "RSI {value} > 55 (call threshold)"],
        ["1 — RSI Bear",    "BNF RSI < 45",
         "BUY PUT",        "RSI {value} < 45 (put threshold)"],
        ["2 — Momentum Up", "45 ≤ RSI ≤ 55  AND  3-candle price change > +0.1%",
         "BUY CALL",       "RSI neutral, 3-candle momentum +X.XX%"],
        ["2 — Momentum Dn", "45 ≤ RSI ≤ 55  AND  3-candle price change < −0.1%",
         "BUY PUT",        "RSI neutral, 3-candle momentum −X.XX%"],
        ["3 — Force Entry", "No options trade in first 60 s since app start",
         "CALL if RSI≥50 else PUT",
         "force-entry after Xs — RSI Y → {signal}"],
        ["Exit — SL",       "current_premium ≤ entry_premium × 0.60  (−40%)",
         "CLOSE position",  "stop_loss"],
        ["Exit — TP",       "current_premium ≥ entry_premium × 1.80  (+80%)",
         "CLOSE position",  "take_profit"],
        ["Exit — Time",     "Position held ≥ 3 minutes",
         "CLOSE position",  "time_limit"],
    ],
    col_widths=[2.5*cm, 5.5*cm, 2.5*cm, W-10.5*cm],
))

story += [
    sp(10),
    sub("3.4  Options Pricing Model — Black-Scholes-Merton"),
    body(
        "Every option premium is computed in real-time using the <b>Black-Scholes-Merton "
        "(BSM)</b> closed-form model. BSM assumes the underlying follows geometric Brownian "
        "motion with constant volatility. The model takes five inputs and returns a "
        "theoretical fair-value premium:"
    ),
    code(
        "S  = current BNF spot price\n"
        "K  = strike price (ATM, rounded to ₹100)\n"
        "T  = time to expiry in years  (next Thursday weekly expiry)\n"
        "r  = 6.5%  risk-free rate (Indian T-bill)\n"
        "σ  = effective implied volatility (user slider + IV jitter + IV spike)\n\n"
        "d1 = [ln(S/K) + (r + σ²/2)·T] / (σ·√T)\n"
        "d2 = d1 − σ·√T\n"
        "Call = S·N(d1) − K·e^(−r·T)·N(d2)\n"
        "Put  = K·e^(−r·T)·N(−d2) − S·N(−d1)\n"
        "Premium clipped to minimum ₹0.01"
    ),
    sp(6),
    Paragraph("<b>Implied Volatility (IV) Dynamics</b>", SUB_HEAD),
    kv_table([
        ("Base IV",       "Set by user via slider: 10%–30% (default 15%)"),
        ("IV Jitter",     "Each minute a random ±0.5–1.5% noise is added, seeded by "
                          "current minute timestamp so it is stable within a minute "
                          "but changes each minute. Models organic IV fluctuation."),
        ("IV Spike",      "When BNF moves more than 0.3% in a single refresh, an IV "
                          "spike of +2–4% is triggered. The spike decays linearly "
                          "over 3 refreshes (IV_SPIKE_DECAY). Models panic/event "
                          "driven vol expansion."),
        ("Effective IV",  "effective_iv = clip(base_iv + jitter + spike_bump, 8%, 35%). "
                          "Hard floor 8%, hard ceiling 35%. Displayed in footer and "
                          "Options tab metrics."),
    ]),
    sp(6),
    Paragraph("<b>Options Greeks (displayed in manual trade panel)</b>", SUB_HEAD),
    full_table(
        ["Greek", "Formula (BSM)", "What It Tells You"],
        [
            ["Delta (Δ)", "∂V/∂S  =  N(d1) for calls, N(d1)−1 for puts",
             "How much the option price moves per ₹1 move in BNF. "
             "ATM call ≈ 0.50, deep OTM ≈ 0.05."],
            ["Gamma (Γ)", "N'(d1) / (S·σ·√T)",
             "Rate of change of Delta. High near expiry and ATM — "
             "means Delta accelerates quickly with price moves."],
            ["Theta (θ)", "−[S·N'(d1)·σ] / (2√T) − r·K·e^(−rT)·N(d2)",
             "Daily time decay in ₹ per day. Negative for buyers — "
             "the option loses value as expiry approaches. "
             "Displayed at 3× on expiry day to reflect accelerated decay."],
            ["Vega (ν)",  "S·N'(d1)·√T",
             "Sensitivity to IV per 1% change. Positive for buyers — "
             "rising IV increases the option value."],
        ],
        col_widths=[1.8*cm, 5.5*cm, W-7.3*cm],
    ),
    sp(6),
    Paragraph("<b>Bid-Ask Spread Model</b>", SUB_HEAD),
    kv_table([
        ("Buy at Ask",    "entry_premium = BSM_mid × 1.003  (pay 0.3% above fair value)"),
        ("Sell at Bid",   "exit_premium  = BSM_mid × 0.997  (receive 0.3% below fair value)"),
        ("Round-trip cost","0.6% of premium per trade — realistic for liquid weekly options"),
        ("Lot cost",      "premium × lots × 15 (lot size) deducted from options_cash"),
    ]),
    sp(6),
    PageBreak(),
]


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 4 — RISK & PROFIT MANAGEMENT
# ══════════════════════════════════════════════════════════════════════════════
story += [
    section("4.  Risk Management & Profit Calculation"),
    sp(4),
    sub("4.1  Position-Level Risk Controls"),
    full_table(
        ["Control", "Equity", "Options (Bank Nifty)"],
        [
            ["Stop-Loss",
             "entry_price × 0.98  (−2%)\nUpdated if avg-down triggered",
             "entry_premium × 0.60  (−40% of premium paid)"],
            ["Take-Profit",
             "entry_price × 1.04  (+4%)\nUpdated if avg-down triggered",
             "entry_premium × 1.80  (+80% of premium paid)"],
            ["Time Limit",
             "30 minutes maximum hold",
             "3 minutes maximum hold"],
            ["Slippage",
             "±0.05% on every fill",
             "Bid-ask spread 0.3% each side (separate from slippage)"],
            ["Avg-Down",
             "Once per position: buy +50% qty\nif 1–3% loss AND RSI < 45",
             "Not applicable"],
        ],
        col_widths=[3.2*cm, (W-3.2*cm)/2, (W-3.2*cm)/2],
    ),
    sp(10),
    sub("4.2  Portfolio-Level Risk Controls"),
    kv_table([
        ("Daily Loss Limit",
         "If (start_of_day_value − current_portfolio_value) / start_of_day_value ≥ 5%, "
         "all new algo entries are blocked (trading_halted = True). The halt can be "
         "manually lifted via the Resume Trading button."),
        ("Max Open Equity Positions",
         "3 simultaneous equity positions. Entry is refused if already at limit."),
        ("Max Open Options Positions",
         "2 simultaneous options positions. Entry is refused if already at limit."),
        ("Max Position Size (Equity)",
         "Algo auto-sizes each position to ≤ 20% of current equity_cash. Manual trades "
         "bypass this cap and use user-specified quantity."),
        ("Max Total Exposure",
         "Portfolio metric displayed: (equity_value + options_value) / total_portfolio_value. "
         "Warning shown in Analytics tab if > 40%."),
        ("Capital Segregation",
         "₹20L equity cash and ₹5L options cash are tracked separately. Options "
         "purchases deduct from options_cash; equity from equity_cash. They do not "
         "cross-fund each other."),
    ]),
    sp(10),
    sub("4.3  P&L Calculation — Equity"),
    code(
        "# On close:\n"
        "pnl      = (exit_price − avg_entry_price) × quantity\n"
        "pnl_pct  = (exit_price − avg_entry_price) / avg_entry_price × 100\n\n"
        "# avg_entry_price is recalculated on averaging-down:\n"
        "new_avg  = (old_avg × old_qty + new_price × added_qty) / (old_qty + added_qty)"
    ),
    body(
        "Using <b>avg_entry_price</b> (not original entry_price) ensures P&L is accurate "
        "after an averaging-down event. All trade records store this weighted average as "
        "'entry_price' in the trade history."
    ),
    sp(8),
    sub("4.4  P&L Calculation — Options"),
    code(
        "# At entry:\n"
        "entry_cost  = entry_premium × lots × 15\n\n"
        "# At exit:\n"
        "exit_prem   = BSM_mid × (1 − 0.003)      # sell at bid\n"
        "proceeds    = exit_prem × lots × 15\n"
        "pnl         = proceeds − entry_cost\n"
        "pnl_pct     = (exit_prem − entry_premium) / entry_premium × 100\n\n"
        "# Unrealised (every refresh):\n"
        "current_prem  = BSM(S=bnf_price, K=strike, T=tte, r=0.065, σ=effective_iv)\n"
        "unrealised_pnl = (current_prem − entry_premium) × lots × 15"
    ),
    sp(8),
    sub("4.5  Portfolio Valuation"),
    code(
        "portfolio_value =  equity_cash\n"
        "                +  options_cash\n"
        "                +  Σ(current_price × quantity)        # all equity positions\n"
        "                +  Σ(BSM_premium × lots × 15)         # all options positions"
    ),
    body(
        "This mark-to-market valuation is computed on every refresh. It feeds the "
        "equity curve, daily P&L metric, and the daily loss limit check. "
        "Portfolio history is stored as a time-series list (up to 2,000 data points) "
        "in session state for in-session charting, and snapshotted to the SQLite "
        "<code>portfolio_analytics</code> table every 5 minutes for long-term tracking."
    ),
    sp(10),
    sub("4.6  Performance Metrics (Analytics Tab)"),
    full_table(
        ["Metric", "Calculation", "Interpretation"],
        [
            ["Total Return",
             "(current_value − 25,00,000) / 25,00,000 × 100",
             "Overall % gain/loss from starting capital"],
            ["Win Rate",
             "count(trades where pnl > 0) / total_trades × 100",
             "% of closed trades that were profitable"],
            ["Max Drawdown",
             "(peak_value − trough_after_peak) / peak_value × 100",
             "Largest peak-to-trough drop — key risk metric"],
            ["Sharpe Ratio",
             "(mean_return − rf_per_bar) / std_return × √(252 × 78)",
             "Risk-adjusted return; 78 = 1-min bars per session. "
             "> 1.0 is generally considered good."],
            ["Exposure",
             "(equity_pos_value + opt_pos_value) / portfolio_value × 100",
             "% of capital in open positions. Warning if > 40%."],
            ["Avg Trade",
             "sum(all pnl) / count(trades)",
             "Expected profit per closed trade in ₹"],
            ["All-Time P&L (DB)",
             "SELECT SUM(pnl) FROM trade_history",
             "Cumulative P&L across all sessions persisted in SQLite"],
        ],
        col_widths=[3.0*cm, 6.0*cm, W-9.0*cm],
    ),
    sp(10),
    sub("4.7  SQLite Persistence"),
    body(
        "Four database tables ensure state survives app restarts and track long-term "
        "performance:"
    ),
    kv_table([
        ("portfolio_state",    "Single row: cash balances, total P&L, daily P&L, "
                               "halt flag, last-updated timestamp. Auto-saved every 30 s."),
        ("open_positions",     "All current equity and options positions with full "
                               "position metadata. Wiped and re-written every 30 s."),
        ("trade_history",      "Immutable log of every closed trade — timestamp, asset, "
                               "side, entry/exit price, qty, P&L, reason. Written "
                               "immediately on each close."),
        ("portfolio_analytics","Time-series snapshots of portfolio value, equity value, "
                               "options value, and cash. Written every 5 minutes. "
                               "Used for the historical equity curve in Analytics tab."),
    ]),
    sp(16),
    hr(),
    Paragraph(
        "India Paper Trading Simulator — for educational and demonstration purposes only. "
        "Not financial advice. Past simulated performance does not guarantee future results.",
        S("DISC", fontSize=8, textColor=HexColor("#888888"),
          fontName="Helvetica-Oblique", alignment=TA_CENTER)
    ),
]


# ══════════════════════════════════════════════════════════════════════════════
# BUILD
# ══════════════════════════════════════════════════════════════════════════════
def _header_footer(canvas, doc):
    canvas.saveState()
    W_page, H_page = A4
    # Header bar
    canvas.setFillColor(C_BG)
    canvas.rect(0, H_page - 1.1*cm, W_page, 1.1*cm, fill=1, stroke=0)
    canvas.setFont("Helvetica-Bold", 8)
    canvas.setFillColor(C_ACCENT)
    canvas.drawString(1*cm, H_page - 0.75*cm, "India Paper Trading Simulator")
    canvas.setFillColor(white)
    canvas.drawRightString(W_page - 1*cm, H_page - 0.75*cm, "Technical Summary")
    # Footer
    canvas.setFillColor(HexColor("#eeeeee"))
    canvas.rect(0, 0, W_page, 0.8*cm, fill=1, stroke=0)
    canvas.setFont("Helvetica", 7.5)
    canvas.setFillColor(HexColor("#555555"))
    canvas.drawString(1*cm, 0.28*cm, "Paper trading only — not financial advice")
    canvas.drawRightString(W_page - 1*cm, 0.28*cm, f"Page {doc.page}")
    canvas.restoreState()


doc = SimpleDocTemplate(
    OUTPUT,
    pagesize=A4,
    leftMargin=1.5*cm, rightMargin=1.5*cm,
    topMargin=1.4*cm, bottomMargin=1.2*cm,
)
doc.build(story, onFirstPage=_header_footer, onLaterPages=_header_footer)
print(f"PDF written: {OUTPUT}")
