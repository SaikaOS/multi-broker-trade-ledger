import contextlib
import csv
import io
import json
import tempfile
import unittest
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from ledger.__main__ import main
from ledger.accounting import deduplicate, fifo
from ledger.fx import FXRates, convert, fetch_json
from ledger.models import ConvertedTrade, LedgerError, Source, Trade
from ledger.output import LEDGER_COLUMNS, plain, rounded
from ledger.parsing import normalize, number, read_csv, read_inputs, read_json, timestamp

ROOT = Path(__file__).resolve().parents[1]
D = Decimal
BASE = datetime(2026, 4, 1, tzinfo=timezone.utc)


def trade(row=1, side="BUY", quantity="1", price="10", fee="0", broker="A", seconds=0,
          ticker="AAPL", currency="USD"):
    return Trade(Source(broker, f"broker_{broker.lower()}.csv", row, f"raw-{row}"),
                 BASE + timedelta(seconds=seconds), ticker, side, D(quantity), D(price), currency, D(fee))


def converted(t, rate="1"):
    return ConvertedTrade(t, D(rate), t.executed_at.date())


class ParsingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def write(self, name, text, encoding="utf-8"):
        path = self.folder / name
        path.write_bytes(text.encode(encoding))
        return path

    def test_bom_blank_lines_physical_rows_and_missing_fee(self):
        path = self.write("broker_a.csv", "\ufeffDate,Symbol,Side,Quantity,Price,Commission\n"
                          "\n   \n04/01/2026, aapl , b ,1.25,10.50,\n"
                          "04/02/2026,AAPL,SELL,0,10,1\n")
        trades, anomalies = read_csv(path, "A")
        self.assertEqual(len(trades), 1)
        self.assertEqual((trades[0].trade_id, trades[0].ticker, trades[0].side, trades[0].fee),
                         ("A-4", "AAPL", "BUY", D(0)))
        self.assertEqual(trades[0].source.raw, "04/01/2026, aapl , b ,1.25,10.50,")
        self.assertEqual([(a.source.source_row, a.reason) for a in anomalies], [(5, "non_positive_quantity")])

    def test_european_numbers_encoding_and_suffix(self):
        path = self.write("broker_b.csv", "Trade Date;Instrument;Direction;Quantity;Price;Currency;Fee\r\n"
                          "01.04.2026; sap.de ;Sell;1,5;1\u00a0179,46; eur ;2,50\r\n", "cp1252")
        trades, anomalies = read_csv(path, "B")
        self.assertFalse(anomalies)
        self.assertEqual((trades[0].quantity, trades[0].price, trades[0].fee), (D("1.5"), D("1179.46"), D("2.50")))
        self.assertEqual((trades[0].ticker, trades[0].currency, trades[0].side), ("SAP", "EUR", "SELL"))

    def test_omitted_trailing_fee_defaults_to_zero(self):
        path = self.write("broker_a.csv", "Date,Symbol,Side,Quantity,Price,Commission\n"
                          "04/01/2026,AAPL,BUY,1,10\n")
        trades, problems = read_csv(path, "A")
        self.assertFalse(problems)
        self.assertEqual(trades[0].fee, D(0))

    def test_numbers_reject_corruption_and_nonfinite_values(self):
        for value in ("1O", "NaN", "Infinity", "1_000", "12,34", "", True, D("NaN")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                number(value)
        self.assertEqual(number("1,234.50"), D("1234.50"))
        self.assertEqual(number("1\u202f234,50", True), D("1234.50"))
        self.assertEqual(number(D("1.25"), True), D("1.25"))

    def test_dates_validate_calendar_and_utc_rollover(self):
        self.assertEqual(timestamp("2026-05-05T00:40:00+02:00", "C"),
                         datetime(2026, 5, 4, 22, 40, tzinfo=timezone.utc))
        for value, broker in (("13/45/2026", "A"), ("29.02.2026", "B"),
                              ("2026-04-01T12:00:00", "C"), ("2026-04-01", "C"),
                              ("2026-04-01T12:00:00+02:60", "C")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                timestamp(value, broker)

    def test_every_invalid_field_is_reported_with_allowed_reasons(self):
        result, problems = normalize(Source("A", "a.csv", 2, "original"),
                                     {"date": "bad", "ticker": " ", "side": "hold", "currency": "XYZ",
                                      "quantity": "-1", "price": "0", "fee": "NaN"})
        self.assertIsNone(result)
        self.assertEqual({p.reason for p in problems}, {"bad_date", "missing_ticker", "bad_side",
                         "unknown_currency", "non_positive_quantity", "non_positive_price", "unparseable_number"})

    def test_json_fill_numbering_exact_raw_and_decimal_precision(self):
        raw = '{ "executed_at": "2026-05-05T00:40:00+02:00", "quantity": "1O", "price": 1.2300 }'
        valid = '{"executed_at":"2026-04-01T00:00:00Z","quantity":"2","price":0.1234567890123456789012345}'
        path = self.write("broker_c.json", '{"orders":[{"symbol":"aapl","side":"b","currency":"usd",'
                          '"fills":[' + valid + ']},{"symbol":"aapl","side":"s","currency":"usd",'
                          '"fills":[' + raw + ',' + valid + ']}]}')
        trades, problems = read_json(path)
        self.assertEqual([t.trade_id for t in trades], ["C-1", "C-3"])
        self.assertEqual(trades[0].price, D("0.1234567890123456789012345"))
        self.assertEqual((problems[0].source.source_row, problems[0].source.raw), (2, raw))
        self.assertEqual(problems[0].reason, "unparseable_number")

    def test_csv_multiline_record_uses_first_physical_line(self):
        path = self.write("broker_a.csv", 'Date,Symbol,Side,Quantity,Price\n'
                          '04/01/2026,"AAPL\n",BUY,1,10\n\n04/02/2026,AAPL,BUY,2,11\n')
        trades, problems = read_csv(path, "A")
        self.assertFalse(problems)
        self.assertEqual([t.source.source_row for t in trades], [2, 5])
        self.assertIn('\n",BUY', trades[0].source.raw)

    def test_bad_csv_structure_is_reported_and_bad_header_fails(self):
        path = self.write("broker_a.csv", "Date,Symbol,Side,Quantity,Price\n04/01/2026,AAPL,BUY,1,10,extra\n")
        trades, problems = read_csv(path, "A")
        self.assertFalse(trades)
        self.assertEqual(problems[0].reason, "unparseable_number")
        path.write_text("Date,Symbol\n")
        with self.assertRaises(LedgerError):
            read_csv(path, "A")

    def test_malformed_json_fails_instead_of_silently_dropping_fills(self):
        for text in ('{"orders":[', '{"orders":[{"fills":{}}]}', '{"orders":{}}'):
            with self.subTest(text=text), self.assertRaises(LedgerError):
                read_json(self.write("broker_c.json", text))


class DeduplicationTests(unittest.TestCase):
    def test_inclusive_one_second_and_no_chained_deduplication(self):
        trades = [trade(1), trade(2, seconds=1), trade(3, seconds=2), trade(4, seconds=2)]
        kept, problems = deduplicate(trades)
        self.assertEqual([t.trade_id for t in kept], ["A-1", "A-3"])
        self.assertEqual([a.source.source_row for a in problems], [2, 4])

    def test_first_source_row_wins_even_if_later_in_time(self):
        kept, problems = deduplicate([trade(2, seconds=1), trade(3)])
        self.assertEqual([t.trade_id for t in kept], ["A-2"])
        self.assertEqual(problems[0].source.source_row, 3)

    def test_key_includes_broker_but_excludes_currency_and_fee(self):
        kept, problems = deduplicate([trade(1), trade(1, broker="B"),
                                      trade(2, fee="9", currency="EUR")])
        self.assertEqual([t.trade_id for t in kept], ["A-1", "B-1"])
        self.assertEqual(len(problems), 1)

    def test_ledger_sort_uses_plain_string_trade_ids(self):
        kept, _ = deduplicate([trade(2), trade(10, price="11"), trade(1, seconds=-1, price="12")])
        self.assertEqual([t.trade_id for t in kept], ["A-1", "A-10", "A-2"])

    def test_sort_matches_serialized_second_precision(self):
        kept, _ = deduplicate([trade(2, seconds=0.1), trade(10, seconds=0.9, price="11")])
        self.assertEqual([t.trade_id for t in kept], ["A-10", "A-2"])


class FIFOTests(unittest.TestCase):
    def test_partial_lots_across_brokers_and_all_fees(self):
        ledger = [converted(trade(1, quantity="2", price="10", fee="1")),
                  converted(trade(2, quantity="3", price="20", fee="2", broker="B")),
                  converted(trade(3, side="SELL", quantity="4", price="30", fee="3", broker="C"))]
        positions, problems = fifo(ledger)
        p = positions[0]
        self.assertFalse(problems)
        self.assertEqual((p.buys, p.sells, p.quantity_bought, p.quantity_sold, p.open_quantity),
                         (2, 1, D(5), D(4), D(1)))
        self.assertEqual((p.realized_pnl_usd, p.fees_usd), (D(54), D(6)))

    def test_oversell_unmatched_quantity_does_not_become_a_short(self):
        ledger = [converted(trade(1, quantity="2", price="10", fee="1")),
                  converted(trade(2, side="SELL", quantity="5", price="20", fee="2")),
                  converted(trade(3, quantity="3", price="15", fee="1"))]
        positions, problems = fifo(ledger)
        self.assertEqual((positions[0].quantity_sold, positions[0].open_quantity, positions[0].realized_pnl_usd),
                         (D(5), D(3), D(16)))
        self.assertEqual([(a.source.source_row, a.reason) for a in problems], [(2, "sell_exceeds_holdings")])

    def test_sell_before_any_buy_still_pays_full_fee(self):
        positions, problems = fifo([converted(trade(side="SELL", quantity="5", fee="2"))])
        self.assertEqual((positions[0].realized_pnl_usd, positions[0].open_quantity), (D(-2), D(0)))
        self.assertEqual(len(problems), 1)

    def test_fx_and_rounding_are_not_applied_per_lot(self):
        ledger = [converted(trade(1, quantity="100", price="1"), "1.000049"),
                  converted(trade(2, side="SELL", quantity="100", price="1"), "1.000051")]
        positions, _ = fifo(ledger)
        self.assertEqual(positions[0].realized_pnl_usd, D("0.000200"))
        self.assertEqual(rounded(positions[0].realized_pnl_usd, 2), "0.00")


class FXTests(unittest.TestCase):
    def test_cross_rates_and_weekend_holiday_fallback(self):
        rates = FXRates({"2026-04-02": {"USD": "1.2", "PLN": "4", "CHF": "0.9", "GBP": "0.8"},
                         "2026-04-07": {"USD": "1.3", "PLN": "4"}})
        for day in (date(2026, 4, 3), date(2026, 4, 4), date(2026, 4, 6)):
            self.assertEqual(rates.lookup(day, "PLN"), (D("0.3"), date(2026, 4, 2)))
        self.assertEqual(rates.lookup(date(2026, 4, 6), "GBP"), (D("1.5"), date(2026, 4, 2)))
        self.assertEqual(rates.lookup(date(2026, 4, 6), "EUR"), (D("1.2"), date(2026, 4, 2)))
        self.assertEqual(rates.lookup(date(2026, 4, 6), "USD"), (D(1), date(2026, 4, 6)))
        with self.assertRaises(LedgerError):
            rates.lookup(date(2026, 4, 1), "EUR")

    @patch("ledger.fx.fetch_json")
    def test_one_range_request_and_utc_date(self, fetch):
        fetch.return_value = {"base": "EUR", "rates": {"2026-05-04": {"USD": D("1.2"), "GBP": D("0.8")}}}
        t = trade(currency="GBP")
        t = Trade(t.source, timestamp("2026-05-05T00:40:00+02:00", "C"), t.ticker,
                  t.side, t.quantity, t.price, t.currency, t.fee)
        rows = convert([t, t, trade(2)])
        self.assertEqual(fetch.call_count, 1)
        self.assertIn("..2026-05-04?", fetch.call_args.args[0])
        self.assertEqual((rows[0].fx_rate, rows[0].fx_date), (D("1.5"), date(2026, 5, 4)))

    @patch("ledger.fx.fetch_json")
    def test_usd_only_uses_no_http(self, fetch):
        self.assertEqual(convert([trade()])[0].fx_rate, D(1))
        self.assertEqual(convert([]), [])
        fetch.assert_not_called()

    @patch("ledger.fx.fetch_json")
    def test_long_closure_uses_at_most_two_calls(self, fetch):
        fetch.side_effect = [{"base": "EUR", "rates": {}},
                             {"base": "EUR", "date": "2026-03-01", "rates": {"USD": D("1.2")}}]
        self.assertEqual(convert([trade(currency="EUR")])[0].fx_date, date(2026, 3, 1))
        self.assertEqual(fetch.call_count, 2)

    @patch("ledger.fx.fetch_json")
    def test_invalid_rates_and_future_seed_fail(self, fetch):
        for rate in ("0", "-1", "NaN", "Infinity", "bad"):
            with self.subTest(rate=rate), self.assertRaises(LedgerError):
                FXRates({"2026-04-01": {"USD": rate}})
        fetch.side_effect = [{"base": "EUR", "rates": {}},
                             {"base": "EUR", "date": "2026-04-02", "rates": {"USD": 1}}]
        with self.assertRaises(LedgerError):
            convert([trade(currency="EUR")])

    @patch("ledger.fx.urlopen")
    def test_http_timeout_is_a_clear_error(self, open_url):
        open_url.side_effect = TimeoutError("timed out")
        with self.assertRaisesRegex(LedgerError, "FX request failed"):
            fetch_json("https://example.invalid")


class IntegrationTests(unittest.TestCase):
    @patch("ledger.fx.fetch_json")
    def test_committed_outputs_match_archived_real_ecb_response(self, fetch):
        fetch.return_value = json.loads((ROOT / "tests/fixtures/ecb_rates.json").read_text(), parse_float=D)
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--input", str(ROOT / "data"), "--out", tmp]), 0)
            for name in ("ledger.csv", "pnl.csv", "anomalies.csv"):
                with self.subTest(file=name):
                    self.assertEqual((Path(tmp) / name).read_bytes(), (ROOT / "output" / name).read_bytes())
        self.assertEqual(fetch.call_count, 1)

    def test_supplied_input_counts_and_specific_anomalies(self):
        trades, problems = read_inputs(ROOT / "data")
        self.assertEqual(len(trades), 165)
        self.assertEqual(len(problems), 7)
        kept, duplicates = deduplicate(trades)
        self.assertEqual(len(kept), 159)
        self.assertEqual(len(duplicates), 6)
        self.assertEqual({a.source.source_row for a in duplicates if a.source.broker == "C"}, {7, 9, 10})

    @patch("ledger.fx.fetch_json")
    def test_cli_writes_exact_schemas_and_is_reproducible(self, fetch):
        fetch.return_value = {"base": "EUR", "rates": {"2026-03-31": {"USD": D("1.2"), "PLN": D(4),
                                                                 "CHF": D("0.9"), "GBP": D("0.8")}}}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "output"
            for _ in range(2):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(main(["--input", str(ROOT / "data"), "--out", str(folder)]), 0)
                current = {p.name: p.read_bytes() for p in folder.iterdir()}
                if _ == 0:
                    original = current
                else:
                    self.assertEqual(original, current)
            with (folder / "ledger.csv").open(newline="") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(reader.fieldnames, LEDGER_COLUMNS)
                rows = list(reader)
            self.assertEqual(len(rows), 159)
            self.assertEqual(rows, sorted(rows, key=lambda r: (r["executed_at_utc"], r["trade_id"])))
            with (folder / "pnl.csv").open(newline="") as stream:
                positions = {r["ticker"]: r for r in csv.DictReader(stream)}
            self.assertEqual(positions["TSLA"]["open_quantity"], "25.00")
            self.assertEqual(positions["TSLA"]["quantity_sold"], "60.00")
            self.assertEqual(positions["TSLA"]["realized_pnl_usd"], "196.71")
            with (folder / "anomalies.csv").open(newline="") as stream:
                problems = list(csv.DictReader(stream))
            self.assertEqual(len(problems), 14)
            self.assertEqual(Counter(a["reason"] for a in problems)["sell_exceeds_holdings"], 1)
            self.assertEqual(set(current), {"ledger.csv", "pnl.csv", "anomalies.csv"})

    @patch("ledger.fx.fetch_json", side_effect=LedgerError("network unavailable"))
    def test_fx_failure_preserves_existing_outputs(self, fetch):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "ledger.csv"
            path.write_text("previous result")
            with contextlib.redirect_stderr(io.StringIO()) as error:
                self.assertEqual(main(["--input", str(ROOT / "data"), "--out", tmp]), 1)
            self.assertIn("network unavailable", error.getvalue())
            self.assertEqual(path.read_text(), "previous result")
            self.assertFalse((folder / "pnl.csv").exists())

    def test_missing_input_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(main(["--input", tmp, "--out", tmp]), 1)
            self.assertIn("broker_a.csv", error.getvalue())

    def test_output_rounding_plain_numbers_and_negative_zero(self):
        self.assertEqual(plain(D("1234.5000")), "1234.5")
        self.assertEqual(plain(D("1E+3")), "1000")
        self.assertEqual(rounded(D("1.23445"), 4), "1.2345")
        self.assertEqual(rounded(D("-0.00001"), 2), "0.00")


if __name__ == "__main__":
    unittest.main()
