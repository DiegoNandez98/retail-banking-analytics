from pathlib import Path

import duckdb


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data/processed/banking.duckdb"
SQL_PATH = ROOT / "sql/portfolio_analysis.sql"


def main():

    with duckdb.connect(str(DB_PATH)) as con:

        con.execute("BEGIN TRANSACTION")

        try:

            con.execute(
                SQL_PATH.read_text(encoding="utf-8")
            )

            source = con.execute("""
                SELECT
                    COUNT(*),
                    SUM(outstanding_principal)
                FROM staging.mortgages
            """).fetchone()

            target = con.execute("""
                SELECT
                    COUNT(*),
                    SUM(outstanding_principal)
                FROM mart.mortgage_portfolio
            """).fetchone()

            if source != target:
                raise ValueError("Mortgage reconciliation failed")

            print("PASS: Mortgage portfolio reconciliation")

            baseline = con.execute("""
                SELECT SUM(contribution_margin)
                FROM mart.customer_profitability
            """).fetchone()[0]

            scenario_base = con.execute("""
                SELECT SUM(scenario_margin)
                FROM mart.ftp_sensitivity
                WHERE shock_bps = 0
            """).fetchone()[0]

            if baseline != scenario_base:
                raise ValueError("FTP baseline mismatch")

            print("PASS: FTP baseline reconciliation")

            con.execute("COMMIT")

        except Exception:
            con.execute("ROLLBACK")
            raise

        print("\nMortgage portfolio by LTV:")

        print(con.sql("""
            SELECT
                ltv_bucket,
                COUNT(*) AS mortgages,
                ROUND(AVG(ltv) * 100, 2) AS avg_ltv_pct,
                ROUND(
                    SUM(outstanding_principal) / 1e6, 2
                ) AS exposure_million,
                ROUND(
                    100 * SUM(outstanding_principal)
                    / SUM(SUM(outstanding_principal)) OVER (),
                    2
                ) AS exposure_pct
            FROM mart.mortgage_portfolio
            GROUP BY ltv_bucket
            ORDER BY AVG(ltv)
        """).df().to_string(index=False))

        print("\nMortgage maturity profile:")

        print(con.sql("""
            SELECT
                maturity_bucket,
                COUNT(*) AS mortgages,
                ROUND(
                    SUM(outstanding_principal) / 1e6, 2
                ) AS exposure_million
            FROM mart.mortgage_portfolio
            GROUP BY maturity_bucket
            ORDER BY MIN(days_to_maturity)
        """).df().to_string(index=False))

        print("\nFTP sensitivity:")

        print(con.sql("""
            SELECT
                shock_bps,
                scenario_ftp_rate * 100 AS ftp_pct,
                ROUND(
                    SUM(margin_change) / 1e6, 2
                ) AS change_million,
                ROUND(
                    SUM(scenario_margin) / 1e6, 2
                ) AS contribution_million
            FROM mart.ftp_sensitivity
            GROUP BY shock_bps, scenario_ftp_rate
            ORDER BY shock_bps
        """).df().to_string(index=False))


if __name__ == "__main__":
    main()
    