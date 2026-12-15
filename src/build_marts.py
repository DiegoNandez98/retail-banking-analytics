from pathlib import Path

import duckdb


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "processed" / "banking.duckdb"
SQL_DIR = ROOT / "sql"


def validate_customer_360(con):

    checks = {
        "Customer count": (
            "SELECT COUNT(*) FROM staging.customers",
            "SELECT COUNT(*) FROM mart.customer_360"
        ),
        "Unique customers": (
            "SELECT COUNT(DISTINCT customer_id) FROM mart.customer_360",
            "SELECT COUNT(*) FROM mart.customer_360"
        ),
        "Account balances": (
            "SELECT SUM(balance) FROM staging.accounts",
            "SELECT SUM(total_balance) FROM mart.customer_360"
        ),
        "Mortgage exposure": (
            "SELECT SUM(outstanding_principal) FROM staging.mortgages",
            "SELECT SUM(mortgage_exposure) FROM mart.customer_360"
        ),
        "Investment AUM": (
            "SELECT SUM(aum) FROM staging.investments",
            "SELECT SUM(total_aum) FROM mart.customer_360"
        ),
        "Transaction count": (
            "SELECT COUNT(*) FROM staging.transactions",
            "SELECT SUM(n_transactions) FROM mart.customer_360"
        ),
        "Transaction volume": (
            "SELECT SUM(ABS(amount)) FROM staging.transactions",
            "SELECT SUM(transaction_volume) FROM mart.customer_360"
        ),
        "Net transaction flow": (
            "SELECT SUM(amount) FROM staging.transactions",
            "SELECT SUM(net_transaction_flow) FROM mart.customer_360"
        ),
        "Account quarantine reconciliation": (
            "SELECT SUM(CAST(balance AS DECIMAL(14,2))) FROM raw.accounts",
            """
            SELECT
                (SELECT SUM(balance) FROM staging.accounts)
                + COALESCE(
                    (SELECT SUM(balance) FROM quarantine.accounts), 0
                )
            """
        )
    }

    for name, (source_query, target_query) in checks.items():

        source = con.execute(source_query).fetchone()[0]
        target = con.execute(target_query).fetchone()[0]

        if source != target:
            raise ValueError(
                f"{name}: {source} != {target}"
            )

        print(f"PASS: {name} ({target:,})")


def main():

    with duckdb.connect(str(DB_PATH)) as con:

        con.execute("BEGIN TRANSACTION")

        try:
            con.execute(
                (SQL_DIR / "customer_360.sql").read_text(
                    encoding="utf-8"
                )
            )

            validate_customer_360(con)

            con.execute(
                (SQL_DIR / "customer_profitability.sql").read_text(
                    encoding="utf-8"
                )
            )

            rows, unique_customers, valid_margins = con.execute("""
                SELECT
                    COUNT(*),
                    COUNT(DISTINCT customer_id),
                    COUNT(contribution_margin)
                FROM mart.customer_profitability
            """).fetchone()

            expected = con.execute("""
                SELECT COUNT(*) FROM mart.customer_360
            """).fetchone()[0]

            if not rows == unique_customers == valid_margins == expected:
                raise ValueError("Profitability validation failed")

            print(f"PASS: Customer profitability ({rows:,})")

            con.execute("COMMIT")

            print("\nCustomer 360 built successfully.")

            print(con.execute("""
                SELECT
                    segment,
                    COUNT(*) AS customers,
                    ROUND(AVG(n_products), 2) AS avg_products,
                    ROUND(SUM(total_balance), 2) AS deposits,
                    ROUND(SUM(mortgage_exposure), 2) AS mortgages,
                    ROUND(SUM(total_aum), 2) AS investments
                FROM mart.customer_360
                GROUP BY segment
                ORDER BY customers DESC
            """).df().to_string(index=False))

            print("\nProfitability by segment:")

            print(con.execute("""
                SELECT
                    segment,
                    COUNT(*) AS customers,

                    ROUND(SUM(deposit_margin), 2)
                        AS deposit_margin,

                    ROUND(SUM(mortgage_margin), 2)
                        AS mortgage_margin,

                    ROUND(SUM(total_fee_income), 2)
                        AS fee_income,

                    ROUND(SUM(servicing_cost), 2)
                        AS costs,

                    ROUND(SUM(contribution_margin), 2)
                        AS total_contribution,

                    ROUND(AVG(contribution_margin), 2)
                        AS avg_contribution,

                    ROUND(
                        100.0 * COUNT(*) FILTER (
                            WHERE contribution_margin < 0
                        ) / COUNT(*),
                        2
                    ) AS negative_margin_pct

                FROM mart.customer_profitability
                GROUP BY segment
                ORDER BY total_contribution DESC
            """).df().to_string(index=False))



        except Exception:
            # Roll back only if the transaction is still active.
            try:
                con.execute("ROLLBACK")
            except duckdb.TransactionException:
                pass
            raise


if __name__ == "__main__":
    main()
    