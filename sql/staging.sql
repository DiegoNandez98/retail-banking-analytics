CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS quarantine;

CREATE OR REPLACE TABLE staging.customers AS
SELECT
    CAST(REPLACE(customer_id, 'CUST-', '') AS INTEGER) AS customer_id,
    CAST(age AS INTEGER) AS age,
    canton,
    COALESCE(segment, 'Unknown') AS segment,
    CAST(annual_income AS DECIMAL(14, 2)) AS annual_income,
    CAST(
        STRPTIME(relationship_start_date, ['%Y-%m-%d', '%d.%m.%Y'])
        AS DATE
    ) AS relationship_start_date,
    employment_status,
    CAST(updated_at AS TIMESTAMP) AS updated_at
FROM raw.customers
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY customer_id
    ORDER BY updated_at DESC
) = 1;


CREATE OR REPLACE TEMP TABLE accounts_normalized AS
SELECT
    CAST(account_id AS INTEGER) AS account_id,
    CAST(customer_id AS INTEGER) AS customer_id,

    CASE
        WHEN LOWER(account_type) IN (
            'current', 'cur', 'current account'
        ) THEN 'Current'

        WHEN LOWER(account_type) IN (
            'savings', 'sav', 'savings account'
        ) THEN 'Savings'

        WHEN LOWER(account_type) IN (
            'pillar 3a', 'p3a', '3a'
        ) THEN 'Pillar 3a'
    END AS account_type,

    CAST(balance AS DECIMAL(14, 2)) AS balance,
    CAST(interest_rate AS DECIMAL(6, 4)) AS interest_rate,
    CAST(annual_fee AS DECIMAL(12, 2)) AS annual_fee,
    CAST(
        STRPTIME(opening_date, ['%Y-%m-%d', '%d.%m.%Y'])
        AS DATE
    ) AS opening_date

FROM raw.accounts;


CREATE OR REPLACE TABLE quarantine.accounts AS
SELECT
    a.*,
    'Customer not found' AS rejection_reason
FROM accounts_normalized AS a
ANTI JOIN staging.customers AS c
    ON a.customer_id = c.customer_id;


CREATE OR REPLACE TABLE staging.accounts AS
SELECT a.*
FROM accounts_normalized AS a
SEMI JOIN staging.customers AS c
    ON a.customer_id = c.customer_id;


CREATE OR REPLACE TABLE staging.cards AS
SELECT
    CAST(card_id AS INTEGER) AS card_id,
    CAST(customer_id AS INTEGER) AS customer_id,

    CASE
        WHEN LOWER(card_type) IN (
            'debit', 'deb', 'debit card'
        ) THEN 'Debit'

        WHEN LOWER(card_type) IN (
            'credit classic', 'cc-classic', 'classic'
        ) THEN 'Credit Classic'

        WHEN LOWER(card_type) IN (
            'credit gold', 'cc-gold', 'gold'
        ) THEN 'Credit Gold'

        WHEN LOWER(card_type) IN (
            'credit platinum', 'cc-plat', 'platinum'
        ) THEN 'Credit Platinum'
    END AS card_type,

    CAST(annual_fee AS DECIMAL(12, 2)) AS annual_fee,
    CAST(monthly_spending AS DECIMAL(14, 2)) AS monthly_spending

FROM raw.cards;


CREATE OR REPLACE TABLE staging.customer_id_mapping AS
SELECT
    legacy_customer_id,
    CAST(customer_id AS INTEGER) AS customer_id,
    legacy_system
FROM raw.customer_id_mapping;


CREATE OR REPLACE TABLE staging.mortgages AS
SELECT
    m.mortgage_id,
    COALESCE(
        TRY_CAST(m.customer_id AS INTEGER),
        mapping.customer_id
    ) AS customer_id,
    m.outstanding_principal,
    m.property_value,
    m.interest_rate,
    m.mortgage_type,
    m.origination_date,
    m.maturity_date
FROM raw.mortgages AS m
LEFT JOIN staging.customer_id_mapping AS mapping
    ON m.customer_id = mapping.legacy_customer_id;


CREATE OR REPLACE TABLE staging.investments AS
SELECT
    i.portfolio_id,
    COALESCE(
        TRY_CAST(i.customer_id AS INTEGER),
        mapping.customer_id
    ) AS customer_id,
    i.product_type,
    i.aum,
    i.management_fee_rate,
    i.risk_profile
FROM raw.investments AS i
LEFT JOIN staging.customer_id_mapping AS mapping
    ON i.customer_id = mapping.legacy_customer_id;


CREATE OR REPLACE TABLE staging.transactions AS
SELECT DISTINCT
    transaction_id,
    account_id,
    transaction_date,
    amount,
    category,
    channel
FROM raw.transactions;
