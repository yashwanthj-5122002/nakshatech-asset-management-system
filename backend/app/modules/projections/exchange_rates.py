"""Daily INR-base exchange rates, cached server-side; no fabricated rates."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
import json
import logging
from threading import Lock
from time import monotonic
from urllib.request import urlopen

from app.modules.projections.calculations import money

URL = "https://open.er-api.com/v6/latest/INR"
_log = logging.getLogger(__name__)
_lock = Lock()
_rates = {"INR": Decimal(1)}
_updated = None
_last_attempt = float("-inf")
_failed = False

def _refresh():
    global _rates, _updated, _last_attempt, _failed
    with _lock:
        if monotonic() - _last_attempt < (300 if _failed else 3600):
            return
        _last_attempt = monotonic()
        try:
            with urlopen(URL, timeout=5) as response:
                data = json.load(response)
            if data.get("result") != "success" or data.get("base_code") != "INR":
                raise ValueError("Invalid exchange-rate response")
            rates = {}
            for code, value in data["rates"].items():
                raw = Decimal(str(value))
                if raw.is_finite() and raw > 0:
                    rates[code] = (Decimal(1) / raw).quantize(Decimal("0.000000000001"))
            if len(rates) < 2:
                raise ValueError("Incomplete exchange-rate response")
            _rates = {**rates, "INR": Decimal(1)}
            _updated = datetime.fromtimestamp(data["time_last_update_unix"], timezone.utc).replace(tzinfo=None)
            _failed = False
        except (OSError, ValueError, KeyError, TypeError, InvalidOperation):
            _failed = True
            _log.warning("Projection exchange-rate refresh failed; retaining last successful rates")

def currencies():
    _refresh()
    return sorted(set(_rates) | {"INR", "USD", "EUR", "GBP", "AED", "CAD", "AUD", "JPY"})

def quote(currency):
    if currency == "INR":
        return Decimal(1), None, False
    _refresh()
    rate = _rates.get(currency)
    stale = _failed or rate is None or _updated is None or datetime.now(timezone.utc).replace(tzinfo=None) - _updated > timedelta(hours=36)
    return rate, _updated, stale

def convert(value, rate):
    return money(Decimal(str(value)) * rate) if value is not None and rate is not None else None

def rate_for_row(row):
    currency = (row.currency or "INR").upper()
    if currency == "INR":
        return Decimal(1), row.fx_updated_at, False
    # Historic confirmed rows without an original rate cannot be reconstructed.
    if row.fx_locked or row.status == "confirmed":
        return row.fx_rate_to_inr, row.fx_updated_at, row.fx_rate_to_inr is None
    rate, updated, stale = quote(currency)
    if rate is None and row.fx_rate_to_inr is not None:
        return row.fx_rate_to_inr, row.fx_updated_at, True
    return rate, updated, stale

def save_rate(row, *, lock=False):
    if row.fx_locked:
        return
    currency = (row.currency or "INR").upper()
    rate, updated, stale = quote(currency)
    if rate is None and row.fx_rate_to_inr is not None and not lock:
        rate, updated = row.fx_rate_to_inr, row.fx_updated_at
    if row.expected_value is not None and rate is None:
        raise ValueError("Exchange rate unavailable for " + currency + "; retry when rates are available")
    if lock and row.expected_value is not None and stale:
        raise ValueError("A current exchange rate is required to confirm this opportunity")
    row.fx_rate_to_inr = rate
    row.fx_updated_at = updated
    row.fx_locked = lock
