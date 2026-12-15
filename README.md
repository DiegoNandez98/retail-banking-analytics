# Retail Banking Analytics with DuckDB

> **All data is synthetic.** It describes no real customer or financial institution. This is an independent personal project, not work for a bank.

## 1. Project Overview

A simulated Swiss universal bank keeps its retail data in four legacy formats: a CRM Excel file, Microsoft Access exports (simulated as CSV files), a legacy DuckDB database and a Parquet transaction extract. The sources disagree on IDs, labels and date formats, and contain duplicates and broken references. This project consolidates them into one reconciled DuckDB database (Python, SQL) and uses it for profitability, mortgage and funds transfer pricing (FTP) analysis.

## 2. Key Results

- **Scale:** 30,000 customers and 1,000,000 transactions consolidated from four data formats (Excel, CSV, DuckDB, Parquet).
- **Data quality:** 600 duplicate customer records and 2,500 duplicate transactions removed, legacy customer IDs reconciled through a mapping table, and 25 orphan accounts quarantined.
- **Pipeline:** reruns with unchanged sources took 3.02 and 4.64 seconds in two separate runs (unchanged files skipped, analytical tables rebuilt).
- **Performance:** 7.35x speedup with DuckDB over pandas on the most complex benchmark query. pandas was faster on the simple aggregation.
- **Analytics:** CHF 51.81m estimated annual contribution margin, which falls by CHF 21.9m for a +100 bp FTP shift (illustrative assumptions).

## 3. Architecture

```mermaid
flowchart LR
    S["Legacy sources<br/>Excel, CSV, DuckDB, Parquet"] -->|"SHA-256<br/>change detection"| R["raw"]
    R -->|"clean and validate"| ST["staging"]
    R -->|"orphans"| Q["quarantine"]
    ST --> M["marts<br/>Customer 360, profitability,<br/>mortgages, FTP sensitivity"]
```

`src/pipeline.py` runs ingestion, staging, marts and portfolio analysis in sequence. Ingestion uses one transaction per source file; staging, mart building and portfolio analysis each run in their own transaction.

## 4. Data Engineering

- **Ingestion:** each source is loaded into a `raw` layer with lineage columns. Its SHA-256 hash is compared with an ingestion log, and only changed files are reloaded. Staging and marts are full refreshes.
- **Data quality:**
  - Customer IDs in four formats (`CUST-123`, `000123`, `123`, legacy `RB-12345`) are unified into one integer key.
  - The latest version of each customer record is kept, and exact duplicate transactions are removed.
  - Legacy product labels are standardized and two date formats parsed.
  - Missing segments are kept as `Unknown` (904 customers), not imputed.
  - Accounts of nonexistent customers are quarantined with a rejection reason.
- **Rollback and reconciliation:**
  - Validation failures (duplicate keys, orphans, unmapped labels, reconciliation mismatches) roll back the current step.
  - Mart totals must match staging exactly, and raw account balances must equal valid plus quarantined account balances.
  - Ingestion rollback is tested in [src/test_ingestion.py](src/test_ingestion.py).

## 5. Financial Analytics

- **Customer 360:** one row per customer, combining products, balances, mortgage exposure, assets under management and transaction activity.
- **Customer profitability:**
  - Contribution margin = deposit and mortgage margins against a 1.00% FTP rate + fees − servicing costs.
  - The FTP rate and costs are illustrative assumptions; the result is an estimate, not net profit.
  - Private Banking customers (5% of the base) contribute CHF 21.4m, more than the 20,106 Retail customers (CHF 9.7m).

![Contribution margin by segment](docs/figures/profitability_by_segment.png)

- **Mortgage portfolio:** current LTV ranges from 40% to 80%, with an exposure-weighted average of 62.4%. 58% of the CHF 3.70bn exposure matures within three years.
- **FTP sensitivity:**
  - Parallel shifts of ±100 bp, with customer rates and balances held constant.
  - Mortgage exposure exceeds deposits by CHF 2.19bn, so each +100 bp lowers the contribution by CHF 21.9m.
  - A model sensitivity, not an interest rate risk stress test.

![FTP sensitivity](docs/figures/ftp_sensitivity.png)

## 6. Performance Benchmark

| Workload (1M transactions) | DuckDB | pandas | Faster |
|---|---:|---:|---|
| Simple aggregation | 40.9 ms | 31.7 ms | pandas 1.29x |
| Join and aggregation | 54.1 ms | 72.2 ms | DuckDB 1.33x |
| Complex monthly analytics | 35.8 ms | 263.3 ms | DuckDB 7.35x |

**Method:** both engines read the same Parquet files (I/O included), and their results were verified identical before timing. Each figure is the median of 10 alternating runs after a warm-up, on Windows 11 with 8 CPUs (DuckDB 2.0.1, pandas 3.1.2). Execution time only; one machine.

An independent benchmark run in a clean environment confirmed the same ranking, with a 7.79x DuckDB speedup on the most complex query. The table and figure show the original measurements.

![DuckDB vs pandas benchmark](docs/figures/benchmark_duckdb_vs_pandas.png)

## 7. Quick Start

Windows PowerShell, Python 3.13, run from the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

python src/generate_data.py      # synthetic sources -> data/raw/
python src/pipeline.py           # ingestion, staging, marts, portfolio analysis
python src/test_ingestion.py     # ingestion and rollback tests
python src/benchmark.py          # overwrites reports/benchmark.json
python src/generate_figures.py   # docs/figures/*.png
```

The complete sequence above, plus `scripts/verify_phase3.py` and a second pipeline run, was executed successfully in a fresh Python 3.13 virtual environment on Windows 11, with dependencies installed only from `requirements.txt`. All verification, reconciliation and ingestion tests passed, and all five figures were regenerated. All analytical results matched the reference values; the only three audit discrepancies concerned benchmark execution times, which vary between runs.

**More detail:** [docs/technical_documentation.md](docs/technical_documentation.md) covers the data model, data quality methodology, formulas, testing, all figures and limitations. Source definitions are in [docs/data_sources.md](docs/data_sources.md).

## Development Notes

To speed up development, the synthetic data generator, figures and documentation were built with Claude (Anthropic's AI assistant). The prompts are in [docs/prompts/](docs/prompts/).
