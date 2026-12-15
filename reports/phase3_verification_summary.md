# Phase 3 — Verification Summary

These are the measured results of the synthetic data generation phase. The generated datasets themselves are not committed: `data/raw/` is gitignored. The full report of the verified run is in [`phase3_generation_report.json`](phase3_generation_report.json).

## Run

| Item | Value |
|---|---|
| Date | 2026-12-14 |
| Environment | Windows, PowerShell, project `.venv` |
| Versions | Python 3.13.12, duckdb 2.0.1, numpy 2.5.5, pandas 3.1.2, openpyxl 3.1.5 |
| Seed / reference date | 42 / 2026-11-30 |
| Procedure | `python src/generate_data.py`, verify, then the same two steps again |
| Result | Run 1: **46/46 checks passed**. Run 2: **47/47 passed** (run 1 checks + rerun comparison) |

## Record counts

| Entity | Target | Clean | Raw (in file) | Difference raw vs clean |
|---|---:|---:|---:|---|
| Customers | ~30,000 | 30,000 | 30,600 | +600 older duplicates |
| Accounts | ~45,000 | 45,800 | 45,825 | +25 orphan accounts |
| Cards | ~35,000 | 34,738 | 34,738 | — |
| Mortgages | ~6,000 | 6,031 | 6,031 | — |
| Investments | ~9,000 | 8,999 | 8,999 | — |
| Transactions | 1,000,000 | 1,000,000 | 1,002,500 | +2,500 exact duplicates |
| Customer ID mapping | — | — | 600 | — |

## Injected data quality issues (recounted from the files)

| Issue | Measured count |
|---|---|
| A — Identifier formats | customers `CUST-<id>` (30,600 rows); accounts zero-padded `000123` (45,825); cards plain `123` (34,738); legacy `RB-xxxxx` IDs in 120 mortgages and 178 investments, all present in the 600-row mapping file |
| B — Duplicates | 600 older customer duplicates (600 customers, 45 with a different canton); 2,500 exact duplicate transactions |
| C — Product labels | 5,499 non-standard `account_type` values; 2,779 non-standard `card_type` values |
| D — Missing values | 918 customer records without `segment`; no other missing values in any source |
| E — Referential integrity | 25 orphan accounts, none with transactions; no other orphan references |
| F — Date formats | `relationship_start_date`: 22,950 ISO / 7,650 `DD.MM.YYYY`; `opening_date`: 27,495 `DD.MM.YYYY` / 18,330 ISO |

## What was checked

`scripts/verify_phase3.py` re-reads every output file independently of the generator:

1. **Files and formats**: all seven files exist. The DuckDB database contains exactly the `mortgages` and `investments` tables, and the Parquet file is readable with the expected types (DECIMAL amounts, DATE dates).
2. **Counts**: the record counts in each file equal the report. Clean counts are within 5% of the targets.
3. **Issues**: every category A–F is recounted from the raw data and compared with the report, value by value. For example, the counts per legacy label must match exactly.
4. **Relational and financial constraints on the raw files**: no referential integrity problems other than the 25 injected orphans. Mortgage LTV is between 0.403 and 0.797. Every maturity falls after origination and after the reference date. Transactions fall after the account opening date and between 2024-12-01 and 2026-11-30. Amount signs are consistent by category.
5. **Statistical coherence** (Spearman rank correlations): income vs. total account balance **0.611**; income vs. AUM **0.749**. Median income by segment: Retail CHF 73,300, Affluent CHF 138,200, Private Banking CHF 213,000. Credit card ownership: 25% / 56% / 79% by segment.

The clean data was also validated inside the generator before any issues were injected (`validate_clean_data`). Otherwise both runs would have stopped with an error.

## Reproducibility: what was and was not checked

**Checked:** after the second generator run, the script compared a SHA-256 fingerprint (truncated) of the second run with the first. The fingerprint covers the parsed content of every table: all columns of customers, accounts, cards, mapping, mortgages, investments and transactions; the full generation report; and the record counts. All matched. This shows that a rerun deletes and recreates the outputs without accumulating records, and produces identical data.

**Not checked:**
- **Byte-level file identity.** The Excel file differed by 1 byte between runs, because openpyxl writes a timestamp into the file metadata.
- **Reproducibility across machines or library versions.** Both runs used the same environment.

## Changes after the verified run

- The generator's `B_duplicates_with_changed_canton` counter now counts actual canton changes, instead of rows selected for reassignment, because a redrawn canton can equal the original. The generated data is unaffected. Both an independent recount of `customers.xlsx` and a rerun of the fixed injection logic give **45**, the same value as reported. The fixed code was also run in a separate Linux sandbox (numpy 2.5.3, pandas 3.0.5, with the DuckDB writers stubbed out). The report it produced had the same JSON content as the verified Windows report.
- The verification script was moved from `scratch/` to `scripts/verify_phase3.py`. It gained one check (an independent recount of canton changes), an optional log path and a non-zero exit code on failure. The updated script was later run on Windows: **48/48 checks passed**, including the canton recount (45) and the rerun comparison against the previous run's fingerprint (log: `data/raw/phase3_verification.json`, not committed).
