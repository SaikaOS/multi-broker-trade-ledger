import csv
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .accounting import Position
from .models import Anomaly, ConvertedTrade

LEDGER_COLUMNS = "trade_id,broker,executed_at_utc,ticker,side,quantity,price,currency,fee,price_usd,fee_usd,fx_rate,fx_date,source_file,source_row".split(",")
PNL_COLUMNS = "ticker,buys,sells,quantity_bought,quantity_sold,realized_pnl_usd,fees_usd,open_quantity".split(",")
ANOMALY_COLUMNS = "source_file,source_row,reason,raw".split(",")


def plain(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def rounded(value: Decimal, places: int) -> str:
    result = value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    # Avoid displaying negative zero after rounding a tiny loss.
    return format(abs(result) if result == 0 else result, f".{places}f")


def write_csv(path: Path, columns: list[str], rows) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def write_outputs(folder: Path, trades: list[ConvertedTrade], positions: list[Position], anomalies: list[Anomaly]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    ledger_rows = []
    for converted in trades:
        trade = converted.trade
        ledger_rows.append([
            trade.trade_id, trade.source.broker, trade.executed_at.isoformat(timespec="seconds").replace("+00:00", "Z"),
            trade.ticker, trade.side, plain(trade.quantity), plain(trade.price), trade.currency,
            plain(trade.fee), rounded(converted.price_usd, 4), rounded(converted.fee_usd, 4),
            rounded(converted.fx_rate, 6), converted.fx_date.isoformat(),
            trade.source.source_file, trade.source.source_row,
        ])
    write_csv(folder / "ledger.csv", LEDGER_COLUMNS, ledger_rows)
    write_csv(folder / "pnl.csv", PNL_COLUMNS, (
        [p.ticker, p.buys, p.sells, rounded(p.quantity_bought, 2), rounded(p.quantity_sold, 2),
         rounded(p.realized_pnl_usd, 2), rounded(p.fees_usd, 2), rounded(p.open_quantity, 2)]
        for p in positions
    ))
    write_csv(folder / "anomalies.csv", ANOMALY_COLUMNS, (
        [a.source.source_file, a.source.source_row, a.reason, a.source.raw]
        for a in sorted(anomalies, key=lambda a: (a.source.source_file, a.source.source_row, a.reason))
    ))
