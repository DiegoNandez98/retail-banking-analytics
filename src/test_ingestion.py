from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from ingest import ingest_source, sql_literal


def main():

    with TemporaryDirectory() as tmp:

        path = Path(tmp) / "test.csv"

        path.write_text(
            "id,amount\n1,100\n",
            encoding="utf-8"
        )

        with duckdb.connect(":memory:") as con:

            con.execute("CREATE SCHEMA raw")
            con.execute("CREATE SCHEMA metadata")

            con.execute("""
                CREATE TABLE metadata.ingestion_log (
                    source_file VARCHAR PRIMARY KEY,
                    file_hash VARCHAR NOT NULL,
                    row_count BIGINT NOT NULL,
                    ingested_at TIMESTAMPTZ NOT NULL
                )
            """)

            query = (
                "SELECT * FROM read_csv("
                + sql_literal(path.as_posix())
                + ")"
            )

            tables = {"test": query}

            # Test 1: Initial ingestion

            ingest_source(con, path, tables)

            assert con.execute("""
                SELECT amount FROM raw.test
            """).fetchone()[0] == 100

            print("PASS: Initial ingestion")

            # Test 2: Unchanged source

            previous_metadata = con.execute("""
                SELECT * FROM metadata.ingestion_log
            """).fetchone()

            ingest_source(con, path, tables)

            assert con.execute("""
                SELECT * FROM metadata.ingestion_log
            """).fetchone() == previous_metadata

            print("PASS: Unchanged source skipped")

            # Modify source

            path.write_text(
                "id,amount\n1,200\n",
                encoding="utf-8"
            )

            # Test 3: Failed ingestion and rollback

            try:

                ingest_source(con, path, {
                    "test": query,
                    "broken": "SELECT * FROM nonexistent_table"
                })

            except duckdb.Error:
                pass

            else:
                raise AssertionError("Expected ingestion failure")

            assert con.execute("""
                SELECT amount FROM raw.test
            """).fetchone()[0] == 100

            assert con.execute("""
                SELECT * FROM metadata.ingestion_log
            """).fetchone() == previous_metadata

            print("PASS: Failed ingestion rolled back")

            # Test 4: Successful update

            ingest_source(con, path, tables)

            assert con.execute("""
                SELECT amount FROM raw.test
            """).fetchone()[0] == 200

            assert con.execute("""
                SELECT * FROM metadata.ingestion_log
            """).fetchone()[1] != previous_metadata[1]

            print("PASS: Modified source updated")

    print("\nAll ingestion tests passed.")


if __name__ == "__main__":
    main()
    