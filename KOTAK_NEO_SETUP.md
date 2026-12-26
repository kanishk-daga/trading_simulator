# Kotak Neo integration — live F&O data (READ ONLY)

The simulator pulls a **real Bank Nifty option chain** (listed strikes/expiries,
traded premiums, bid/ask depth, open interest) and **real equity LTPs** from
Kotak Neo, and layers them on top of the existing paper-trading engine.
yfinance still supplies the rolling 1-min historical window the MA/RSI
strategies run on — Kotak Neo has no reliable historical intraday candle
endpoint.

**No orders, ever.** `kotak_data.py` imports only the SDK's login,
`scrip_master()` and `quotes()` wrappers. No order method is imported or exposed
anywhere.

## Credentials

Same 5 values as `C:\Kotak_portfolio\.env`:

| Key | What it is |
|---|---|
| `ACCESS_TOKEN` | From the Kotak Neo Trade API dashboard |
| `MOBILE_NUMBER` | Registered mobile, with country code |
| `UCC` | Unique Client Code |
| `TOTP_SECRET` | Base32 secret behind the TOTP QR code |
| `MPIN` | Existing 6-digit Neo MPIN |

The code reads `C:\Kotak_portfolio\.env` by default (`config.KOTAK_ENV_PATH`).
Override with a `KOTAK_ENV_PATH` environment variable, or copy the file into
this project as `.env` (git-ignored) and set `KOTAK_ENV_PATH` to point at it.

## Install

Python 3.13/3.14 have no wheels for the exact `numpy==2.1.0` / `urllib3==1.26.14`
the SDK pins, and the source build needs MSVC. Install the SDK **without its
deps** — it runs fine on current numpy/pandas/urllib3:

```bash
pip install --no-deps "git+https://github.com/Kotak-Neo/Kotak-neo-api-v2.git@v2.0.2#egg=neo_api_client"
pip install -r requirements.txt -r requirements-kotak.txt   # incl. what the SDK needs at import
```

(If you'd rather not patch deps: a Python 3.11/3.12 venv has real wheels for
`numpy==2.1.0` and a plain `pip install` of the SDK works there.)

## How it works

1. **Login** (`kotak_data._fresh_client`): SDK `totp_login` → `totp_validate`
   (TOTP → MPIN). `ACCESS_TOKEN` is passed to `NeoAPI(...)` as **`consumer_key`**,
   not `access_token` — the SDK sends `configuration.consumer_key` as the
   `Authorization` header for `totp_login`, `totp_validate`, `scrip_master` and
   `quotes` (see `neo_api_client/api/*.py`). Sessions are cached and re-logged
   in every ~50 min.
2. **Scrip master** (`get_scrip_master`): `client.scrip_master(exchange_segment=...)`
   returns a URL to a date-versioned CSV on Kotak's public S3 host
   (`lapi.kotaksecurities.com/wso2-scripmaster/...`). We download and parse that
   CSV ourselves — it needs no auth. Cached 6 h.
   Relevant columns (undocumented, confirmed by inspection):
   `pSymbol` (instrument token), `pSymbolName` (underlying), `pTrdSymbol`,
   `pOptionType` (CE/PE), `pScripRefKey` (`BANKNIFTY23NOV2660100.00CE` — expiry
   + strike encoded here), `dStrikePrice` (strike×100), `lLotSize`.
3. **Quotes** (`fetch_quotes`): `client.quotes(instrument_tokens=[{instrument_token, exchange_segment}], quote_type="all")`
   → `ltp`, `open_int`, 5-level `depth`, `ohlc`, `per_change`.

## Public API (`kotak_data.py`)

| Function | Returns |
|---|---|
| `fetch_option_chain(underlying, spot, n_strikes, expiry)` | chain dict (see docstring) |
| `fetch_equity_quotes(tickers)` | `{ticker: normalised-quote}` |
| `fetch_quotes(tokens)` | raw SDK quote list |
| `list_expiries(underlying)` | `[date, ...]` |
| `resolve_equity_token(symbol)` | `pSymbol` string |

All raise `KotakDataError` on failure.

## Wiring into the app

- `config.py`: `KOTAK_ENABLED` (master switch), `KOTAK_UNDERLYING`,
  `KOTAK_OPTION_CHAIN_N`, `KOTAK_CHAIN_TTL_S`, `KOTAK_EQUITY_TTL_S`,
  `KOTAK_ENV_PATH`.
- `data_fetcher.py`: `fetch_kotak_option_chain(spot)`,
  `fetch_kotak_equity_quotes()`, `kotak_option_lookup(chain, strike, type)`,
  `kotak_last_error()` — all Streamlit-cached, all swallow errors and return
  `None`/`{}` so the caller falls back to Black-Scholes.
- `app.py`: the Options Chain expander shows the **live Kotak chain** (LTP /
  bid / ask / OI) when available, Black-Scholes otherwise; the Manual Options
  Trade panel shows the live LTP/OI for the selected strike alongside the BSM
  mid.

**Position valuation still uses Black-Scholes** (`portfolio.py`) — the live
feed is layered on for display and decision support, not swapped into the P&L
engine. To value open option positions off real premiums instead, call
`kotak_option_lookup` in `portfolio.refresh_unrealised` /
`options_positions_value` and fall back to `black_scholes` when it returns
`None`.

## Smoke test

`python kotak_data.py` logs in and prints a live Bank Nifty chain and two equity
quotes. To run the simulator without Kotak, set `KOTAK_ENABLED = False` in `config.py`.
