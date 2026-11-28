"""Prepare the demo from committed results; never fetch FX during a build."""
import json
import shutil
from pathlib import Path

from ledger.web import INPUT_FILES, results

ROOT = Path(__file__).resolve().parents[1]
public = ROOT / "public"
public.mkdir(exist_ok=True)
(public / "sample.json").write_text(json.dumps(results(ROOT / "output")), encoding="utf-8")
sample = public / "sample-inputs"
sample.mkdir(exist_ok=True)
for name in INPUT_FILES:
    shutil.copyfile(ROOT / "data" / name, sample / name)
print("Prepared sample ledger and original input downloads.")
