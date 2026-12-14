import hashlib
from pathlib import Path

import duckdb
import pandas as pd


ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
DB_PATH = ROOT / "data" / "processed" / "banking.duckdb"


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sql_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def ingest_source(con, path, tables):
    current_hash = file_hash(path)

    previous = con.execute("""
        SELECT file_hash
        FROM metadata.ingestion_log
        WHERE source_file = ?
    """, [path.name]).fetchone()

    if previous is not None:
        if previous[0] == current_hash:
            print(f"SKIP: {path.name} (unchanged)")
            return

    print(f"INGEST: {path.name}")

    if path.suffix == ".xlsx":
        customers = pd.read_excel(
            path,
            dtype={
                "customer_id": str,
                "relationship_start_date": str
            }
        )
        con.register("customers_df", customers)

    con.execute("BEGIN TRANSACTION")

    try:
        total_rows = 0

        for table_name, query in tables.items():

            con.execute(f"""
                CREATE OR REPLACE TABLE raw.{table_name} AS
                SELECT
                    *,
                    {sql_literal(path.name)} AS source_file,
                    CURRENT_TIMESTAMP AS ingested_at
                FROM ({query}) AS source
            """)

            row_count = con.execute(f"""
                SELECT COUNT(*) FROM raw.{table_name}
            """).fetchone()[0]

            total_rows += row_count

            print(f"  raw.{table_name}: {row_count:,} rows")

        con.execute("""
            INSERT OR REPLACE INTO metadata.ingestion_log
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        """, [path.name, current_hash, total_rows])

        con.execute("COMMIT")

    except Exception:
        con.execute("ROLLBACK")
        raise


def main():

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    with duckdb.connect(str(DB_PATH)) as con:

        con.execute("CREATE SCHEMA IF NOT EXISTS raw")
        con.execute("CREATE SCHEMA IF NOT EXISTS metadata")

        con.execute("""
            CREATE TABLE IF NOT EXISTS metadata.ingestion_log (
                source_file VARCHAR PRIMARY KEY,
                file_hash VARCHAR NOT NULL,
                row_count BIGINT NOT NULL,
                ingested_at TIMESTAMPTZ NOT NULL
            )
        """)

        legacy_path = RAW_DIR / "legacy_banking.duckdb"

        con.execute(f"""
            ATTACH {sql_literal(legacy_path.as_posix())}
            AS legacy (READ_ONLY)
        """)

        sources = {
            "customers.xlsx": {
                "customers": "SELECT * FROM customers_df"
            },
            "access_accounts.csv": {
                "accounts": "SELECT * FROM read_csv("
                + sql_literal((RAW_DIR / "access_accounts.csv").as_posix())
                + ", all_varchar=true)"
            },
            "access_cards.csv": {
                "cards": "SELECT * FROM read_csv("
                + sql_literal((RAW_DIR / "access_cards.csv").as_posix())
                + ", all_varchar=true)"
            },
            "customer_id_mapping.csv": {
                "customer_id_mapping": "SELECT * FROM read_csv("
                + sql_literal((RAW_DIR / "customer_id_mapping.csv").as_posix())
                + ", all_varchar=true)"
            },
            "legacy_banking.duckdb": {
                "mortgages": "SELECT * FROM legacy.main.mortgages",
                "investments": "SELECT * FROM legacy.main.investments"
            },
            "transactions.parquet": {
                "transactions": "SELECT * FROM read_parquet("
                + sql_literal((RAW_DIR / "transactions.parquet").as_posix())
                + ")"
            }
        }

        for filename, tables in sources.items():
            ingest_source(con, RAW_DIR / filename, tables)

        print("\nIngestion summary:")

        print(con.execute("""
            SELECT source_file, row_count, ingested_at
            FROM metadata.ingestion_log
            ORDER BY source_file
        """).df())


if __name__ == "__main__":
    main()
