import argparse
import sys
from decimal import localcontext
from pathlib import Path

from .accounting import deduplicate, fifo
from .fx import convert
from .models import LedgerError
from .output import write_outputs
from .parsing import read_inputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge broker trades, convert ECB FX, and calculate FIFO P&L.")
    parser.add_argument("--input", type=Path, required=True, help="folder with all three broker exports")
    parser.add_argument("--out", type=Path, required=True, help="destination folder for the three CSV files")
    args = parser.parse_args(argv)
    try:
        with localcontext() as context:
            context.prec = 50
            trades, anomalies = read_inputs(args.input)
            trades, duplicates = deduplicate(trades)
            converted = convert(trades)
            positions, oversells = fifo(converted)
            anomalies.extend(duplicates)
            anomalies.extend(oversells)
            # All parsing, FX and accounting finish before opening any output.
            write_outputs(args.out, converted, positions, anomalies)
        print(f"Wrote {len(trades)} trades, {len(positions)} tickers, {len(anomalies)} anomalies to {args.out}")
        return 0
    except (LedgerError, OSError, ArithmeticError) as exc:
        print(f"ledger: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
