"""
Phase 3 - Synthetic retail banking data generation.

Builds the data of a fictional Swiss retail bank in two steps:

1. Generate clean, internally consistent tables (customers, accounts, cards,
   mortgages, investments, transactions) and validate them.
2. Copy them, deliberately inject six categories of legacy data quality
   issues, and write the raw source files to data/raw/.

Run from the repository root:

    python src/generate_data.py

All data is synthetic. It does not describe any real person or financial
institution. The financial parameters are illustrative, not calibrated.
"""

import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Global settings
# ---------------------------------------------------------------------------

SEED = 42
REFERENCE_DATE = np.datetime64("2026-11-30", "D")
# 24 months of transaction history, ending on the reference date (inclusive).
TRANSACTION_START = np.datetime64("2024-12-01", "D")

N_CUSTOMERS = 30_000
N_TRANSACTIONS = 1_000_000
DAYS_PER_YEAR = 365.25

# All paths are relative to the repository root (the parent of src/).
REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = REPO_ROOT / "data" / "raw"
OUTPUT_FILES = {
    "customers": RAW_DIR / "customers.xlsx",
    "accounts": RAW_DIR / "access_accounts.csv",
    "cards": RAW_DIR / "access_cards.csv",
    "legacy_db": RAW_DIR / "legacy_banking.duckdb",
    "transactions": RAW_DIR / "transactions.parquet",
    "id_mapping": RAW_DIR / "customer_id_mapping.csv",
    "report": RAW_DIR / "generation_report.json",
}

# ---------------------------------------------------------------------------
# Customer parameters (illustrative)
# ---------------------------------------------------------------------------

# Rough, illustrative canton weights (larger cantons get more customers).
CANTON_WEIGHTS = {
    "ZH": 0.180, "BE": 0.120, "VD": 0.095, "AG": 0.080, "SG": 0.060,
    "GE": 0.060, "LU": 0.050, "TI": 0.040, "VS": 0.040, "FR": 0.038,
    "TG": 0.033, "BL": 0.033, "SO": 0.032, "GR": 0.023, "BS": 0.022,
    "NE": 0.020, "SZ": 0.019, "ZG": 0.015, "SH": 0.010, "JU": 0.008,
    "AR": 0.006, "NW": 0.005, "GL": 0.005, "OW": 0.004, "UR": 0.004,
    "AI": 0.002,
}

EMPLOYMENT_STATUSES = ["employed", "self_employed", "unemployed", "student", "retired"]
# Probability of each employment status (same order as above) per age band.
EMPLOYMENT_PROBS_BY_AGE_BAND = {
    "18-24": [0.45, 0.03, 0.07, 0.45, 0.00],
    "25-64": [0.80, 0.12, 0.05, 0.02, 0.01],
    "65+": [0.07, 0.05, 0.00, 0.00, 0.88],
}

# Median annual income (CHF) and lognormal dispersion per employment status.
INCOME_MEDIAN_CHF = {
    "employed": 82_000, "self_employed": 85_000, "unemployed": 28_000,
    "student": 14_000, "retired": 52_000,
}
INCOME_SIGMA = {
    "employed": 0.40, "self_employed": 0.65, "unemployed": 0.35,
    "student": 0.45, "retired": 0.40,
}

SEGMENTS = ["Retail", "Affluent", "Private Banking"]
# A noisy income-based wealth proxy is compared with these thresholds (CHF).
AFFLUENT_THRESHOLD_CHF = 125_000
PRIVATE_THRESHOLD_CHF = 250_000

# Extra wealth multiplier per segment, applied to balances and investments.
SEGMENT_WEALTH_MULTIPLIER = {"Retail": 1.0, "Affluent": 1.6, "Private Banking": 3.0}

# ---------------------------------------------------------------------------
# Product parameters (illustrative)
# ---------------------------------------------------------------------------

ACCOUNT_TYPES = ["Current", "Savings", "Pillar 3a"]
# Expected number of additional accounts (beyond the first current account).
EXTRA_ACCOUNTS_LAMBDA = {"Retail": 0.40, "Affluent": 0.75, "Private Banking": 1.10}
# Median balance as a fraction of annual income, and lognormal dispersion.
BALANCE_INCOME_RATIO = {"Current": 0.07, "Savings": 0.20, "Pillar 3a": 0.12}
BALANCE_SIGMA = {"Current": 0.9, "Savings": 1.1, "Pillar 3a": 0.6}
CURRENT_ACCOUNT_FEE_CHF = 60.0  # per year, waived from CHF 7,500 balance
CURRENT_ACCOUNT_FEE_WAIVER_BALANCE_CHF = 7_500

CARD_ANNUAL_FEE_CHF = {
    "Debit": 40.0, "Credit Classic": 100.0, "Credit Gold": 200.0, "Credit Platinum": 450.0,
}
CREDIT_CARD_TIERS = ["Credit Classic", "Credit Gold", "Credit Platinum"]
CREDIT_CARD_PROB_BY_SEGMENT = {"Retail": 0.28, "Affluent": 0.55, "Private Banking": 0.80}
CREDIT_TIER_PROBS_BY_SEGMENT = {
    "Retail": [0.85, 0.15, 0.00],
    "Affluent": [0.25, 0.60, 0.15],
    "Private Banking": [0.00, 0.30, 0.70],
}
CREDIT_TIER_SPENDING_MULTIPLIER = {"Credit Classic": 1.0, "Credit Gold": 1.4, "Credit Platinum": 2.2}

MORTGAGE_TYPES = ["Fixed", "SARON", "Variable"]
MORTGAGE_TYPE_PROBS = [0.70, 0.25, 0.05]
# Base probability of holding a mortgage per age band, before income effects.
MORTGAGE_BASE_PROB_BY_AGE_BAND = {"18-24": 0.00, "25-34": 0.08, "35-49": 0.22, "50-64": 0.23, "65+": 0.11}
# Property price premium for a few expensive cantons (illustrative).
CANTON_PROPERTY_PREMIUM = {"ZH": 1.15, "ZG": 1.35, "GE": 1.25, "SZ": 1.15, "BS": 1.10, "VD": 1.10}
# Illustrative fixed-rate mortgage rates by origination year (decimal fractions).
FIXED_RATE_BY_YEAR = {
    2016: 0.0140, 2017: 0.0140, 2018: 0.0145, 2019: 0.0120, 2020: 0.0110, 2021: 0.0110,
    2022: 0.0240, 2023: 0.0270, 2024: 0.0200, 2025: 0.0160, 2026: 0.0150,
}
SARON_RATE = 0.0090     # compounded SARON plus a bank margin (illustrative)
SARON_FIRST_YEAR = 2020  # simplification: SARON mortgages only from 2020 onward
VARIABLE_RATE = 0.0275  # classic variable-rate mortgage (illustrative)
MORTGAGE_TERMS_YEARS = [1, 2, 3, 5, 7, 10, 15]
MAX_LTV = 0.80

INVESTMENT_PRODUCTS = ["Fund Savings Plan", "Execution Only", "Advisory Mandate", "Discretionary Mandate"]
INVESTMENT_PROB_BY_SEGMENT = {"Retail": 0.18, "Affluent": 0.55, "Private Banking": 0.85}
AUM_INCOME_RATIO = {"Retail": 0.35, "Affluent": 1.2, "Private Banking": 4.0}
MANAGEMENT_FEE_RATE = {
    "Fund Savings Plan": 0.0120, "Execution Only": 0.0025,
    "Advisory Mandate": 0.0090, "Discretionary Mandate": 0.0110,
}
LARGE_PORTFOLIO_CHF = 1_000_000
LARGE_PORTFOLIO_FEE_DISCOUNT = 0.0020
RISK_PROFILES = ["Conservative", "Balanced", "Growth"]

# ---------------------------------------------------------------------------
# Transaction parameters (illustrative)
# ---------------------------------------------------------------------------

# Relative transaction activity per account type.
ACCOUNT_ACTIVITY_WEIGHT = {"Current": 1.0, "Savings": 0.12, "Pillar 3a": 0.04}
CATEGORY_PROBS_BY_ACCOUNT_TYPE = {
    "Current": {
        "Income": 0.07, "Transfer In": 0.04, "Groceries": 0.25, "Dining": 0.12,
        "Transport": 0.10, "Retail": 0.12, "Utilities": 0.05, "Housing": 0.04,
        "Health Insurance": 0.03, "Cash Withdrawal": 0.08, "Transfer Out": 0.10,
    },
    "Savings": {"Transfer In": 0.60, "Transfer Out": 0.40},
    "Pillar 3a": {"Pillar 3a Contribution": 1.00},
}
# category: (sign, median CHF, lognormal sigma, income elasticity, channel profile)
# "Income" is handled separately: it is about one twelfth of annual income.
CATEGORY_PARAMS = {
    "Income": (1, None, None, None, "incoming"),
    "Transfer In": (1, 600, 1.0, 0.5, "incoming"),
    "Groceries": (-1, 65, 0.7, 0.3, "card"),
    "Dining": (-1, 45, 0.6, 0.4, "card"),
    "Transport": (-1, 35, 0.9, 0.2, "transport"),
    "Retail": (-1, 90, 0.9, 0.5, "card"),
    "Utilities": (-1, 140, 0.5, 0.2, "bill"),
    "Housing": (-1, 1_900, 0.35, 0.5, "bill"),
    "Health Insurance": (-1, 420, 0.2, 0.0, "bill"),
    "Cash Withdrawal": (-1, 200, 0.6, 0.3, "cash"),
    "Transfer Out": (-1, 700, 1.0, 0.5, "transfer"),
    "Pillar 3a Contribution": (1, 1_500, 0.6, 0.3, "transfer"),
}
PILLAR_3A_MAX_PAYMENT_CHF = 7_000  # illustrative cap per payment
REFERENCE_INCOME_CHF = 85_000      # income at which amounts equal the medians
# "Digital" means Mobile or Online, chosen by age (see assign_channels).
CHANNEL_PROFILES = {
    "card": {"Card": 0.85, "Mobile": 0.10, "Online": 0.05},
    "transport": {"Card": 0.55, "Mobile": 0.35, "Online": 0.10},
    "incoming": {"Incoming Transfer": 1.00},
    "bill": {"Direct Debit": 0.65, "Digital": 0.35},
    "cash": {"ATM": 0.93, "Branch": 0.07},
    "transfer": {"Digital": 0.92, "Branch": 0.08},
}

# ---------------------------------------------------------------------------
# Data quality issue parameters
# ---------------------------------------------------------------------------

LEGACY_CUSTOMER_SHARE = 0.02          # A: customers migrated from a legacy system
CUSTOMER_DUPLICATE_SHARE = 0.02       # B: older duplicate customer records
TRANSACTION_DUPLICATE_SHARE = 0.0025  # B: exact duplicate transactions
ACCOUNT_RELABEL_SHARE = 0.12          # C: non-standard account type labels
CARD_RELABEL_SHARE = 0.08             # C: non-standard card type labels
MISSING_SEGMENT_SHARE = 0.03          # D: missing customer segment
N_ORPHAN_ACCOUNTS = 25                # E: accounts of nonexistent customers
CUSTOMER_SWISS_DATE_SHARE = 0.25      # F: relationship_start_date as DD.MM.YYYY
ACCOUNT_ISO_DATE_SHARE = 0.40         # F: opening_date as YYYY-MM-DD

ACCOUNT_TYPE_VARIANTS = {
    "Current": ["CUR", "current", "Current Account"],
    "Savings": ["SAV", "savings", "Savings Account"],
    "Pillar 3a": ["P3A", "pillar 3a", "3a"],
}
CARD_TYPE_VARIANTS = {
    "Debit": ["DEB", "debit", "Debit Card"],
    "Credit Classic": ["CC-CLASSIC", "credit classic", "Classic"],
    "Credit Gold": ["CC-GOLD", "credit gold", "Gold"],
    "Credit Platinum": ["CC-PLAT", "credit platinum", "Platinum"],
}
ORPHAN_CUSTOMER_ID_START = 990_001  # far above every real customer_id


# ===========================================================================
# Small helpers
# ===========================================================================

def lognormal(rng, median, sigma):
    """Positively skewed amounts: median * exp(sigma * standard normal)."""
    median = np.asarray(median, dtype=float)
    return median * np.exp(sigma * rng.standard_normal(median.shape))


def draw_from_row_probabilities(rng, probabilities, labels):
    """Draw one label per row, where each row has its own probability vector.

    probabilities has shape (n_rows, n_labels) and each row sums to 1.
    """
    cumulative = probabilities.cumsum(axis=1)
    uniform = rng.random((len(probabilities), 1))
    index = (uniform > cumulative).sum(axis=1)
    index = np.minimum(index, len(labels) - 1)  # guard against rounding errors
    return np.asarray(labels, dtype=object)[index]


def age_band(age, edges, names):
    """Map ages to band names, e.g. edges [25, 65] -> 18-24, 25-64, 65+."""
    return np.asarray(names, dtype=object)[np.searchsorted(edges, age, side="right")]


def days_before_reference(days):
    """Return REFERENCE_DATE minus an integer number of days (vectorized)."""
    return REFERENCE_DATE - np.asarray(days).astype("timedelta64[D]")


def days_between(start, end):
    """Number of days from start to end, as integers."""
    return (np.asarray(end, dtype="datetime64[D]") - np.asarray(start, dtype="datetime64[D]")).astype(int)


def format_customer_id(customer_ids, style):
    """Render integer customer IDs in one of the source-system formats."""
    ids = pd.Series(customer_ids).astype(int).astype(str)
    if style == "plain":         # 123
        return ids
    if style == "prefixed":      # CUST-123
        return "CUST-" + ids
    if style == "zero_padded":   # 000123
        return ids.str.zfill(6)
    raise ValueError(f"Unknown customer ID style: {style}")


# ===========================================================================
# Clean data generation
# ===========================================================================

def draw_employment_status(rng, age):
    """Employment status depends on the customer's age band."""
    bands = age_band(age, [25, 65], ["18-24", "25-64", "65+"])
    probabilities = np.array([EMPLOYMENT_PROBS_BY_AGE_BAND[b] for b in bands])
    return draw_from_row_probabilities(rng, probabilities, EMPLOYMENT_STATUSES)


def draw_annual_income(rng, age, employment_status):
    """Lognormal income whose median depends on employment status and age.

    For working customers, income rises by 1.5% of the base per year of age
    between 22 and 50 (a simple career-progression effect), then stays flat.
    """
    median = pd.Series(employment_status).map(INCOME_MEDIAN_CHF).to_numpy(dtype=float)
    sigma = pd.Series(employment_status).map(INCOME_SIGMA).to_numpy(dtype=float)
    working = np.isin(employment_status, ["employed", "self_employed"])
    career_factor = np.where(working, 1 + 0.015 * (np.clip(age, 22, 50) - 22), 1.0)
    income = lognormal(rng, median * career_factor, sigma)
    return np.maximum(np.round(income, -2), 6_000)


def assign_segment(rng, annual_income):
    """Segment from a noisy wealth proxy, so segments overlap in income."""
    wealth_proxy = lognormal(rng, annual_income, 0.35)
    return np.select(
        [wealth_proxy >= PRIVATE_THRESHOLD_CHF, wealth_proxy >= AFFLUENT_THRESHOLD_CHF],
        ["Private Banking", "Affluent"],
        default="Retail",
    ).astype(object)


def draw_relationship_start(rng, age):
    """Relationship began at most 35 years ago and not before roughly age 18.

    Every relationship is at least 60 days old, so each customer can have
    account openings and transactions before the reference date.
    """
    max_years = np.minimum(age - 18, 35)
    days = np.round(rng.random(len(age)) * max_years * DAYS_PER_YEAR).astype(int)
    return days_before_reference(np.maximum(days, 60))


def draw_updated_at(rng, relationship_start_date):
    """Last update timestamp: mostly recent, always after the relationship start."""
    days_since_start = days_between(relationship_start_date, REFERENCE_DATE)
    days_ago = np.floor(rng.exponential(180, len(days_since_start))).astype(int)
    days_ago = np.minimum(days_ago, days_since_start - 1)
    update_date = days_before_reference(days_ago).astype("datetime64[s]")
    seconds_in_day = rng.integers(8 * 3600, 20 * 3600, len(days_ago))  # office hours
    return update_date + seconds_in_day.astype("timedelta64[s]")


def generate_customers(rng):
    """Customer master data; income and segment depend on age and employment."""
    age = np.clip(np.round(rng.normal(47, 16, N_CUSTOMERS)), 18, 90).astype(int)
    employment_status = draw_employment_status(rng, age)
    annual_income = draw_annual_income(rng, age, employment_status)
    segment = assign_segment(rng, annual_income)
    cantons = list(CANTON_WEIGHTS)
    weights = np.array(list(CANTON_WEIGHTS.values()))
    canton = rng.choice(cantons, size=N_CUSTOMERS, p=weights / weights.sum())
    relationship_start_date = draw_relationship_start(rng, age)
    updated_at = draw_updated_at(rng, relationship_start_date)

    return pd.DataFrame({
        "customer_id": np.arange(1, N_CUSTOMERS + 1),
        "age": age,
        "canton": canton,
        "segment": segment,
        "annual_income": annual_income,
        "relationship_start_date": relationship_start_date,
        "employment_status": employment_status,
        "updated_at": updated_at,
    })


def generate_accounts(rng, customers):
    """Every customer has a current account; wealthier segments hold more accounts.

    Balances are lognormal around a fraction of income, scaled by segment, so
    they are positively associated with income but remain highly dispersed.
    """
    segment = customers["segment"].to_numpy()
    n_extra = rng.poisson(pd.Series(segment).map(EXTRA_ACCOUNTS_LAMBDA).to_numpy())
    owner = np.repeat(np.arange(len(customers)), 1 + n_extra)  # row index into customers
    is_first_account = np.r_[True, owner[1:] != owner[:-1]]

    age = customers["age"].to_numpy()[owner]
    income = customers["annual_income"].to_numpy()[owner]
    owner_segment = segment[owner]
    employment = customers["employment_status"].to_numpy()[owner]
    start = customers["relationship_start_date"].to_numpy().astype("datetime64[D]")[owner]

    # Type of the additional accounts. Pillar 3a requires earned income and age < 65.
    pillar_3a_eligible = np.isin(employment, ["employed", "self_employed"]) & (age < 65)
    type_probs = np.where(pillar_3a_eligible[:, None], [0.10, 0.55, 0.35], [0.10, 0.90, 0.00])
    account_type = draw_from_row_probabilities(rng, type_probs, ACCOUNT_TYPES)
    account_type[is_first_account] = "Current"

    # First account opens with the relationship; others open later, but at
    # least 30 days before the reference date.
    latest_opening = REFERENCE_DATE - np.timedelta64(30, "D")
    span = np.maximum(days_between(start, latest_opening), 0)
    offset = np.floor(rng.random(len(owner)) * (span + 1)).astype(int)
    opening_date = np.where(is_first_account, start, start + offset.astype("timedelta64[D]"))

    ratio = pd.Series(account_type).map(BALANCE_INCOME_RATIO).to_numpy(dtype=float)
    sigma = pd.Series(account_type).map(BALANCE_SIGMA).to_numpy(dtype=float)
    wealth = pd.Series(owner_segment).map(SEGMENT_WEALTH_MULTIPLIER).to_numpy(dtype=float)
    # Pillar 3a balances also grow with the number of contribution years.
    years_factor = np.where(account_type == "Pillar 3a", np.clip(age - 25, 1, 40) / 10, 1.0)
    balance = np.round(lognormal(rng, income * ratio * wealth * years_factor, sigma), 2)

    interest_rate = np.select(
        [account_type == "Savings", account_type == "Pillar 3a"],
        [np.where(owner_segment == "Private Banking", 0.0050, 0.0040), 0.0075],
        default=0.0,
    )
    fee_applies = (
        (account_type == "Current")
        & (owner_segment == "Retail")
        & (balance < CURRENT_ACCOUNT_FEE_WAIVER_BALANCE_CHF)
    )
    annual_fee = np.where(fee_applies, CURRENT_ACCOUNT_FEE_CHF, 0.0)

    return pd.DataFrame({
        "account_id": 100_001 + np.arange(len(owner)),
        "customer_id": customers["customer_id"].to_numpy()[owner],
        "account_type": account_type,
        "balance": balance,
        "interest_rate": interest_rate,
        "annual_fee": annual_fee,
        "opening_date": opening_date,
    })


def generate_cards(rng, customers):
    """Debit cards for most customers; credit card ownership and tier depend
    on segment and employment; spending scales with income and tier."""
    n = len(customers)
    segment = customers["segment"].to_numpy()
    employment = customers["employment_status"].to_numpy()
    income = customers["annual_income"].to_numpy()

    has_debit = rng.random(n) < 0.80
    employment_factor = np.select(
        [employment == "student", employment == "unemployed"], [0.3, 0.2], default=1.0
    )
    credit_prob = pd.Series(segment).map(CREDIT_CARD_PROB_BY_SEGMENT).to_numpy() * employment_factor
    has_credit = rng.random(n) < credit_prob
    tier_probs = np.array([CREDIT_TIER_PROBS_BY_SEGMENT[s] for s in segment[has_credit]])
    credit_tier = draw_from_row_probabilities(rng, tier_probs, CREDIT_CARD_TIERS)

    debit_owner = np.flatnonzero(has_debit)
    credit_owner = np.flatnonzero(has_credit)
    owner = np.concatenate([debit_owner, credit_owner])
    card_type = np.concatenate([np.full(len(debit_owner), "Debit", dtype=object), credit_tier])

    median_spending = np.where(
        card_type == "Debit",
        0.016 * income[owner],
        0.010 * income[owner] * pd.Series(card_type).map(CREDIT_TIER_SPENDING_MULTIPLIER).fillna(1.0).to_numpy(),
    )
    sigma = np.where(card_type == "Debit", 0.6, 0.8)
    monthly_spending = np.round(lognormal(rng, median_spending, sigma), 2)

    cards = pd.DataFrame({
        "customer_id": customers["customer_id"].to_numpy()[owner],
        "card_type": card_type,
        "annual_fee": pd.Series(card_type).map(CARD_ANNUAL_FEE_CHF).to_numpy(),
        "monthly_spending": monthly_spending,
    })
    cards = cards.sort_values(["customer_id", "card_type"], kind="stable").reset_index(drop=True)
    cards.insert(0, "card_id", 500_001 + np.arange(len(cards)))
    return cards


def draw_mortgage_owners(rng, customers):
    """Mortgage probability = age-band base * income factor * employment factor."""
    age = customers["age"].to_numpy()
    income = customers["annual_income"].to_numpy()
    employment = customers["employment_status"].to_numpy()
    bands = age_band(age, [25, 35, 50, 65], ["18-24", "25-34", "35-49", "50-64", "65+"])
    base = pd.Series(bands).map(MORTGAGE_BASE_PROB_BY_AGE_BAND).to_numpy()
    income_factor = np.clip((income / REFERENCE_INCOME_CHF) ** 0.8, 0.2, 2.5)
    employment_factor = np.select(
        [employment == "student", employment == "unemployed"], [0.0, 0.2], default=1.0
    )
    probability = np.minimum(base * income_factor * employment_factor, 0.90)
    return np.flatnonzero(rng.random(len(customers)) < probability)


def generate_mortgages(rng, customers):
    """One mortgage per owning customer, with loan-to-value of at most 80%.

    property_value is the current valuation. Each loan starts at 50-80% LTV and
    is amortized by 1% of the property value per year (floor: 35% LTV).
    Maturity is always after origination and after the reference date.
    """
    owner = draw_mortgage_owners(rng, customers)
    n = len(owner)
    age = customers["age"].to_numpy()[owner]
    income = customers["annual_income"].to_numpy()[owner]
    canton = customers["canton"].to_numpy()[owner]
    start = customers["relationship_start_date"].to_numpy().astype("datetime64[D]")[owner]

    premium = pd.Series(canton).map(CANTON_PROPERTY_PREMIUM).fillna(1.0).to_numpy()
    property_value = np.maximum(np.round(lognormal(rng, 6.5 * income * premium, 0.35), -3), 250_000)

    # Origination: within the last 10 years, after the relationship start and
    # after the customer turned 21, and at least 30 days before the reference date.
    earliest = np.maximum.reduce([
        start,
        np.full(n, REFERENCE_DATE - np.timedelta64(int(10 * DAYS_PER_YEAR), "D")),
        days_before_reference(np.round((age - 21) * DAYS_PER_YEAR).astype(int)),
    ])
    latest = REFERENCE_DATE - np.timedelta64(30, "D")
    span = np.maximum(days_between(earliest, latest), 0)
    origination_date = earliest + np.floor(rng.random(n) * (span + 1)).astype(int).astype("timedelta64[D]")
    days_since_origination = days_between(origination_date, REFERENCE_DATE)
    years_since_origination = days_since_origination / DAYS_PER_YEAR

    initial_ltv = rng.uniform(0.50, MAX_LTV, n)
    current_ltv = np.maximum(initial_ltv - 0.01 * years_since_origination, 0.35)
    outstanding_principal = np.floor(property_value * current_ltv / 1_000) * 1_000

    mortgage_type = rng.choice(MORTGAGE_TYPES, size=n, p=MORTGAGE_TYPE_PROBS).astype(object)
    origination_year = origination_date.astype("datetime64[Y]").astype(int) + 1970
    mortgage_type[(mortgage_type == "SARON") & (origination_year < SARON_FIRST_YEAR)] = "Fixed"
    fixed_rate = pd.Series(origination_year).map(FIXED_RATE_BY_YEAR).to_numpy(dtype=float)
    base_rate = np.select(
        [mortgage_type == "Fixed", mortgage_type == "SARON"], [fixed_rate, SARON_RATE], default=VARIABLE_RATE
    )
    interest_rate = np.round(np.maximum(base_rate + rng.normal(0, 0.0010, n), 0.0050), 4)

    # Term: a typical term per type, extended to the shortest standard term
    # that ends after the reference date (i.e. the mortgage is still active).
    typical_term = np.select(
        [mortgage_type == "Fixed", mortgage_type == "SARON"],
        [rng.choice([2, 5, 7, 10, 15], size=n, p=[0.10, 0.35, 0.20, 0.25, 0.10]), rng.choice([3, 5], size=n)],
        default=1,
    )
    terms = np.array(MORTGAGE_TERMS_YEARS)
    term_days = np.round(terms * DAYS_PER_YEAR).astype(int)
    shortest_active_term = terms[np.searchsorted(term_days, days_since_origination, side="right")]
    term_years = np.maximum(typical_term, shortest_active_term)
    maturity_date = origination_date + np.round(term_years * DAYS_PER_YEAR).astype(int).astype("timedelta64[D]")

    return pd.DataFrame({
        "mortgage_id": 700_001 + np.arange(n),
        "customer_id": customers["customer_id"].to_numpy()[owner],
        "outstanding_principal": outstanding_principal,
        "property_value": property_value,
        "interest_rate": interest_rate,
        "mortgage_type": mortgage_type,
        "origination_date": origination_date,
        "maturity_date": maturity_date,
    })


def generate_investments(rng, customers):
    """Investment ownership and assets rise with segment and income.

    The product depends on portfolio size (mandates need larger assets),
    the fee rate on the product and size, and the risk profile on age.
    """
    segment = customers["segment"].to_numpy()
    age = customers["age"].to_numpy()
    probability = pd.Series(segment).map(INVESTMENT_PROB_BY_SEGMENT).to_numpy() * np.where(age < 25, 0.5, 1.0)
    owner = np.flatnonzero(rng.random(len(customers)) < probability)
    n = len(owner)
    income = customers["annual_income"].to_numpy()[owner]
    owner_segment = segment[owner]
    owner_age = age[owner]

    ratio = pd.Series(owner_segment).map(AUM_INCOME_RATIO).to_numpy()
    aum = np.maximum(np.round(lognormal(rng, income * ratio, 0.9), 2), 1_000.0)

    product_probs = np.select(
        [aum[:, None] < 50_000, aum[:, None] < 500_000],
        [np.array([0.60, 0.40, 0.00, 0.00]), np.array([0.10, 0.35, 0.55, 0.00])],
        default=np.array([0.00, 0.10, 0.35, 0.55]),
    )
    product_type = draw_from_row_probabilities(rng, product_probs, INVESTMENT_PRODUCTS)
    fee_rate = pd.Series(product_type).map(MANAGEMENT_FEE_RATE).to_numpy()
    fee_rate = np.round(np.where(aum >= LARGE_PORTFOLIO_CHF, fee_rate - LARGE_PORTFOLIO_FEE_DISCOUNT, fee_rate), 4)

    bands = age_band(owner_age, [40, 65], ["<40", "40-64", "65+"])
    risk_table = {"<40": [0.15, 0.40, 0.45], "40-64": [0.25, 0.50, 0.25], "65+": [0.50, 0.40, 0.10]}
    risk_probs = np.array([risk_table[b] for b in bands])
    risk_profile = draw_from_row_probabilities(rng, risk_probs, RISK_PROFILES)

    return pd.DataFrame({
        "portfolio_id": 800_001 + np.arange(n),
        "customer_id": customers["customer_id"].to_numpy()[owner],
        "product_type": product_type,
        "aum": aum,
        "management_fee_rate": fee_rate,
        "risk_profile": risk_profile,
    })


def draw_transaction_categories(rng, account_type):
    """Category depends on the account type (e.g. salaries go to current accounts)."""
    category = np.empty(len(account_type), dtype=object)
    for acc_type, probs in CATEGORY_PROBS_BY_ACCOUNT_TYPE.items():
        mask = account_type == acc_type
        category[mask] = rng.choice(list(probs), size=mask.sum(), p=list(probs.values()))
    return category


def draw_transaction_amounts(rng, category, income):
    """Signed CHF amounts: credits positive, debits negative.

    Each category has a lognormal size that scales with income ** elasticity.
    """
    amount = np.zeros(len(category))
    for name, (sign, median, sigma, elasticity, _) in CATEGORY_PARAMS.items():
        mask = category == name
        if not mask.any():
            continue
        if name == "Income":  # monthly salary, pension or benefits
            size = income[mask] / 12 * rng.uniform(0.95, 1.05, mask.sum())
        else:
            scale = (income[mask] / REFERENCE_INCOME_CHF) ** elasticity
            size = lognormal(rng, median * scale, sigma)
        if name == "Cash Withdrawal":
            size = np.maximum(np.round(size / 20) * 20, 20)  # ATM notes
        if name == "Pillar 3a Contribution":
            size = np.minimum(size, PILLAR_3A_MAX_PAYMENT_CHF)
        amount[mask] = sign * np.maximum(np.round(size, 2), 0.05)
    return amount


def assign_channels(rng, category, age):
    """Channel from the category's channel profile; 'Digital' becomes
    Mobile or Online, with younger customers using Mobile more often."""
    channel = np.empty(len(category), dtype=object)
    for name, params in CATEGORY_PARAMS.items():
        mask = category == name
        profile = CHANNEL_PROFILES[params[4]]
        channel[mask] = rng.choice(list(profile), size=mask.sum(), p=list(profile.values()))

    digital = channel == "Digital"
    mobile_share = np.select([age < 40, age < 65], [0.75, 0.55], default=0.30)
    channel[digital] = np.where(rng.random(digital.sum()) < mobile_share[digital], "Mobile", "Online")
    return channel


def generate_transactions(rng, customers, accounts):
    """A sample of 24 months of activity, spread across accounts.

    Accounts are drawn with probability proportional to activity weight
    (by type and income) times the number of days they were open in the
    window. Each date is after the opening date and on/before the reference date.
    """
    owner = accounts["customer_id"].to_numpy() - 1  # customer_id = row index + 1
    income = customers["annual_income"].to_numpy()[owner]
    age = customers["age"].to_numpy()[owner]
    account_type = accounts["account_type"].to_numpy()
    opening = accounts["opening_date"].to_numpy().astype("datetime64[D]")

    first_possible_day = np.maximum(opening + np.timedelta64(1, "D"), TRANSACTION_START)
    active_days = days_between(first_possible_day, REFERENCE_DATE) + 1
    weight = (
        pd.Series(account_type).map(ACCOUNT_ACTIVITY_WEIGHT).to_numpy()
        * (income / REFERENCE_INCOME_CHF) ** 0.2
        * active_days
    )
    idx = rng.choice(len(accounts), size=N_TRANSACTIONS, p=weight / weight.sum())

    day_offset = np.floor(rng.random(N_TRANSACTIONS) * active_days[idx]).astype(int)
    transaction_date = first_possible_day[idx] + day_offset.astype("timedelta64[D]")
    category = draw_transaction_categories(rng, account_type[idx])
    amount = draw_transaction_amounts(rng, category, income[idx])
    channel = assign_channels(rng, category, age[idx])

    transactions = pd.DataFrame({
        "account_id": accounts["account_id"].to_numpy()[idx],
        "transaction_date": transaction_date,
        "amount": amount,
        "category": category,
        "channel": channel,
    })
    transactions = transactions.sort_values(["transaction_date", "account_id"], kind="stable").reset_index(drop=True)
    transactions.insert(0, "transaction_id", np.arange(1, N_TRANSACTIONS + 1, dtype=np.int64))
    return transactions


def generate_clean_data(rng):
    """Generate all clean tables in dependency order."""
    customers = generate_customers(rng)
    accounts = generate_accounts(rng, customers)
    return {
        "customers": customers,
        "accounts": accounts,
        "cards": generate_cards(rng, customers),
        "mortgages": generate_mortgages(rng, customers),
        "investments": generate_investments(rng, customers),
        "transactions": generate_transactions(rng, customers, accounts),
    }


# ===========================================================================
# Validation of the clean data
# ===========================================================================

def check(condition, message):
    """Raise an error if a constraint fails (unlike assert, never disabled)."""
    if not bool(condition):
        raise ValueError(f"Clean data constraint failed: {message}")


def validate_clean_data(clean):
    """Check the financial and relational constraints before any corruption."""
    customers, accounts, cards = clean["customers"], clean["accounts"], clean["cards"]
    mortgages, investments, transactions = clean["mortgages"], clean["investments"], clean["transactions"]
    reference = pd.Timestamp(str(REFERENCE_DATE))
    customer_ids = set(customers["customer_id"])

    # Unique primary keys and complete values.
    for name, key in [("customers", "customer_id"), ("accounts", "account_id"), ("cards", "card_id"),
                      ("mortgages", "mortgage_id"), ("investments", "portfolio_id"),
                      ("transactions", "transaction_id")]:
        check(clean[name][key].is_unique, f"{name}.{key} is unique")
        check(clean[name].notna().all().all(), f"{name} has no missing values")

    # Customers.
    check(customers["age"].between(18, 90).all(), "age between 18 and 90")
    check((customers["annual_income"] > 0).all(), "income is positive")
    check((customers["relationship_start_date"] <= reference).all(), "relationship starts by the reference date")
    check((customers["updated_at"] > customers["relationship_start_date"]).all(), "updated_at after relationship start")
    check((customers["updated_at"] < reference + pd.Timedelta(days=1)).all(), "updated_at by the reference date")

    # Referential integrity of every child table.
    for name in ["accounts", "cards", "mortgages", "investments"]:
        check(clean[name]["customer_id"].isin(customer_ids).all(), f"{name}.customer_id exists in customers")
    check(transactions["account_id"].isin(accounts["account_id"]).all(), "transactions.account_id exists")
    check(set(accounts["customer_id"]) == customer_ids, "every customer has at least one account")

    # Accounts.
    check((accounts["balance"] >= 0).all(), "balances are non-negative")
    check(accounts["interest_rate"].between(0, 0.05).all(), "account rates are decimal fractions")
    start_by_customer = customers.set_index("customer_id")["relationship_start_date"]
    check((accounts["opening_date"] >= accounts["customer_id"].map(start_by_customer)).all(),
          "accounts open after the relationship start")
    check((accounts["opening_date"] < reference).all(), "accounts open before the reference date")

    # Cards.
    check((cards["annual_fee"] >= 0).all() and (cards["monthly_spending"] > 0).all(), "card fees and spending")

    # Mortgages.
    ltv = mortgages["outstanding_principal"] / mortgages["property_value"]
    check(ltv.between(0.30, MAX_LTV).all(), "loan-to-value between 30% and 80%")
    check((mortgages["maturity_date"] > mortgages["origination_date"]).all(), "maturity after origination")
    check((mortgages["origination_date"] <= reference).all(), "origination by the reference date")
    check((mortgages["maturity_date"] > reference).all(), "mortgages are still active")
    check(mortgages["interest_rate"].between(0.001, 0.06).all(), "mortgage rates are decimal fractions")

    # Investments.
    check((investments["aum"] > 0).all(), "assets under management are positive")
    check(investments["management_fee_rate"].between(0, 0.03).all(), "fee rates are decimal fractions")

    # Transactions.
    opening = transactions["account_id"].map(accounts.set_index("account_id")["opening_date"])
    check((transactions["transaction_date"] > opening).all(), "transactions after account opening")
    check((transactions["transaction_date"] <= reference).all(), "transactions by the reference date")
    check((transactions["transaction_date"] >= pd.Timestamp(str(TRANSACTION_START))).all(), "transactions in window")
    sign = transactions["category"].map({k: v[0] for k, v in CATEGORY_PARAMS.items()})
    check((np.sign(transactions["amount"]) == sign).all(), "amount sign matches category")
    check(len(transactions) == N_TRANSACTIONS, "exact number of transactions")


# ===========================================================================
# Data quality issue injection
# ===========================================================================

def pick_rows(rng, n_rows, share):
    """Choose round(share * n_rows) distinct row positions, sorted."""
    return np.sort(rng.choice(n_rows, size=int(round(share * n_rows)), replace=False))


def relabel_products(rng, values, variants, share):
    """Replace a share of canonical labels with legacy variants.

    Returns the new values and the number of records per variant label.
    """
    values = np.asarray(values, dtype=object).copy()
    rows = pick_rows(rng, len(values), share)
    for row in rows:  # loop over a few thousand rows only
        values[row] = rng.choice(variants[values[row]])
    counts = pd.Series(values[rows]).value_counts().sort_index()
    return values, {str(k): int(v) for k, v in counts.items()}


def format_dates_mixed(rng, dates, share_alternative, default_format, alternative_format):
    """Render dates as strings, using the alternative format for a share of rows."""
    dates = pd.Series(pd.to_datetime(dates))
    use_alternative = np.zeros(len(dates), dtype=bool)
    use_alternative[pick_rows(rng, len(dates), share_alternative)] = True
    text = dates.dt.strftime(default_format)
    text[use_alternative] = dates[use_alternative].dt.strftime(alternative_format)
    return text.to_numpy(dtype=object), int((~use_alternative).sum()), int(use_alternative.sum())


def inject_customer_issues(rng, customers):
    """Customers.xlsx: CUST- prefixed IDs (A), older duplicates (B),
    missing segments (D) and mixed relationship_start_date formats (F)."""
    raw = customers.copy()

    # B: older duplicates with an earlier update timestamp and older values.
    dup_rows = pick_rows(rng, len(raw), CUSTOMER_DUPLICATE_SHARE)
    older = raw.iloc[dup_rows].copy()
    gap = older["updated_at"] - older["relationship_start_date"]
    older["updated_at"] = (older["relationship_start_date"] + gap * rng.uniform(0.05, 0.95, len(older))).dt.floor("s")
    older["annual_income"] = np.round(older["annual_income"] * rng.uniform(0.85, 0.98, len(older)), -2)
    moved = rng.random(len(older)) < 0.10  # some customers lived in another canton before
    older.loc[moved, "canton"] = rng.choice(list(CANTON_WEIGHTS), size=int(moved.sum()))
    # A redrawn canton can equal the original one, so count real changes only.
    canton_changed = older["canton"].to_numpy() != customers["canton"].to_numpy()[dup_rows]
    raw = pd.concat([raw, older], ignore_index=True)
    raw = raw.sort_values(["customer_id", "updated_at"], kind="stable").reset_index(drop=True)

    # D: missing segment in a controlled subset of the raw records.
    missing_rows = pick_rows(rng, len(raw), MISSING_SEGMENT_SHARE)
    raw["segment"] = raw["segment"].astype(object)
    raw.loc[missing_rows, "segment"] = None

    # F: mostly ISO dates, a share in Swiss DD.MM.YYYY format.
    raw["relationship_start_date"], n_iso, n_swiss = format_dates_mixed(
        rng, raw["relationship_start_date"], CUSTOMER_SWISS_DATE_SHARE, "%Y-%m-%d", "%d.%m.%Y"
    )

    # A: the CRM export uses the CUST- prefix.
    raw["customer_id"] = format_customer_id(raw["customer_id"], "prefixed").to_numpy()

    counts = {
        "A_customer_id_format": {"CUST-<id>": len(raw)},
        "B_older_duplicate_records": len(older),
        "B_customers_with_duplicates": int(older["customer_id"].nunique()),
        "B_duplicates_with_changed_canton": int(canton_changed.sum()),
        "D_missing_segment": int(raw["segment"].isna().sum()),
        "F_relationship_start_date_formats": {"YYYY-MM-DD": n_iso, "DD.MM.YYYY": n_swiss},
    }
    return raw, counts


def build_orphan_accounts(rng, accounts):
    """E: extra account records that reference nonexistent customers."""
    n = N_ORPHAN_ACCOUNTS
    opening = REFERENCE_DATE - rng.integers(400, 3_000, n).astype("timedelta64[D]")
    account_type = rng.choice(["Current", "Savings"], size=n).astype(object)
    return pd.DataFrame({
        "account_id": accounts["account_id"].max() + 1 + np.arange(n),
        "customer_id": ORPHAN_CUSTOMER_ID_START + np.arange(n),
        "account_type": account_type,
        "balance": np.round(lognormal(rng, np.full(n, 5_000.0), 1.0), 2),
        "interest_rate": np.where(account_type == "Savings", 0.0040, 0.0),
        "annual_fee": np.where(account_type == "Current", CURRENT_ACCOUNT_FEE_CHF, 0.0),
        "opening_date": opening,
    })


def inject_account_issues(rng, accounts):
    """access_accounts.csv: zero-padded IDs (A), non-standard account types (C),
    orphan accounts (E) and mixed opening_date formats (F)."""
    orphans = build_orphan_accounts(rng, accounts)
    raw = pd.concat([accounts, orphans], ignore_index=True)

    raw["account_type"], label_counts = relabel_products(
        rng, raw["account_type"], ACCOUNT_TYPE_VARIANTS, ACCOUNT_RELABEL_SHARE
    )
    # The legacy Access database used Swiss DD.MM.YYYY dates, later partly ISO.
    raw["opening_date"], n_swiss, n_iso = format_dates_mixed(
        rng, raw["opening_date"], ACCOUNT_ISO_DATE_SHARE, "%d.%m.%Y", "%Y-%m-%d"
    )
    raw["customer_id"] = format_customer_id(raw["customer_id"], "zero_padded").to_numpy()

    counts = {
        "A_customer_id_format": {"000000 (6-digit zero-padded)": len(raw)},
        "C_non_standard_account_type": {"total": sum(label_counts.values()), "by_raw_value": label_counts},
        "E_orphan_accounts": len(orphans),
        "F_opening_date_formats": {"DD.MM.YYYY": n_swiss, "YYYY-MM-DD": n_iso},
    }
    return raw, counts


def inject_card_issues(rng, cards):
    """access_cards.csv: plain integer IDs (A) and non-standard card types (C)."""
    raw = cards.copy()
    raw["card_type"], label_counts = relabel_products(rng, raw["card_type"], CARD_TYPE_VARIANTS, CARD_RELABEL_SHARE)
    raw["customer_id"] = format_customer_id(raw["customer_id"], "plain").to_numpy()
    counts = {
        "A_customer_id_format": {"<id> (plain integer as text)": len(raw)},
        "C_non_standard_card_type": {"total": sum(label_counts.values()), "by_raw_value": label_counts},
    }
    return raw, counts


def inject_legacy_db_issues(rng, mortgages, investments, customers):
    """legacy_banking.duckdb: customers migrated from a former regional bank
    system keep their legacy ID (RB-xxxxx) instead of the bank's ID (A).
    The mapping file translates legacy IDs back to customer IDs."""
    legacy_rows = pick_rows(rng, len(customers), LEGACY_CUSTOMER_SHARE)
    legacy_customers = customers["customer_id"].to_numpy()[legacy_rows]
    legacy_numbers = rng.choice(np.arange(10_000, 100_000), size=len(legacy_customers), replace=False)
    mapping = pd.DataFrame({
        "legacy_customer_id": [f"RB-{n}" for n in legacy_numbers],
        "customer_id": legacy_customers,
        "legacy_system": "former_regional_bank",
    })
    to_legacy = dict(zip(mapping["customer_id"], mapping["legacy_customer_id"]))

    def replace_ids(table):
        raw = table.copy()
        plain = format_customer_id(raw["customer_id"], "plain")
        legacy = raw["customer_id"].map(to_legacy)
        raw["customer_id"] = legacy.fillna(plain).to_numpy(dtype=object)
        return raw, int(legacy.notna().sum())

    raw_mortgages, n_legacy_mortgages = replace_ids(mortgages)
    raw_investments, n_legacy_investments = replace_ids(investments)
    counts = {
        "mortgages": {"<id> (plain)": len(raw_mortgages) - n_legacy_mortgages, "RB-<legacy id>": n_legacy_mortgages},
        "investments": {"<id> (plain)": len(raw_investments) - n_legacy_investments,
                        "RB-<legacy id>": n_legacy_investments},
        "mapping_file_rows": len(mapping),
    }
    return raw_mortgages, raw_investments, mapping, counts


def inject_transaction_issues(rng, transactions):
    """transactions.parquet: exact duplicate rows (B), e.g. from a re-delivered batch."""
    dup_rows = pick_rows(rng, len(transactions), TRANSACTION_DUPLICATE_SHARE)
    raw = pd.concat([transactions, transactions.iloc[dup_rows]], ignore_index=True)
    raw = raw.sort_values(["transaction_date", "transaction_id"], kind="stable").reset_index(drop=True)
    return raw, {"B_exact_duplicate_records": len(dup_rows)}


def inject_data_quality_issues(rng, clean):
    """Apply all six issue categories to copies of the clean tables."""
    customers, customer_counts = inject_customer_issues(rng, clean["customers"])
    accounts, account_counts = inject_account_issues(rng, clean["accounts"])
    cards, card_counts = inject_card_issues(rng, clean["cards"])
    mortgages, investments, mapping, legacy_counts = inject_legacy_db_issues(
        rng, clean["mortgages"], clean["investments"], clean["customers"]
    )
    transactions, transaction_counts = inject_transaction_issues(rng, clean["transactions"])

    raw = {
        "customers": customers, "accounts": accounts, "cards": cards, "mortgages": mortgages,
        "investments": investments, "transactions": transactions, "customer_id_mapping": mapping,
    }
    issues = {
        "A_inconsistent_customer_identifiers": {
            "customers.xlsx": customer_counts["A_customer_id_format"],
            "access_accounts.csv": account_counts["A_customer_id_format"],
            "access_cards.csv": card_counts["A_customer_id_format"],
            "legacy_banking.duckdb/mortgages": legacy_counts["mortgages"],
            "legacy_banking.duckdb/investments": legacy_counts["investments"],
            "customer_id_mapping.csv_rows": legacy_counts["mapping_file_rows"],
        },
        "B_duplicate_records": {
            "customers.xlsx_older_duplicates": customer_counts["B_older_duplicate_records"],
            "customers.xlsx_customers_affected": customer_counts["B_customers_with_duplicates"],
            "customers.xlsx_duplicates_with_changed_canton": customer_counts["B_duplicates_with_changed_canton"],
            "transactions.parquet_exact_duplicates": transaction_counts["B_exact_duplicate_records"],
        },
        "C_inconsistent_product_classifications": {
            "access_accounts.csv/account_type": account_counts["C_non_standard_account_type"],
            "access_cards.csv/card_type": card_counts["C_non_standard_card_type"],
        },
        "D_missing_values": {"customers.xlsx/segment": customer_counts["D_missing_segment"]},
        "E_referential_integrity": {"access_accounts.csv_orphan_accounts": account_counts["E_orphan_accounts"]},
        "F_inconsistent_date_formats": {
            "customers.xlsx/relationship_start_date": customer_counts["F_relationship_start_date_formats"],
            "access_accounts.csv/opening_date": account_counts["F_opening_date_formats"],
        },
    }
    return raw, issues


# ===========================================================================
# Output
# ===========================================================================

def remove_previous_outputs():
    """Delete earlier outputs so a rerun never appends to old data."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for path in OUTPUT_FILES.values():
        path.unlink(missing_ok=True)
    (RAW_DIR / "legacy_banking.duckdb.wal").unlink(missing_ok=True)


def sql_path(path):
    """A file path as a SQL string literal (forward slashes, quotes escaped)."""
    return "'" + path.as_posix().replace("'", "''") + "'"


def write_legacy_duckdb(mortgages, investments):
    """Create the legacy DuckDB database with explicitly typed tables.

    Money uses DECIMAL (exact) rather than DOUBLE. customer_id is VARCHAR
    because it mixes plain IDs and RB- legacy IDs.
    """
    con = duckdb.connect(str(OUTPUT_FILES["legacy_db"]))
    try:
        con.execute("""
            CREATE TABLE mortgages (
                mortgage_id           INTEGER PRIMARY KEY,
                customer_id           VARCHAR NOT NULL,
                outstanding_principal DECIMAL(14, 2),  -- CHF
                property_value        DECIMAL(14, 2),  -- CHF, current valuation
                interest_rate         DECIMAL(6, 4),   -- decimal fraction, 0.0150 = 1.50%
                mortgage_type         VARCHAR,
                origination_date      DATE,
                maturity_date         DATE
            )
        """)
        con.execute("""
            CREATE TABLE investments (
                portfolio_id        INTEGER PRIMARY KEY,
                customer_id         VARCHAR NOT NULL,
                product_type        VARCHAR,
                aum                 DECIMAL(16, 2),  -- CHF
                management_fee_rate DECIMAL(6, 4),   -- decimal fraction per year
                risk_profile        VARCHAR
            )
        """)
        # register() makes a pandas DataFrame queryable as a view inside DuckDB.
        con.register("mortgages_df", mortgages)
        con.register("investments_df", investments)
        con.execute("INSERT INTO mortgages SELECT * FROM mortgages_df")
        con.execute("INSERT INTO investments SELECT * FROM investments_df")
    finally:
        con.close()


def write_transactions_parquet(transactions):
    """Write the Parquet file with DuckDB's COPY ... TO (no pyarrow needed)."""
    con = duckdb.connect()  # temporary in-memory database
    try:
        con.register("transactions_df", transactions)
        con.execute(f"""
            COPY (
                SELECT
                    CAST(transaction_id AS BIGINT)        AS transaction_id,
                    CAST(account_id AS INTEGER)           AS account_id,
                    CAST(transaction_date AS DATE)        AS transaction_date,
                    CAST(amount AS DECIMAL(12, 2))        AS amount,  -- CHF, signed
                    category,
                    channel
                FROM transactions_df
            ) TO {sql_path(OUTPUT_FILES["transactions"])} (FORMAT parquet, COMPRESSION zstd)
        """)
    finally:
        con.close()


def write_outputs(raw):
    """Write every raw source in its legacy format."""
    raw["customers"].to_excel(OUTPUT_FILES["customers"], sheet_name="customers", index=False, engine="openpyxl")
    raw["accounts"].to_csv(OUTPUT_FILES["accounts"], index=False, encoding="utf-8")
    raw["cards"].to_csv(OUTPUT_FILES["cards"], index=False, encoding="utf-8")
    raw["customer_id_mapping"].to_csv(OUTPUT_FILES["id_mapping"], index=False, encoding="utf-8")
    write_legacy_duckdb(raw["mortgages"], raw["investments"])
    write_transactions_parquet(raw["transactions"])


def build_report(clean, raw, issues):
    """Collect seed, reference date, record counts and issue counts."""
    return {
        "description": "Synthetic data for a fictional Swiss retail bank. Not real customer data.",
        "random_seed": SEED,
        "reference_date": str(REFERENCE_DATE),
        "transaction_window": {"start": str(TRANSACTION_START), "end": str(REFERENCE_DATE)},
        "reporting_currency": "CHF",
        "clean_record_counts": {name: len(df) for name, df in clean.items()},
        "raw_record_counts": {
            "customers.xlsx": len(raw["customers"]),
            "access_accounts.csv": len(raw["accounts"]),
            "access_cards.csv": len(raw["cards"]),
            "legacy_banking.duckdb/mortgages": len(raw["mortgages"]),
            "legacy_banking.duckdb/investments": len(raw["investments"]),
            "transactions.parquet": len(raw["transactions"]),
            "customer_id_mapping.csv": len(raw["customer_id_mapping"]),
        },
        "data_quality_issues": issues,
    }


def write_report(report):
    """Save the generation report as formatted JSON."""
    with OUTPUT_FILES["report"].open("w", encoding="utf-8") as file:
        json.dump(report, file, indent=2)


def main():
    # Two independent random streams derived from the same seed: changing the
    # issue injection never changes the clean data, and vice versa.
    clean_seed, issue_seed = np.random.SeedSequence(SEED).spawn(2)
    clean_rng = np.random.default_rng(clean_seed)
    issue_rng = np.random.default_rng(issue_seed)

    print("Generating clean data...")
    clean = generate_clean_data(clean_rng)
    validate_clean_data(clean)
    print("Clean data passed all constraint checks.")

    print("Injecting data quality issues...")
    raw, issues = inject_data_quality_issues(issue_rng, clean)

    print(f"Writing files to {RAW_DIR} ...")
    remove_previous_outputs()
    write_outputs(raw)
    report = build_report(clean, raw, issues)
    write_report(report)

    print(json.dumps(report["raw_record_counts"], indent=2))
    print("Done.")


if __name__ == "__main__":
    main()
