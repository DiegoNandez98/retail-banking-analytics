"""Independent verification of the synthetic data generator outputs.

Re-reads every generated file in data/raw/, recomputes the injected issue counts
from the raw data, compares them with generation_report.json, checks relational
and financial constraints, and stores a content fingerprint so that a repeated
generator run can be compared with the previous one.

Usage (repository root, after python src/generate_data.py):

    python scripts/verify_generated_data.py [log_path]

log_path defaults to data/raw/generated_data_verification.json (not committed).
The fingerprint of the run is stored next to it as generated_data_fingerprint.json.
Run the generator and this script twice to check that a rerun reproduces the
same data.
Exit code 1 if any check fails.
"""
import hashlib
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
LOG = Path(sys.argv[1]) if len(sys.argv) > 1 else RAW / "generated_data_verification.json"
FINGERPRINT_FILE = LOG.parent / "generated_data_fingerprint.json"
REFERENCE = pd.Timestamp("2026-11-30")
results = []


def record(name, ok, detail=""):
    results.append({"check": name, "ok": bool(ok), "detail": str(detail)})


def fingerprint(df):
    return hashlib.sha256(df.to_csv(index=False).encode("utf-8")).hexdigest()[:16]


def parse_mixed_dates(series):
    iso = series.str.match(r"^\d{4}-\d{2}-\d{2}$")
    out = pd.to_datetime(series.where(iso), format="%Y-%m-%d", errors="coerce")
    swiss = pd.to_datetime(series.where(~iso), format="%d.%m.%Y", errors="coerce")
    return out.fillna(swiss)


def spearman(a, b):
    return float(np.corrcoef(pd.Series(a).rank(), pd.Series(b).rank())[0, 1])


# 1. Files -----------------------------------------------------------------
expected = ["customers.xlsx", "access_accounts.csv", "access_cards.csv", "legacy_banking.duckdb",
            "transactions.parquet", "customer_id_mapping.csv", "generation_report.json"]
for f in expected:
    record(f"file exists: {f}", (RAW / f).exists(), f"{(RAW / f).stat().st_size if (RAW / f).exists() else 0} bytes")

report = json.loads((RAW / "generation_report.json").read_text(encoding="utf-8"))
issues = report["data_quality_issues"]
record("report seed = 42", report["random_seed"] == 42)
record("report reference date", report["reference_date"] == "2026-11-30")

# 2. Read everything back ----------------------------------------------------
customers = pd.read_excel(RAW / "customers.xlsx", dtype={"customer_id": str, "relationship_start_date": str})
accounts = pd.read_csv(RAW / "access_accounts.csv", dtype={"customer_id": str, "opening_date": str})
cards = pd.read_csv(RAW / "access_cards.csv", dtype={"customer_id": str})
mapping = pd.read_csv(RAW / "customer_id_mapping.csv")
con = duckdb.connect(str(RAW / "legacy_banking.duckdb"), read_only=True)
tables = sorted(r[0] for r in con.execute("SHOW TABLES").fetchall())
record("duckdb tables", tables == ["investments", "mortgages"], tables)
schema = {t: con.execute(f"DESCRIBE {t}").df()[["column_name", "column_type"]].values.tolist() for t in tables}
mortgages = con.execute("SELECT * FROM mortgages ORDER BY mortgage_id").df()
investments = con.execute("SELECT * FROM investments ORDER BY portfolio_id").df()
con.close()
pq = duckdb.connect()
parquet_path = (RAW / "transactions.parquet").as_posix()
parquet_schema = pq.execute(f"DESCRIBE SELECT * FROM read_parquet('{parquet_path}')").df()[["column_name", "column_type"]].values.tolist()
transactions = pq.execute(f"SELECT * FROM read_parquet('{parquet_path}')").df()
tx_distinct = pq.execute(f"SELECT COUNT(*) FROM (SELECT DISTINCT * FROM read_parquet('{parquet_path}'))").fetchone()[0]
record("parquet readable", len(transactions) > 0, parquet_schema)

actual_counts = {
    "customers.xlsx": len(customers), "access_accounts.csv": len(accounts), "access_cards.csv": len(cards),
    "legacy_banking.duckdb/mortgages": len(mortgages), "legacy_banking.duckdb/investments": len(investments),
    "transactions.parquet": len(transactions), "customer_id_mapping.csv": len(mapping),
}
record("raw counts match report", actual_counts == report["raw_record_counts"], actual_counts)
clean = report["clean_record_counts"]
targets = {"customers": 30_000, "accounts": 45_000, "cards": 35_000, "mortgages": 6_000,
           "investments": 9_000, "transactions": 1_000_000}
for k, t in targets.items():
    record(f"clean {k} within 5% of {t}", abs(clean[k] - t) / t <= 0.05, clean[k])

# 3. Issue recount -------------------------------------------------------------
A = issues["A_inconsistent_customer_identifiers"]
record("A customers all CUST-<id>", customers["customer_id"].str.fullmatch(r"CUST-\d+").all())
record("A accounts all 6-digit zero-padded", accounts["customer_id"].str.fullmatch(r"\d{6}").all())
record("A cards all plain ints", cards["customer_id"].str.fullmatch(r"[1-9]\d*").all())
for name, df in [("mortgages", mortgages), ("investments", investments)]:
    n_rb = int(df["customer_id"].str.fullmatch(r"RB-\d{5}").sum())
    n_plain = int(df["customer_id"].str.fullmatch(r"[1-9]\d*").sum())
    rep = A[f"legacy_banking.duckdb/{name}"]
    record(f"A {name} legacy IDs = report", (n_rb, n_plain) == (rep["RB-<legacy id>"], rep["<id> (plain)"]),
           f"RB={n_rb}, plain={n_plain}")
    record(f"A {name} RB IDs all in mapping", df.loc[df.customer_id.str.startswith("RB-"), "customer_id"].isin(mapping.legacy_customer_id).all())
record("A mapping unique both ways", mapping.legacy_customer_id.is_unique and mapping.customer_id.is_unique)

B = issues["B_duplicate_records"]
cust_int = customers["customer_id"].str.removeprefix("CUST-").astype(int)
n_cust_dups = len(customers) - cust_int.nunique()
record("B customer duplicates = report", n_cust_dups == B["customers.xlsx_older_duplicates"], n_cust_dups)
dup_ids = cust_int[cust_int.duplicated(keep=False)]
grp = customers.assign(cid=cust_int)[cust_int.isin(dup_ids)].groupby("cid")["updated_at"]
record("B duplicate customers have distinct updated_at", (grp.nunique() == grp.size()).all())
n_tx_dups = len(transactions) - tx_distinct
record("B exact transaction duplicates = report", n_tx_dups == B["transactions.parquet_exact_duplicates"], n_tx_dups)
pairs = customers.assign(cid=cust_int)[cust_int.isin(dup_ids)].sort_values(["cid", "updated_at"]).groupby("cid")["canton"]
n_canton_changes = int((pairs.first() != pairs.last()).sum())
record("B duplicates with an actual canton change = report",
       n_canton_changes == B["customers.xlsx_duplicates_with_changed_canton"], n_canton_changes)
record("B transaction_id dups equal exact dups", len(transactions) - transactions.transaction_id.nunique() == n_tx_dups)

C = issues["C_inconsistent_product_classifications"]
for name, df, col, canon in [("access_accounts.csv/account_type", accounts, "account_type", {"Current", "Savings", "Pillar 3a"}),
                             ("access_cards.csv/card_type", cards, "card_type", {"Debit", "Credit Classic", "Credit Gold", "Credit Platinum"})]:
    vc = df.loc[~df[col].isin(canon), col].value_counts().sort_index()
    record(f"C {name} = report", {k: int(v) for k, v in vc.items()} == C[name]["by_raw_value"], int(vc.sum()))

n_missing = int(customers["segment"].isna().sum())
record("D missing segment = report", n_missing == issues["D_missing_values"]["customers.xlsx/segment"], n_missing)
record("D no other missing values in any source",
       customers.drop(columns="segment").notna().all().all() and accounts.notna().all().all()
       and cards.notna().all().all() and mortgages.notna().all().all() and investments.notna().all().all()
       and transactions.notna().all().all())

valid_customers = set(cust_int)
acc_cust = accounts["customer_id"].astype(int)
orphans = accounts[~acc_cust.isin(valid_customers)]
record("E orphan accounts = report", len(orphans) == issues["E_referential_integrity"]["access_accounts.csv_orphan_accounts"], len(orphans))
record("E no transactions on orphan accounts", (~transactions.account_id.isin(orphans.account_id)).all())
to_cid = dict(zip(mapping.legacy_customer_id, mapping.customer_id))
resolve = lambda s: s.map(lambda v: to_cid.get(v, v)).astype(int)
record("E no other RI issues (cards, mortgages, investments, transactions)",
       cards.customer_id.astype(int).isin(valid_customers).all()
       and resolve(mortgages.customer_id).isin(valid_customers).all()
       and resolve(investments.customer_id).isin(valid_customers).all()
       and transactions.account_id.isin(accounts.account_id).all())

F = issues["F_inconsistent_date_formats"]
for name, s in [("customers.xlsx/relationship_start_date", customers.relationship_start_date),
                ("access_accounts.csv/opening_date", accounts.opening_date)]:
    got = {"YYYY-MM-DD": int(s.str.fullmatch(r"\d{4}-\d{2}-\d{2}").sum()), "DD.MM.YYYY": int(s.str.fullmatch(r"\d{2}\.\d{2}\.\d{4}").sum())}
    record(f"F {name} = report", got == {k: F[name][k] for k in got} and sum(got.values()) == len(s), got)

# 4. Financial / temporal constraints on the raw files --------------------------
ltv = mortgages.outstanding_principal.astype(float) / mortgages.property_value.astype(float)
record("mortgage LTV in [0.30, 0.80]", ltv.between(0.30, 0.80).all(), ltv.describe().round(3).to_dict())
record("maturity > origination", (mortgages.maturity_date > mortgages.origination_date).all())
record("maturity > reference date", (pd.to_datetime(mortgages.maturity_date) > REFERENCE).all())
open_dates = parse_mixed_dates(accounts.opening_date)
record("all opening dates parse", open_dates.notna().all())
tx_open = transactions.account_id.map(dict(zip(accounts.account_id, open_dates)))
tx_date = pd.to_datetime(transactions.transaction_date)
record("transactions after opening and <= reference", ((tx_date > tx_open) & (tx_date <= REFERENCE)).all(),
       f"{tx_date.min().date()} .. {tx_date.max().date()}")
latest = customers.assign(cid=cust_int).sort_values("updated_at").drop_duplicates("cid", keep="last").set_index("cid")
bal = accounts.assign(cid=acc_cust).groupby("cid").balance.sum()
inc = latest.annual_income
inv = resolve(investments.customer_id)
aum = investments.assign(cid=inv).groupby("cid").aum.sum().astype(float)
stats = {
    "spearman_income_vs_total_balance": round(spearman(inc.loc[bal.index.intersection(inc.index)], bal.loc[bal.index.intersection(inc.index)]), 3),
    "spearman_income_vs_aum": round(spearman(inc.loc[aum.index], aum), 3),
    "median_income_by_segment": latest.groupby("segment").annual_income.median().to_dict(),
    "mortgages_by_age_band": (resolve(mortgages.customer_id).map(latest.age).pipe(pd.cut, [17, 34, 49, 64, 120])
                                  .value_counts(normalize=False).sort_index().astype(int).to_dict()),
    "credit_card_share_by_segment": (cards[cards.card_type.str.contains("lassic|old|lat|CC-", regex=True)]
                                     .customer_id.astype(int).drop_duplicates().map(latest.segment)
                                     .value_counts().div(latest.segment.value_counts()).round(3).to_dict()),
    "amount_sign_by_category": transactions.groupby("category").amount.agg(lambda a: f"{(a > 0).mean():.2f} positive").to_dict(),
}
stats["mortgages_by_age_band"] = {str(k): v for k, v in stats["mortgages_by_age_band"].items()}
record("income positively associated with balances", stats["spearman_income_vs_total_balance"] > 0.2, stats["spearman_income_vs_total_balance"])
record("income positively associated with AUM", stats["spearman_income_vs_aum"] > 0.2, stats["spearman_income_vs_aum"])

# 5. Rerun fingerprint -----------------------------------------------------------
fp = {"customers": fingerprint(customers.drop(columns="updated_at")) + fingerprint(customers[["updated_at"]].astype(str)),
      "accounts": fingerprint(accounts), "cards": fingerprint(cards), "mapping": fingerprint(mapping),
      "mortgages": fingerprint(mortgages.astype(str)), "investments": fingerprint(investments.astype(str)),
      "transactions": fingerprint(transactions.astype(str)), "report": fingerprint(pd.DataFrame([json.dumps(report, sort_keys=True)])),
      "counts": actual_counts}
if FINGERPRINT_FILE.exists():
    previous = json.loads(FINGERPRINT_FILE.read_text(encoding="utf-8"))
    record("rerun: identical content and counts as previous run", previous == fp,
           {k: previous.get(k) == v for k, v in fp.items()})
FINGERPRINT_FILE.write_text(json.dumps(fp, indent=2), encoding="utf-8")

summary = {"passed": sum(r["ok"] for r in results), "failed": sum(not r["ok"] for r in results),
           "results": results, "stats": stats, "schemas": {**schema, "transactions.parquet": parquet_schema},
           "versions": {"duckdb": duckdb.__version__, "pandas": pd.__version__, "numpy": np.__version__,
                        "python": sys.version.split()[0]}}
LOG.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
print(f"passed={summary['passed']} failed={summary['failed']} -> {LOG}")
sys.exit(1 if summary["failed"] else 0)
