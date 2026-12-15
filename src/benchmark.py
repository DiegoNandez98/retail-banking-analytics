from pathlib import Path
from time import perf_counter
from statistics import median

import json
import platform
import os

import duckdb
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data/processed/banking.duckdb"
BENCH_DIR = ROOT / "data/processed/benchmark"
REPORT_PATH = ROOT / "reports/benchmark.json"

N_RUNS = 10


def prepare_data():

    BENCH_DIR.mkdir(parents=True, exist_ok=True)

    queries = {
        "customers": """
            SELECT customer_id, segment
            FROM staging.customers
        """,
        "accounts": """
            SELECT account_id, customer_id
            FROM staging.accounts
        """,
        "transactions": """
            SELECT
                transaction_id,
                account_id,
                transaction_date,
                CAST(amount * 100 AS BIGINT) AS amount_cents
            FROM staging.transactions
        """
    }

    with duckdb.connect(str(DB_PATH), read_only=True) as con:

        for name, query in queries.items():

            path = BENCH_DIR / f"{name}.parquet"

            path.unlink(missing_ok=True)

            sql_path = path.as_posix().replace("'", "''")

            con.execute(f"""
                COPY ({query})
                TO '{sql_path}'
                (FORMAT PARQUET)
            """)


def parquet_path(name):
    return (BENCH_DIR / f"{name}.parquet").as_posix()


def run_duckdb(con, test):

    t = parquet_path("transactions").replace("'", "''")
    a = parquet_path("accounts").replace("'", "''")
    c = parquet_path("customers").replace("'", "''")

    queries = {

        "aggregation": f"""
            SELECT
                account_id,
                SUM(ABS(amount_cents))::BIGINT AS volume
            FROM read_parquet('{t}')
            GROUP BY account_id
        """,

        "join": f"""
            SELECT
                c.customer_id,
                COUNT(*) AS n_transactions,
                SUM(t.amount_cents)::BIGINT AS net_flow
            FROM read_parquet('{t}') AS t
            JOIN read_parquet('{a}') AS a
                ON t.account_id = a.account_id
            JOIN read_parquet('{c}') AS c
                ON a.customer_id = c.customer_id
            GROUP BY c.customer_id
        """,

        "monthly_analytics": f"""
            SELECT
                c.segment,
                YEAR(t.transaction_date) * 100
                    + MONTH(t.transaction_date) AS month_key,
                COUNT(*) AS n_transactions,
                SUM(ABS(t.amount_cents))::BIGINT AS volume
            FROM read_parquet('{t}') AS t
            JOIN read_parquet('{a}') AS a
                ON t.account_id = a.account_id
            JOIN read_parquet('{c}') AS c
                ON a.customer_id = c.customer_id
            GROUP BY c.segment, month_key
        """
    }

    return con.execute(queries[test]).df()


def run_pandas(test):

    columns = ["account_id", "amount_cents"]

    if test == "monthly_analytics":
        columns.append("transaction_date")

    transactions = pd.read_parquet(
        parquet_path("transactions"),
        columns=columns
    )

    if test == "aggregation":

        transactions["volume"] = (
            transactions["amount_cents"].abs()
        )

        return (
            transactions
            .groupby("account_id", as_index=False)
            .agg(volume=("volume", "sum"))
        )

    accounts = pd.read_parquet(
        parquet_path("accounts")
    )

    customer_columns = ["customer_id"]

    if test == "monthly_analytics":
        customer_columns.append("segment")

    customers = pd.read_parquet(
        parquet_path("customers"),
        columns=customer_columns
    )

    merged = (
        transactions
        .merge(accounts, on="account_id")
        .merge(customers, on="customer_id")
    )

    if test == "join":

        return (
            merged
            .groupby("customer_id", as_index=False)
            .agg(
                n_transactions=("amount_cents", "size"),
                net_flow=("amount_cents", "sum")
            )
        )

    dates = pd.to_datetime(merged["transaction_date"])

    merged["month_key"] = (
        dates.dt.year * 100 + dates.dt.month
    )

    merged["volume"] = merged["amount_cents"].abs()

    return (
        merged
        .groupby(
            ["segment", "month_key"],
            as_index=False
        )
        .agg(
            n_transactions=("amount_cents", "size"),
            volume=("volume", "sum")
        )
    )

def measure(function):

    start = perf_counter()

    result = function()

    elapsed = perf_counter() - start

    return elapsed, result

def validate_results(duck_result, pandas_result, keys):

    duck_result = (
        duck_result
        .sort_values(keys)
        .reset_index(drop=True)
    )

    pandas_result = (
        pandas_result
        .sort_values(keys)
        .reset_index(drop=True)
    )

    pd.testing.assert_frame_equal(
        duck_result,
        pandas_result,
        check_dtype=False,
        check_exact=True
    )

def main():

    prepare_data()

    tests = {
        "aggregation": ["account_id"],
        "join": ["customer_id"],
        "monthly_analytics": ["segment", "month_key"]
    }

    report = {
        "environment": {
            "python": platform.python_version(),
            "duckdb": duckdb.__version__,
            "pandas": pd.__version__,
            "platform": platform.platform(),
            "cpu_count": os.cpu_count()
        },
        "n_runs": N_RUNS,
        "results": []
    }

    with duckdb.connect(":memory:") as con:

        report["environment"]["duckdb_threads"] = con.execute(
            "SELECT current_setting('threads')"
        ).fetchone()[0]

        for test, keys in tests.items():

            print(f"\nBenchmark: {test}")

            # Warm-up
            duck_result = run_duckdb(con, test)
            pandas_result = run_pandas(test)

            validate_results(
                duck_result,
                pandas_result,
                keys
            )

            print("PASS: Results are identical")

            duck_times = []
            pandas_times = []

            for i in range(N_RUNS):

                # Alternate execution order
                if i % 2 == 0:
                    dt, _ = measure(
                        lambda: run_duckdb(con, test)
                    )
                    pt, _ = measure(
                        lambda: run_pandas(test)
                    )
                else:
                    pt, _ = measure(
                        lambda: run_pandas(test)
                    )
                    dt, _ = measure(
                        lambda: run_duckdb(con, test)
                    )

                duck_times.append(dt)
                pandas_times.append(pt)

            duck_median = median(duck_times)
            pandas_median = median(pandas_times)

            speedup = pandas_median / duck_median

            report["results"].append({
                "test": test,
                "duckdb_median_seconds": duck_median,
                "pandas_median_seconds": pandas_median,
                "duckdb_seconds": duck_times,
                "pandas_seconds": pandas_times,
                "duckdb_speedup": speedup,
                "result_rows": len(duck_result),
                "results_match": True
            })

            print(f"DuckDB: {duck_median:.4f} s")
            print(f"Pandas: {pandas_median:.4f} s")
            print(f"Speedup: {speedup:.2f}x")

    REPORT_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    REPORT_PATH.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8"
    )

    print(f"\nReport saved: {REPORT_PATH}")


if __name__ == "__main__":
    main()
