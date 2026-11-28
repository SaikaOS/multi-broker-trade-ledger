from bisect import bisect_left, insort
from collections import defaultdict, deque
from dataclasses import dataclass
from decimal import Decimal

from .models import Anomaly, ConvertedTrade, Trade

ZERO = Decimal(0)


def deduplicate(trades: list[Trade]) -> tuple[list[Trade], list[Anomaly]]:
    """First means source order (A, B, C), before sorting the ledger.

    Only kept trades are indexed: a dropped duplicate cannot extend a cluster.
    """
    times = defaultdict(list)
    kept, anomalies = [], []
    for trade in trades:
        key = (trade.source.broker, trade.ticker, trade.side, trade.quantity, trade.price)
        seen = times[key]
        pos = bisect_left(seen, trade.executed_at)
        neighbors = seen[max(0, pos - 1):pos + 1]
        if any(abs((trade.executed_at - previous).total_seconds()) <= 1 for previous in neighbors):
            anomalies.append(Anomaly(trade.source, "duplicate"))
        else:
            insort(seen, trade.executed_at)
            kept.append(trade)
    kept.sort(key=lambda trade: (trade.executed_at.replace(microsecond=0), trade.trade_id))
    return kept, anomalies


@dataclass
class Position:
    ticker: str
    buys: int = 0
    sells: int = 0
    quantity_bought: Decimal = ZERO
    quantity_sold: Decimal = ZERO
    realized_pnl_usd: Decimal = ZERO
    fees_usd: Decimal = ZERO
    open_quantity: Decimal = ZERO


def fifo(trades: list[ConvertedTrade]) -> tuple[list[Position], list[Anomaly]]:
    """Consume the sorted ledger without borrowing from future purchases."""
    positions = {}
    lots = defaultdict(deque)
    anomalies = []
    for converted in trades:
        trade = converted.trade
        position = positions.setdefault(trade.ticker, Position(trade.ticker))
        position.fees_usd += converted.fee_usd
        position.realized_pnl_usd -= converted.fee_usd
        if trade.side == "BUY":
            position.buys += 1
            position.quantity_bought += trade.quantity
            position.open_quantity += trade.quantity
            lots[trade.ticker].append([trade.quantity, converted.price_usd])
            continue
        position.sells += 1
        position.quantity_sold += trade.quantity
        remaining = trade.quantity
        queue = lots[trade.ticker]
        while remaining and queue:
            lot = queue[0]
            matched = min(remaining, lot[0])
            position.realized_pnl_usd += matched * (converted.price_usd - lot[1])
            position.open_quantity -= matched
            remaining -= matched
            lot[0] -= matched
            if lot[0] == 0:
                queue.popleft()
        if remaining:
            anomalies.append(Anomaly(trade.source, "sell_exceeds_holdings"))
    return [positions[ticker] for ticker in sorted(positions)], anomalies
