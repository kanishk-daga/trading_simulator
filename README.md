# India Paper Trading Simulator

A real-time paper trading dashboard for Indian equity and Bank Nifty options, built with Python and Streamlit.

## Features

| Module | Details |
|---|---|
| **Starting capital** | ₹25,00,000 (₹20L equity + ₹5L options) |
| **Equity strategy** | MA 9/21 crossover with volume confirmation |
| **Options strategy** | RSI-based on Bank Nifty 1-min data |
| **Options pricing** | Black-Scholes with adjustable IV (10–30%) |
| **Risk management** | SL/TP/time-limit, daily loss halt, kill switch |
| **Manual trading** | Buy/sell any equity or Bank Nifty option |
| **Charts** | Plotly candlesticks with MA overlays and signal markers |
| **Auto-refresh** | Every 5 seconds |

## Quick Start

### 1. Install dependencies

```bash
cd trading_simulator
pip install -r requirements.txt
```

### 2. Run the app

```bash
streamlit run app.py
```

The dashboard opens at `http://localhost:8501`.

---

## Project structure

```
trading_simulator/
├── app.py                  # Streamlit dashboard (entry point)
├── config.py               # All constants and parameters
├── utils.py                # Formatting, market hours, date helpers
├── black_scholes.py        # BSM pricing + Greeks
├── data_fetcher.py         # yfinance wrapper (cached, error-safe)
├── strategies.py           # Signal logic (MA crossover, RSI)
├── portfolio.py            # Position management, P&L, execution
├── requirements.txt
└── .streamlit/
    └── config.toml         # Dark theme
```

---

## Strategy reference

### Equity — MA Crossover
| Parameter | Value |
|---|---|
| Short MA | 9 periods (1-min bars) |
| Long MA | 21 periods (1-min bars) |
| Volume filter | Volume > 20-period MA |
| Stop-loss | 2% below entry |
| Take-profit | 4% above entry |
| Max hold | 30 minutes |
| Max positions | 3 simultaneously |
| Position size | Up to 20% of equity capital |

### Bank Nifty Options — RSI
| Parameter | Value |
|---|---|
| RSI period | 14 (1-min bars) |
| Buy CALL | RSI > 65 |
| Buy PUT  | RSI < 35 |
| Stop-loss | 40% drop in premium |
| Take-profit | 80% gain in premium |
| Max hold | 3 minutes |
| Max positions | 2 simultaneously |
| Lot size | 15 units |

### Risk management
- **Daily loss limit**: halt all trading if portfolio drops 5% from open
- **Kill switch**: close all positions instantly (red button, top-right)
- **Max exposure**: warning shown if > 40% of capital in open positions
- **Slippage**: 0.05% applied on every entry and exit

---

## Notes

- Data is fetched from Yahoo Finance via `yfinance`. Market hours are 09:15–15:30 IST, Mon–Fri.
- Outside market hours, the last known prices are displayed with a "Market Closed" indicator. The algo continues running on stale data for demo purposes.
- All options are priced theoretically using Black-Scholes. No real order routing occurs.
- This is a **paper trading simulator** — no real money is at risk.
