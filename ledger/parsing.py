"""Broker adapters. Source positions and raw text survive normalization."""

import csv
import io
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import Anomaly, LedgerError, Source, Trade

CURRENCIES = {"USD", "EUR", "PLN", "CHF", "GBP"}
SIDES = {"B": "BUY", "BUY": "BUY", "S": "SELL", "SELL": "SELL"}
CSV_FIELDS = {
    "A": {"date": "Date", "ticker": "Symbol", "side": "Side",
          "quantity": "Quantity", "price": "Price", "fee": "Commission"},
    "B": {"date": "Trade Date", "ticker": "Instrument", "side": "Direction",
          "quantity": "Quantity", "price": "Price", "currency": "Currency", "fee": "Fee"},
}


def clean(value: object) -> str:
    return "" if value is None else str(value).strip()


def number(value: object, european: bool = False) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("boolean is not a number")
    text = clean(value).replace("\u00a0", " ").replace("\u202f", " ")
    if european:
        pattern = r"[+-]?(?:\d{1,3}(?: \d{3})+|\d+)(?:,\d+)?(?:[eE][+-]?\d+)?"
        normalized = text.replace(" ", "").replace(",", ".")
    else:
        pattern = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?"
        normalized = text.replace(",", "")
    # JSON numeric values already have an unambiguous decimal representation.
    if isinstance(value, (Decimal, int, float)):
        normalized = str(value)
    elif not re.fullmatch(pattern, text, flags=re.ASCII):
        raise ValueError("unparseable number")
    try:
        result = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError("unparseable number") from exc
    if not result.is_finite():
        raise ValueError("non-finite number")
    return result


def timestamp(value: object, broker: str) -> datetime:
    text = clean(value)
    if broker in ("A", "B"):
        pattern, fmt = ((r"\d{2}/\d{2}/\d{4}", "%m/%d/%Y") if broker == "A"
                        else (r"\d{2}\.\d{2}\.\d{4}", "%d.%m.%Y"))
        if not re.fullmatch(pattern, text, flags=re.ASCII):
            raise ValueError("bad date")
        return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)", text, flags=re.ASCII):
        raise ValueError("timestamp must include a time and offset")
    return datetime.fromisoformat(text).astimezone(timezone.utc)


def normalize(source: Source, values: dict) -> tuple[Trade | None, list[Anomaly]]:
    reasons = []
    try:
        executed_at = timestamp(values.get("date"), source.broker)
    except (ValueError, OverflowError):
        reasons.append("bad_date")
    ticker = clean(values.get("ticker")).upper().split(".", 1)[0].strip()
    if not ticker:
        reasons.append("missing_ticker")
    side = SIDES.get(clean(values.get("side")).upper())
    if side is None:
        reasons.append("bad_side")
    currency = clean(values.get("currency")).upper()
    if currency not in CURRENCIES:
        reasons.append("unknown_currency")
    numbers = {}
    for field in ("quantity", "price", "fee"):
        value = values.get(field)
        if field == "fee" and not clean(value):
            value = 0
        try:
            numbers[field] = number(value, european=source.broker == "B")
            if field != "fee" and numbers[field] <= 0:
                reasons.append(f"non_positive_{field}")
        except ValueError:
            reasons.append("unparseable_number")
    anomalies = [Anomaly(source, reason) for reason in dict.fromkeys(reasons)]
    if anomalies:
        return None, anomalies
    return Trade(source, executed_at, ticker, side, numbers["quantity"],
                 numbers["price"], currency, numbers["fee"]), []


def read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            return data.decode("cp1252")
        except UnicodeDecodeError as exc:
            raise LedgerError(f"{path.name}: expected UTF-8 or Windows-1252") from exc


def read_csv(path: Path, broker: str) -> tuple[list[Trade], list[Anomaly]]:
    text = read_text(path)
    lines = text.splitlines(keepends=True)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter="," if broker == "A" else ";", strict=True)
    try:
        header = [cell.strip() for cell in next(reader)]
    except (StopIteration, csv.Error) as exc:
        raise LedgerError(f"{path.name}: missing or malformed header") from exc
    mapping = CSV_FIELDS[broker]
    required = {column for key, column in mapping.items() if key != "fee"}
    if not required.issubset(header) or len(set(header)) != len(header):
        raise LedgerError(f"{path.name}: missing required or duplicate column names")
    trades, anomalies = [], []
    while True:
        start = reader.line_num + 1
        try:
            cells = next(reader)
            malformed = False
        except StopIteration:
            break
        except csv.Error:
            cells, malformed = [], True
        raw = "".join(lines[start - 1:reader.line_num]).rstrip("\r\n")
        if not raw.strip():
            continue
        source = Source(broker, path.name, start, raw)
        if len(cells) == len(header) - 1 and header[-1] == mapping["fee"]:
            cells.append("")  # an omitted trailing fee is also a missing fee
        if malformed or len(cells) != len(header):
            anomalies.append(Anomaly(source, "unparseable_number"))
            continue
        row = dict(zip(header, cells))
        values = {key: row.get(column) for key, column in mapping.items()}
        if broker == "A":
            values["currency"] = "USD"
        trade, problems = normalize(source, values)
        anomalies.extend(problems)
        if trade:
            trades.append(trade)
    return trades, anomalies


def json_children(text: str):
    """Yield (key/index, verbatim value) from an already validated container.

    JSONDecoder finds token boundaries, including strings containing braces.
    This preserves original fill whitespace, number spellings and key order.
    """
    decoder = json.JSONDecoder()
    pos = len(text) - len(text.lstrip())
    is_object = text[pos] == "{"
    pos += 1
    index = 0
    while True:
        while text[pos].isspace():
            pos += 1
        if text[pos] in "]}":
            return
        key = index
        if is_object:
            key, pos = decoder.raw_decode(text, pos)
            while text[pos].isspace():
                pos += 1
            pos += 1  # colon
            while text[pos].isspace():
                pos += 1
        start = pos
        _, pos = decoder.raw_decode(text, pos)
        yield key, text[start:pos]
        index += 1
        while text[pos].isspace():
            pos += 1
        if text[pos] == ",":
            pos += 1


def read_json(path: Path) -> tuple[list[Trade], list[Anomaly]]:
    text = read_text(path)
    try:
        document = json.loads(text, parse_float=Decimal)
        if not isinstance(document, dict) or not isinstance(document.get("orders"), list):
            raise LedgerError(f"{path.name}: expected an object containing an orders array")
        orders_raw = dict(json_children(text))["orders"]
        trades, anomalies = [], []
        source_row = 0
        for _, order_raw in json_children(orders_raw):
            order = json.loads(order_raw, parse_float=Decimal)
            if not isinstance(order, dict) or not isinstance(order.get("fills"), list):
                raise LedgerError(f"{path.name}: each order must contain a fills array")
            fills_raw = dict(json_children(order_raw))["fills"]
            for _, raw in json_children(fills_raw):
                source_row += 1
                fill = json.loads(raw, parse_float=Decimal)
                source = Source("C", path.name, source_row, raw)
                if not isinstance(fill, dict):
                    anomalies.append(Anomaly(source, "unparseable_number"))
                    continue
                values = {"date": fill.get("executed_at"), "ticker": order.get("symbol"),
                          "side": order.get("side"), "currency": order.get("currency"),
                          **{key: fill.get(key) for key in ("quantity", "price", "fee")}}
                trade, problems = normalize(source, values)
                anomalies.extend(problems)
                if trade:
                    trades.append(trade)
        return trades, anomalies
    except (json.JSONDecodeError, IndexError, KeyError) as exc:
        raise LedgerError(f"{path.name}: malformed JSON: {exc}") from exc


def read_inputs(folder: Path) -> tuple[list[Trade], list[Anomaly]]:
    trades, anomalies = [], []
    for broker, name in (("A", "broker_a.csv"), ("B", "broker_b.csv"), ("C", "broker_c.json")):
        path = folder / name
        rows, problems = read_json(path) if broker == "C" else read_csv(path, broker)
        trades.extend(rows)
        anomalies.extend(problems)
    return trades, anomalies
