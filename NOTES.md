# Implementation notes

Work performed 2026-11-28, approximately 15:50–16:00 Asia/Almaty.
Time spent: approximately 10 minutes with AI assistance, within the 3-hour limit.

## Decisions

- Original input files are preserved in `data/` for reproducibility.
- No third-party runtime or test dependencies.
- Inputs are visited A, B, C, in original record order. For duplicates, “first” means
  first valid source record encountered, before ledger sorting. Only kept rows can
  cause later duplicates; one-second proximity is inclusive and not transitive.
- Duplicate identity deliberately excludes currency and fee, as specified. Side
  aliases are case-insensitive BUY/B and SELL/S. Suffixes start at the first dot.
- UTF-8 with optional BOM is preferred; Windows-1252 is the fallback. CSV blank
  lines count toward physical numbering but are not trades or anomalies. A quoted
  multiline record uses its first physical line as `source_row`.
- Missing fee columns, empty fees, and omitted trailing fee cells become zero.
  Negative fees are allowed as rebates; the task only forbids nonpositive price/quantity.
- Each distinct invalid-field reason is emitted, so one record can produce several
  anomalies. Unreadable numbers and malformed record shapes use `unparseable_number`.
  A broken file/header/JSON container is a fatal CLI error; inventing fill numbers or
  an unsupported anomaly reason would conceal missing records.
- CSV raw text excludes the record-ending newline. JSON raw text is the verbatim
  fill object, preserving whitespace and numeric spellings. Order-level side,
  symbol and currency are read from the order; execution fields come from the fill.
- Timestamp offsets are mandatory for C. Date-only A/B trades are UTC midnight.
  Subseconds, if present, are retained for duplicate timing and truncated when
  writing timestamps; ledger/FIFO ordering uses that written precision, then string ID.
- All amounts use Decimal (50-digit arithmetic in the CLI). No amounts are quantized
  during matching or conversion. Output uses ROUND_HALF_UP; all P&L numeric totals
  have two decimals, while BUY/SELL row counts remain integers.
- Oversells consume available lots only, retain all sell quantity and all fees,
  and never create short lots or borrow from future buys. Buy fees on open lots
  are deducted immediately, following the task's formula.

## FX and reproducibility

- ECB native EUR-base rates are fetched from the requested Frankfurter v1 API.
  USD per unit is USD/EUR divided by currency/EUR, avoiding an already rounded
  USD-base cross rate. EUR uses USD/EUR directly; USD uses exactly one.
- A single range request covers all non-USD dates/currencies, with a 14-day
  lookback. If coverage is still missing, one historical seed request retrieves
  the latest earlier publication. The hard maximum is two HTTP calls per run;
  USD-only/empty inputs make zero calls. Rates are reused in memory. No retries.
- Lookups never use a future date. API/network/coverage errors abort before output
  files are opened, rather than silently dropping otherwise valid trades.
- `tests/fixtures/ecb_rates.json` is the original response retrieved on 2026-11-28
  from [this exact range URL](https://api.frankfurter.dev/v1/2026-03-18..2026-05-29?base=EUR&symbols=CHF%2CGBP%2CPLN%2CUSD).
  The offline integration test recreates and compares all three committed outputs
  byte for byte. Unit-test FX examples are separate synthetic fixtures.
- This host's framework Python lacks configured CA certificates. Live verification
  used `SSL_CERT_FILE=/etc/ssl/cert.pem`; TLS verification remained enabled.

## Results and validation

- 172 source trades/fills: 7 invalid, 6 duplicates, 159 ledger trades, 10 tickers.
- 14 anomaly entries in total: the above 13 dropped records plus C fill 13's TSLA
  oversell (50 sold, only 30 held). TSLA ends with 25 open shares, not 5.
- Tests cover parsing, physical numbering, exact raw fills, all validation reasons,
  duplicate boundaries, string sorting, FIFO across brokers, oversells, FX holidays,
  UTC date changes, request bounds, rounding, output schemas, and error exits.
- All 31 tests passed on Python 3.11.15 and 3.13.5. A live Python 3.11 CLI run
  produced the committed files in one HTTP request. README is exactly 10 lines.

## What I would do next

- Add a persisted, opt-in FX cache with provenance for offline CLI reruns, and CI.
- Stage output files and replace them after successful writes; current calculation
  failures preserve existing outputs, but a disk error during writing can leave a
  partially updated output directory.
- Stream very large exports and use a bounded duplicate index; current adapters
  read each file into memory, appropriate for these small take-home inputs.
- Discuss ticker classes containing dots, multiple security types, and opening
  inventory before extending the task's simple suffix/FIFO model.

## Web deployment follow-up

- Added at the user's request after completing the CLI: a static dashboard and
  Vercel Python Function at `/api/ledger`, reusing the existing accounting modules.
  Live site: https://multi-broker-trade-ledger.vercel.app
- The demo is built from committed outputs, with no FX call on page load. Uploaded
  files run the same parser/deduplication/FX/FIFO pipeline as the CLI and return all
  three CSVs. Requests use isolated temporary folders that are removed afterward;
  there is no application database or retained upload storage.
- Web uploads are limited to the three expected files, 500 KB each. Transport uses
  base64 to preserve original BOM/Windows-1252 bytes. Results have no-store headers,
  raw text is rendered with textContent, and the UI previews at most 500 filtered
  rows while downloads contain all rows. FX needs outbound network access.
- Deployment: `npx vercel@latest --prod` after linking the Vercel project. Its build
  command is `python3 -m tools.build_web`; the CLI remains dependency-free.
- Added seven transport/HTTP tests (38 total) and checked the tabs and anomaly
  search in the browser. A real upload on the production site returned 159 trades
  and 14 anomalies, and its downloaded pnl.csv matched the CLI output byte for byte.
  Further production work: rate limiting and background
  jobs for larger exports; the web interface is a small take-home demonstration.
