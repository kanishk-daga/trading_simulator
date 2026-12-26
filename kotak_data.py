"""
Live F&O market data from Kotak Neo — READ ONLY. No order methods are imported
or exposed anywhere in this module.

What this provides that yfinance can't:
  - a real Bank Nifty option chain (actual listed strikes + expiries)
  - real traded premiums (LTP), bid/ask depth, and open interest per option
  - real equity LTPs for the config.py watchlist

What it deliberately does NOT provide: historical intraday candles. Kotak Neo
has no reliable historical 1-min endpoint, so data_fetcher.py keeps using
yfinance for the rolling window the MA/RSI strategies need.

How it works:
  1. Log in via the official SDK (neo_api_client) — TOTP -> MPIN. The SDK is
     used ONLY for its login, scrip_master() and quotes() wrappers, because
     those REST paths are undocumented. ACCESS_TOKEN is passed as the SDK's
     `consumer_key` because that is the value the SDK sends in the
     "Authorization" header for every one of those calls (see
     neo_api_client/api/*.py).
  2. scrip_master() returns a URL to a date-versioned CSV on Kotak's public
     S3 host; we download and parse that ourselves (no auth needed on the CSV).
  3. quotes() takes instrument tokens (the `pSymbol` column of the CSV) and
     returns LTP / OI / depth / OHLC.

Credentials: same .env as C:\\Kotak_portfolio\\.env. Override the path with the
KOTAK_ENV_PATH env var. Keys: ACCESS_TOKEN, MOBILE_NUMBER, UCC, TOTP_SECRET,
MPIN.
"""

from __future__ import annotations

import io
import os
import re
import threading
import time
from datetime import date, datetime, timezone

import pandas as pd
import requests

# Kotak's scrip-master epoch is 1980-01-01, not the Unix 1970-01-01, so a raw
# lExpiryDate reads ten years early. This constant corrects it. We only use it
# as a cross-check; the primary expiry parse is from pScripRefKey.
_KOTAK_EPOCH_OFFSET = 315_532_800

_ENV_PATH = os.environ.get("KOTAK_ENV_PATH", r"C:\Kotak_portfolio\.env")

# Re-login this often. The SDK's trade token is short-lived (~a few hours); an
# hour is a safe refresh interval and login is cheap.
_SESSION_TTL_S = 3_000

# scrip-master CSVs are regenerated at most once per trading day.
_SCRIP_TTL_S = 6 * 3600

_UNDERLYING_STEP = {"BANKNIFTY": 100, "NIFTY": 50, "FINNIFTY": 50}

_lock = threading.Lock()
_session: dict = {"client": None, "ts": 0.0}
_scrip_cache: dict = {}          # segment -> (ts, DataFrame)
_token_cache: dict = {}          # ("equity", "RELIANCE") -> token str


class KotakDataError(RuntimeError):
    """Raised when live Kotak data can't be fetched; callers fall back to BSM."""


# ─── credentials / login ──────────────────────────────────────────────────────

def _load_env(path: str = _ENV_PATH) -> dict:
    if not os.path.exists(path):
        raise KotakDataError(
            f"No Kotak .env at {path}. Set KOTAK_ENV_PATH or create the file "
            f"(see env.example)."
        )
    env = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def _fresh_client():
    """Log in via the SDK and return an authenticated client. READ ONLY."""
    try:
        import pyotp
        from neo_api_client import NeoAPI
    except ImportError as e:  # pragma: no cover - env dependent
        raise KotakDataError(
            "neo_api_client / pyotp not installed. See requirements.txt "
            "(install the SDK with --no-deps, then compatible deps)."
        ) from e

    env = _load_env()
    try:
        access_token = env["ACCESS_TOKEN"]
        mobile = env["MOBILE_NUMBER"]
        ucc = env["UCC"]
        mpin = env["MPIN"]
        totp_secret = env["TOTP_SECRET"]
    except KeyError as e:
        raise KotakDataError(f"Missing key {e} in {_ENV_PATH}") from e

    # ACCESS_TOKEN must be passed as consumer_key: the SDK sends
    # configuration.consumer_key as the Authorization header for totp_login,
    # totp_validate, scrip_master and quotes.
    client = NeoAPI(
        environment="prod",
        access_token=access_token,
        consumer_key=access_token,
        neo_fin_key="neotradeapi",
    )

    login = client.totp_login(
        mobile_number=mobile, ucc=ucc, totp=pyotp.TOTP(totp_secret).now()
    )
    if not (isinstance(login, dict) and login.get("data", {}).get("token")):
        raise KotakDataError(f"Kotak totp_login failed: {login}")

    validate = client.totp_validate(mpin=mpin)
    if not (isinstance(validate, dict) and validate.get("data", {}).get("token")):
        raise KotakDataError(f"Kotak totp_validate failed: {validate}")

    return client


def _get_client():
    now = time.time()
    with _lock:
        if _session["client"] is not None and now - _session["ts"] < _SESSION_TTL_S:
            return _session["client"]
        client = _fresh_client()
        _session["client"] = client
        _session["ts"] = now
        return client


def reset_session() -> None:
    """Force a re-login on the next call (use after an auth error)."""
    with _lock:
        _session["client"] = None
        _session["ts"] = 0.0


# ─── scrip master ─────────────────────────────────────────────────────────────

def get_scrip_master(segment: str) -> pd.DataFrame:
    """
    Return the parsed scrip-master DataFrame for an exchange segment
    ('nse_cm' for equities, 'nse_fo' for F&O). Cached for _SCRIP_TTL_S.

    Key columns (undocumented — confirmed by inspection):
        pSymbol       instrument token, pass this to quotes()
        pSymbolName   underlying / company name  (e.g. "BANKNIFTY", "RELIANCE")
        pTrdSymbol    trading symbol  (e.g. "BANKNIFTY26NOV60100CE", "RELIANCE-EQ")
        pOptionType   "CE" / "PE" / "XX"
        pScripRefKey  e.g. "BANKNIFTY23NOV2660100.00CE"  (expiry + strike here)
        dStrikePrice  strike * 100
        lLotSize      lot size
        pInstType     OPTIDX / OPTSTK / FUTIDX / FUTSTK  (nse_fo only)
    """
    now = time.time()
    cached = _scrip_cache.get(segment)
    if cached and now - cached[0] < _SCRIP_TTL_S:
        return cached[1]

    client = _get_client()
    csv_url = client.scrip_master(exchange_segment=segment)
    if not isinstance(csv_url, str) or not csv_url.startswith("http"):
        # A dict here means the SDK returned an error (e.g. 2fa not complete).
        reset_session()
        raise KotakDataError(f"scrip_master({segment}) returned: {csv_url}")

    try:
        resp = requests.get(csv_url, timeout=120)
        resp.raise_for_status()
        df = pd.read_csv(io.StringIO(resp.text), dtype=str, low_memory=False)
    except Exception as e:
        raise KotakDataError(f"Couldn't download scrip master CSV {csv_url}: {e}") from e

    df.columns = [c.strip().rstrip(";") for c in df.columns]
    _scrip_cache[segment] = (now, df)
    return df


# ─── expiry / strike parsing ─────────────────────────────────────────────────

_REFKEY_RE = re.compile(
    r"^(?P<name>[A-Z&-]+?)(?P<d>\d{2})(?P<mon>[A-Z]{3})(?P<y>\d{2})"
    r"(?P<strike>\d+(?:\.\d+)?)(?P<ot>CE|PE)$"
)
_MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}


def _parse_refkey(refkey: str):
    """('BANKNIFTY23NOV2660100.00CE') -> (date(2026,11,23), 60100.0, 'CE')."""
    if not isinstance(refkey, str):
        return None
    m = _REFKEY_RE.match(refkey.strip())
    if not m:
        return None
    try:
        d = int(m["d"])
        mon = _MONTHS[m["mon"]]
        y = 2000 + int(m["y"])
        return date(y, mon, d), float(m["strike"]), m["ot"]
    except (KeyError, ValueError):
        return None


def _expiry_from_epoch(lexpiry: str):
    try:
        secs = int(float(lexpiry)) + _KOTAK_EPOCH_OFFSET
        return datetime.fromtimestamp(secs, tz=timezone.utc).date()
    except (TypeError, ValueError):
        return None


# ─── option chain ────────────────────────────────────────────────────────────

def _option_rows(underlying: str) -> pd.DataFrame:
    fo = get_scrip_master("nse_fo")
    rows = fo[
        (fo["pSymbolName"] == underlying)
        & (fo["pOptionType"].isin(["CE", "PE"]))
    ].copy()
    if rows.empty:
        raise KotakDataError(f"No {underlying} option rows in nse_fo scrip master.")

    parsed = rows["pScripRefKey"].map(_parse_refkey)
    rows["expiry"] = [p[0] if p else None for p in parsed]
    rows["strike"] = [p[1] if p else None for p in parsed]

    # Fall back to the (epoch + offset) date and dStrikePrice/100 where the
    # ref-key didn't parse.
    epoch_exp = rows["pExpiryDate"].map(_expiry_from_epoch)
    rows["expiry"] = rows["expiry"].where(rows["expiry"].notna(), epoch_exp)
    strike_col = pd.to_numeric(rows["dStrikePrice"], errors="coerce") / 100.0
    rows["strike"] = pd.to_numeric(rows["strike"], errors="coerce").where(
        lambda s: s.notna(), strike_col
    )
    rows = rows.dropna(subset=["expiry", "strike"])
    rows["strike"] = rows["strike"].astype(float)
    return rows


def list_expiries(underlying: str = "BANKNIFTY") -> list[date]:
    rows = _option_rows(underlying)
    today = date.today()
    return sorted({e for e in rows["expiry"] if e >= today})


def _normalise_quote(q: dict) -> dict:
    """Flatten one quotes() row to the fields the simulator cares about."""
    def _f(*keys):
        for k in keys:
            v = q.get(k)
            if v not in (None, "", "0", "0.0000"):
                try:
                    return float(v)
                except (TypeError, ValueError):
                    pass
        return None

    ohlc = q.get("ohlc") or {}
    depth = q.get("depth") or {}
    buys = depth.get("buy") or []
    sells = depth.get("sell") or []
    best_bid = _f_from(buys)
    best_ask = _f_from(sells)
    return {
        "token": str(q.get("exchange_token") or q.get("instrument_token") or ""),
        "symbol": q.get("display_symbol") or q.get("trading_symbol"),
        "ltp": _f("ltp", "last_traded_price"),
        "bid": best_bid,
        "ask": best_ask,
        "oi": _f("open_int", "open_interest", "oi"),
        "volume": _f("last_volume", "volume", "v"),
        "prev_close": (float(ohlc["close"]) if ohlc.get("close") not in (None, "") else None),
        "change_pct": _f("per_change", "nc"),
        "raw": q,
    }


def _f_from(levels: list):
    if not levels:
        return None
    try:
        px = float(levels[0].get("price"))
    except (TypeError, ValueError, AttributeError):
        return None
    return px if px > 0 else None  # empty depth comes back as "0.0000"


def fetch_quotes(tokens: list[dict]) -> list[dict]:
    """
    tokens: [{"instrument_token": "62305", "exchange_segment": "nse_fo"}, ...]
    Returns the raw list from the SDK's quotes(). Raises KotakDataError on failure.
    """
    if not tokens:
        return []
    client = _get_client()
    try:
        resp = client.quotes(instrument_tokens=tokens, quote_type="all")
    except Exception as e:
        reset_session()
        raise KotakDataError(f"quotes() call failed: {e}") from e

    if isinstance(resp, dict) and resp.get("error"):
        raise KotakDataError(f"quotes() returned error: {resp['error']}")
    if not isinstance(resp, list):
        raise KotakDataError(f"quotes() returned unexpected shape: {type(resp)} {resp!r:.200}")
    return resp


def fetch_option_chain(
    underlying: str = "BANKNIFTY",
    spot: float | None = None,
    n_strikes: int = 8,
    expiry: date | None = None,
) -> dict:
    """
    Live option chain for `underlying` around `spot`.

    Returns::

        {
          "source": "kotak",
          "underlying": "BANKNIFTY",
          "fetched_at": "2026-09-03T14:32:01+00:00",
          "expiry": date(2026, 9, 29),
          "expiries": [date, ...],
          "spot": 54210.0 | None,
          "lot_size": 30,
          "strikes": [
            {"strike": 54000.0,
             "call": {"token","symbol","ltp","bid","ask","oi","volume","prev_close","change_pct"},
             "put":  {...}},
            ...
          ],
        }

    Raises KotakDataError on any failure — callers should catch and fall back
    to the Black-Scholes chain.
    """
    rows = _option_rows(underlying)
    expiries = sorted({e for e in rows["expiry"] if e >= date.today()})
    if not expiries:
        raise KotakDataError(f"No non-expired {underlying} expiries found.")
    if expiry is None:
        expiry = expiries[0]
    elif expiry not in expiries:
        # nearest on/after the requested date, else the last available
        expiry = next((e for e in expiries if e >= expiry), expiries[-1])

    leg = rows[rows["expiry"] == expiry]
    lot_size = _first_int(leg["lLotSize"])

    step = _UNDERLYING_STEP.get(underlying, 100)
    all_strikes = sorted(leg["strike"].unique())
    if spot is not None and all_strikes:
        atm = min(all_strikes, key=lambda s: abs(s - spot))
    elif all_strikes:
        atm = all_strikes[len(all_strikes) // 2]
    else:
        raise KotakDataError(f"No strikes for {underlying} {expiry}.")

    window = {atm + i * step for i in range(-n_strikes, n_strikes + 1)}
    picked = [s for s in all_strikes if s in window]

    tok_rows = leg[leg["strike"].isin(picked)]
    tokens, meta = [], {}
    for r in tok_rows.itertuples():
        tokens.append({"instrument_token": str(r.pSymbol), "exchange_segment": "nse_fo"})
        meta[str(r.pSymbol)] = (float(r.strike), r.pOptionType)

    quotes = fetch_quotes(tokens)
    by_token = {}
    for q in quotes:
        nq = _normalise_quote(q)
        if nq["token"]:
            by_token[nq["token"]] = nq

    chain: dict[float, dict] = {}
    for tok, (strike, ot) in meta.items():
        row = chain.setdefault(strike, {"strike": strike, "call": None, "put": None})
        q = by_token.get(tok)
        if q is not None:
            q["token"] = tok
            row["call" if ot == "CE" else "put"] = q

    return {
        "source": "kotak",
        "underlying": underlying,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "expiry": expiry,
        "expiries": expiries,
        "spot": float(spot) if spot is not None else None,
        "lot_size": lot_size,
        "strikes": [chain[s] for s in sorted(chain)],
    }


# ─── equities ────────────────────────────────────────────────────────────────

def _bare_symbol(ticker: str) -> str:
    """'RELIANCE.NS' / 'RELIANCE.BO' -> 'RELIANCE'."""
    return ticker.upper().split(".")[0].strip()


def resolve_equity_token(symbol: str) -> str | None:
    key = ("equity", _bare_symbol(symbol))
    if key in _token_cache:
        return _token_cache[key]
    cm = get_scrip_master("nse_cm")
    bare = key[1]
    match = cm[
        (cm["pSymbolName"] == bare)
        & (cm["pTrdSymbol"].astype(str).str.endswith("-EQ"))
    ]
    token = str(match.iloc[0]["pSymbol"]) if not match.empty else None
    _token_cache[key] = token
    return token


def fetch_equity_quotes(tickers: list[str]) -> dict[str, dict]:
    """
    {ticker: normalised-quote dict} for whichever tickers resolved to a token.
    ticker keys are returned exactly as passed in (e.g. "RELIANCE.NS").
    Raises KotakDataError only on a hard auth/transport failure.
    """
    tok_for_ticker = {}
    for t in tickers:
        tok = resolve_equity_token(t)
        if tok:
            tok_for_ticker[t] = tok

    if not tok_for_ticker:
        return {}

    tokens = [
        {"instrument_token": tok, "exchange_segment": "nse_cm"}
        for tok in set(tok_for_ticker.values())
    ]
    quotes = fetch_quotes(tokens)
    by_token = {}
    for q in quotes:
        nq = _normalise_quote(q)
        if nq["token"]:
            by_token[nq["token"]] = nq

    return {
        ticker: by_token[tok]
        for ticker, tok in tok_for_ticker.items()
        if tok in by_token
    }


# ─── misc ────────────────────────────────────────────────────────────────────

def _first_int(series) -> int:
    for v in series:
        try:
            return int(float(v))
        except (TypeError, ValueError):
            continue
    return 0


if __name__ == "__main__":  # quick manual smoke test
    import json

    print("Resolving Bank Nifty option chain ...")
    ch = fetch_option_chain("BANKNIFTY", spot=None, n_strikes=4)
    print(f"expiry={ch['expiry']}  lot={ch['lot_size']}  strikes={len(ch['strikes'])}")
    for row in ch["strikes"]:
        c, p = row["call"], row["put"]
        print(
            f"  {row['strike']:>9.0f}  "
            f"CE ltp={c and c['ltp']}  oi={c and c['oi']}   |   "
            f"PE ltp={p and p['ltp']}  oi={p and p['oi']}"
        )
    print("\nEquity quotes:")
    print(json.dumps(fetch_equity_quotes(["RELIANCE.NS", "TCS.NS"]), indent=2, default=str)[:1500])
