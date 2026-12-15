from pathlib import Path

import duckdb


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "processed" / "banking.duckdb"
SQL_PATH = ROOT / "sql" / "staging.sql"


def main():

    with duckdb.connect(str(DB_PATH)) as con:

        con.execute("BEGIN TRANSACTION")

        try:
            con.execute(SQL_PATH.read_text(encoding="utf-8"))

            tables = {
                "customers": "customer_id",
                "accounts": "account_id",
                "cards": "card_id",
                "mortgages": "mortgage_id",
                "investments": "portfolio_id",
                "transactions": "transaction_id",
                "customer_id_mapping": "legacy_customer_id"
            }

            print("Staging summary:")

            for table, key in tables.items():

                rows, unique_keys = con.execute(f"""
                    SELECT COUNT(*), COUNT(DISTINCT {key})
                    FROM staging.{table}
                """).fetchone()

                if rows != unique_keys:
                    raise ValueError(f"Invalid keys in {table}")

                print(f"  {table}: {rows:,} rows")

            for table in [
                "accounts", "cards", "mortgages",
                "investments", "customer_id_mapping"
            ]:
                invalid = con.execute(f"""
                    SELECT COUNT(*)
                    FROM staging.{table} AS p
                    ANTI JOIN staging.customers AS c
                        ON p.customer_id = c.customer_id
                """).fetchone()[0]

                if invalid:
                    raise ValueError(f"Invalid customer IDs in {table}")

            invalid_transactions = con.execute("""
                SELECT COUNT(*)
                FROM staging.transactions AS t
                ANTI JOIN staging.accounts AS a
                    ON t.account_id = a.account_id
            """).fetchone()[0]

            if invalid_transactions:
                raise ValueError("Invalid transaction account IDs")

            for table, column in [
                ("accounts", "account_type"),
                ("cards", "card_type")
            ]:
                invalid = con.execute(f"""
                    SELECT COUNT(*)
                    FROM staging.{table}
                    WHERE {column} IS NULL
                """).fetchone()[0]

                if invalid:
                    raise ValueError(f"Unknown product type in {table}")

            print("\nQuarantined accounts:", con.execute("""
                SELECT COUNT(*) FROM quarantine.accounts
            """).fetchone()[0])

            print("Unknown customer segments:", con.execute("""
                SELECT COUNT(*)
                FROM staging.customers
                WHERE segment = 'Unknown'
            """).fetchone()[0])

            con.execute("COMMIT")

            print("\nStaging completed successfully.")

        except Exception:
            con.execute("ROLLBACK")
            raise


if __name__ == "__main__":
    main()
