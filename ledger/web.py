"""Small transport adapter; accounting is shared with the CLI."""

import base64
import binascii
import csv
import io
import tempfile
from decimal import localcontext
from pathlib import Path

from .accounting import deduplicate, fifo
from .fx import convert
from .output import write_outputs
from .parsing import read_inputs

INPUT_FILES = ("broker_a.csv", "broker_b.csv", "broker_c.json")
OUTPUT_FILES = ("ledger.csv", "pnl.csv", "anomalies.csv")
MAX_FILE_BYTES = 500_000


def results(folder: Path) -> dict:
    files = {name: (folder / name).read_text(encoding="utf-8") for name in OUTPUT_FILES}
    tables = {name.removesuffix(".csv"): list(csv.DictReader(io.StringIO(text))) for name, text in files.items()}
    return {"files": files, "tables": tables}


def process_upload(payload: dict) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), dict):
        raise ValueError("Choose all three broker exports.")
    files = payload["files"]
    if set(files) != set(INPUT_FILES):
        raise ValueError("Expected broker_a.csv, broker_b.csv and broker_c.json.")
    decoded = {}
    for name in INPUT_FILES:
        value = files[name]
        if not isinstance(value, str) or len(value) > (MAX_FILE_BYTES + 2) // 3 * 4:
            raise ValueError(f"{name}: file must be at most 500 KB.")
        try:
            data = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError(f"{name}: invalid file encoding.") from exc
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"{name}: file must be at most 500 KB.")
        decoded[name] = data
    with tempfile.TemporaryDirectory(prefix="trade-ledger-") as temporary, localcontext() as context:
        context.prec = 50
        folder = Path(temporary)
        for name, data in decoded.items():
            (folder / name).write_bytes(data)
        trades, anomalies = read_inputs(folder)
        trades, duplicates = deduplicate(trades)
        converted = convert(trades)
        positions, oversells = fifo(converted)
        output = folder / "output"
        write_outputs(output, converted, positions, anomalies + duplicates + oversells)
        return results(output)
