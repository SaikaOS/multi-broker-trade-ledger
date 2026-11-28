from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


class LedgerError(Exception):
    """An input or FX failure that prevents a complete ledger."""


@dataclass(frozen=True)
class Source:
    broker: str
    source_file: str
    source_row: int
    raw: str


@dataclass(frozen=True)
class Anomaly:
    source: Source
    reason: str


@dataclass(frozen=True)
class Trade:
    source: Source
    executed_at: datetime
    ticker: str
    side: str
    quantity: Decimal
    price: Decimal
    currency: str
    fee: Decimal

    @property
    def trade_id(self) -> str:
        return f"{self.source.broker}-{self.source.source_row}"


@dataclass(frozen=True)
class ConvertedTrade:
    trade: Trade
    fx_rate: Decimal
    fx_date: date

    @property
    def price_usd(self) -> Decimal:
        return self.trade.price * self.fx_rate

    @property
    def fee_usd(self) -> Decimal:
        return self.trade.fee * self.fx_rate
