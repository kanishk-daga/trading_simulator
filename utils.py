from datetime import datetime, timedelta, date
import pytz


# ─── Indian number formatting ──────────────────────────────────────────────────

def _indian_commas(n: int) -> str:
    """Convert integer to Indian comma-separated string (e.g. 12,34,567)."""
    s = str(abs(n))
    if len(s) <= 3:
        return s
    result = s[-3:]
    s = s[:-3]
    while len(s) > 2:
        result = s[-2:] + "," + result
        s = s[:-2]
    if s:
        result = s + "," + result
    return result


def format_inr(value: float, decimals: int = 2) -> str:
    """Format a rupee value in the Indian numbering system."""
    sign   = "-" if value < 0 else ""
    absval = abs(value)

    if absval >= 1e7:          # crore
        return f"{sign}₹{absval / 1e7:.{decimals}f} Cr"
    if absval >= 1e5:          # lakh
        return f"{sign}₹{absval / 1e5:.{decimals}f} L"

    rupees  = int(absval)
    paise   = absval - rupees
    paise_s = f"{paise:.{decimals}f}"[1:]          # ".XX"
    return f"{sign}₹{_indian_commas(rupees)}{paise_s}"


def format_pct(value: float, decimals: int = 2, sign: bool = True) -> str:
    prefix = "+" if (value >= 0 and sign) else ""
    return f"{prefix}{value:.{decimals}f}%"


# ─── Colour helpers ────────────────────────────────────────────────────────────

def pnl_color(value: float) -> str:
    return "#00c853" if value > 0 else ("#ff1744" if value < 0 else "#9e9e9e")


def pnl_icon(value: float) -> str:
    return "🟢" if value > 0 else ("🔴" if value < 0 else "🟡")


# ─── Market hours (IST) ────────────────────────────────────────────────────────

IST = pytz.timezone("Asia/Kolkata")


def is_market_open() -> bool:
    now = datetime.now(IST)
    if now.weekday() >= 5:                  # Saturday / Sunday
        return False
    open_t  = now.replace(hour=9,  minute=15, second=0, microsecond=0)
    close_t = now.replace(hour=15, minute=30, second=0, microsecond=0)
    return open_t <= now <= close_t


def trading_date(now: datetime | None = None) -> date:
    """
    The trading day, in Asia/Kolkata, that a moment belongs to. Saturday and
    Sunday count as the preceding Friday. Exchange holidays are not modelled.
    """
    day = (now or datetime.now(IST)).astimezone(IST).date()
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


# ─── Options expiry helpers ────────────────────────────────────────────────────

def get_next_thursday() -> date:
    """Return the date of next Thursday (weekly Bank Nifty expiry)."""
    today        = date.today()
    days_ahead   = (3 - today.weekday()) % 7    # Thursday == weekday 3
    if days_ahead == 0:
        days_ahead = 7
    return today + timedelta(days=days_ahead)


def time_to_expiry_years(expiry: date) -> float:
    """Fraction of a year until *expiry* at 15:30 IST."""
    expiry_dt = IST.localize(
        datetime(expiry.year, expiry.month, expiry.day, 15, 30, 0)
    )
    now       = datetime.now(IST)
    delta_sec = (expiry_dt - now).total_seconds()
    # Minimum 5 minutes to avoid division-by-zero
    return max(delta_sec, 300) / (365.25 * 24 * 3600)


# ─── Duration formatting ───────────────────────────────────────────────────────

def fmt_duration(start: datetime) -> str:
    if start is None:
        return "-"
    delta   = datetime.now() - start
    minutes = int(delta.total_seconds() / 60)
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h {minutes % 60}m"


def fmt_time(dt: datetime) -> str:
    return dt.strftime("%H:%M:%S") if dt else "-"
