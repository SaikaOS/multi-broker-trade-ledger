"""One batched ECB range request, with an optional earlier-date seed."""

import json
from bisect import bisect_right
from datetime import date, timedelta
from decimal import Decimal
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .models import ConvertedTrade, LedgerError, Trade

API = "https://api.frankfurter.dev/v1"


def fetch_json(url: str) -> dict:
    request = Request(url, headers={"User-Agent": "multi-broker-ledger/1.0", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response, parse_float=Decimal)
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise LedgerError(f"FX request failed: {exc}") from exc


class FXRates:
    def __init__(self, rates: dict):
        self.rates = {}
        try:
            for day, quotes in rates.items():
                parsed = {currency: Decimal(str(value)) for currency, value in quotes.items()}
                if any(not value.is_finite() or value <= 0 for value in parsed.values()):
                    raise ValueError("rates must be positive finite numbers")
                self.rates[date.fromisoformat(day)] = parsed
        except (ValueError, TypeError, ArithmeticError, AttributeError) as exc:
            raise LedgerError(f"Invalid FX response: {exc}") from exc
        self.dates = sorted(self.rates)

    def lookup(self, day: date, currency: str) -> tuple[Decimal, date]:
        if currency == "USD":
            return Decimal(1), day
        # Dates are searched separately per currency: never use a future quote.
        for fx_day in reversed(self.dates[:bisect_right(self.dates, day)]):
            quotes = self.rates[fx_day]
            if "USD" in quotes and (currency == "EUR" or currency in quotes):
                # ECB native EUR-base quotes avoid rounding a USD-base cross rate.
                return quotes["USD"] / (Decimal(1) if currency == "EUR" else quotes[currency]), fx_day
        raise LedgerError(f"No ECB {currency} rate on or before {day}")


def convert(trades: list[Trade]) -> list[ConvertedTrade]:
    foreign = [trade for trade in trades if trade.currency != "USD"]
    rates = FXRates({})
    if foreign:
        first = min(trade.executed_at.date() for trade in foreign)
        last = max(trade.executed_at.date() for trade in foreign)
        start = max(date.min, first - timedelta(days=min(14, first.toordinal() - 1)))
        symbols = sorted({"USD"} | {trade.currency for trade in foreign if trade.currency != "EUR"})
        query = urlencode({"base": "EUR", "symbols": ",".join(symbols)})
        payload = fetch_json(f"{API}/{start}..{last}?{query}")
        if not isinstance(payload, dict) or payload.get("base") != "EUR" or not isinstance(payload.get("rates"), dict):
            raise LedgerError("Invalid FX range response")
        rates = FXRates(payload["rates"])
        try:
            for trade in foreign:
                rates.lookup(trade.executed_at.date(), trade.currency)
        except LedgerError:
            # A long closure or the start of coverage may exceed the lookback.
            # The historical endpoint returns the latest earlier publication.
            seed = fetch_json(f"{API}/{first}?{query}")
            if not isinstance(seed, dict) or seed.get("base") != "EUR" or not isinstance(seed.get("rates"), dict):
                raise LedgerError("Invalid FX historical response")
            try:
                seed_day = date.fromisoformat(seed["date"])
            except (KeyError, TypeError, ValueError) as exc:
                raise LedgerError("Invalid FX historical date") from exc
            if seed_day > first:
                raise LedgerError("FX service returned a future rate")
            rates = FXRates({**payload["rates"], seed_day.isoformat(): seed["rates"]})
    return [ConvertedTrade(trade, *rates.lookup(trade.executed_at.date(), trade.currency)) for trade in trades]
