"""Black-Scholes option pricing and Greeks."""

import numpy as np
from scipy.stats import norm


def black_scholes(S: float, K: float, T: float, r: float, sigma: float,
                  option_type: str = "call") -> float:
    """
    European option price via Black-Scholes-Merton.

    Parameters
    ----------
    S           : Spot price
    K           : Strike price
    T           : Time to expiry in years
    r           : Risk-free rate (annual)
    sigma       : Implied volatility (annual)
    option_type : "call" or "put"

    Returns
    -------
    Option premium (≥ 0.01 to avoid zero prices)
    """
    if T <= 0:
        intrinsic = max(S - K, 0) if option_type == "call" else max(K - S, 0)
        return max(intrinsic, 0.01)

    d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)

    if option_type == "call":
        price = S * norm.cdf(d1) - K * np.exp(-r * T) * norm.cdf(d2)
    else:
        price = K * np.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)

    return max(float(price), 0.01)


def get_greeks(S: float, K: float, T: float, r: float, sigma: float,
               option_type: str = "call") -> dict:
    """Return a dict of Delta, Gamma, Theta, Vega."""
    if T <= 0:
        return {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}

    d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)

    delta = norm.cdf(d1) if option_type == "call" else norm.cdf(d1) - 1
    gamma = norm.pdf(d1) / (S * sigma * np.sqrt(T))
    # Theta per calendar day
    theta = (
        -S * norm.pdf(d1) * sigma / (2 * np.sqrt(T))
        - r * K * np.exp(-r * T) * (norm.cdf(d2) if option_type == "call" else norm.cdf(-d2))
    ) / 365
    vega = S * norm.pdf(d1) * np.sqrt(T) / 100   # per 1 % change in IV

    return {
        "delta": round(delta, 4),
        "gamma": round(gamma, 6),
        "theta": round(theta, 2),
        "vega":  round(vega,  2),
    }


# ─── Strike helpers ────────────────────────────────────────────────────────────

def get_atm_strike(spot: float, step: int = 100) -> int:
    """Round spot to nearest multiple of *step*."""
    return int(round(spot / step) * step)


def get_nearby_strikes(spot: float, n: int = 8, step: int = 100) -> list[int]:
    """Return *2n+1* strikes centred on ATM."""
    atm = get_atm_strike(spot, step)
    return [atm + i * step for i in range(-n, n + 1)]
