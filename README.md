# [Multi-broker trade ledger](https://multi-broker-trade-ledger.vercel.app)
Python 3.11+; standard library only (no install step).
```sh
python -m ledger --input data/ --out output/
python -m unittest discover -s tests -v
```
The CLI fetches historical ECB FX from Frankfurter; network access is required.
Outputs: `ledger.csv`, `pnl.csv`, `anomalies.csv`.
See `NOTES.md` for assumptions and limitations.
Python needs trusted HTTPS CA certificates; `SSL_CERT_FILE` can override its CA path.
