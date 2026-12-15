CREATE SCHEMA IF NOT EXISTS mart;

CREATE OR REPLACE TABLE mart.customer_360 AS

WITH account_summary AS (

    SELECT
        customer_id,
        COUNT(*) AS n_accounts,
        SUM(balance) AS total_balance,
        SUM(annual_fee) AS account_annual_fees,
        SUM(balance * interest_rate) AS deposit_interest_expense
    FROM staging.accounts
    GROUP BY customer_id

),

card_summary AS (

    SELECT
        customer_id,
        COUNT(*) AS n_cards,
        COUNT(*) FILTER (
            WHERE card_type LIKE 'Credit%'
        ) AS n_credit_cards,
        SUM(annual_fee) AS card_annual_fees,
        SUM(monthly_spending) AS monthly_card_spending
    FROM staging.cards
    GROUP BY customer_id

),

mortgage_summary AS (

    SELECT
        customer_id,
        COUNT(*) AS n_mortgages,
        SUM(outstanding_principal) AS mortgage_exposure,
        SUM(property_value) AS total_property_value,
        SUM(
            outstanding_principal * interest_rate
        ) AS mortgage_interest_income
    FROM staging.mortgages
    GROUP BY customer_id

),

investment_summary AS (

    SELECT
        customer_id,
        COUNT(*) AS n_portfolios,
        SUM(aum) AS total_aum,
        SUM(
            aum * management_fee_rate
        ) AS investment_annual_fees
    FROM staging.investments
    GROUP BY customer_id

),

transaction_summary AS (

    SELECT
        a.customer_id,
        COUNT(*) AS n_transactions,
        SUM(ABS(t.amount)) AS transaction_volume,
        SUM(t.amount) AS net_transaction_flow,
        MAX(t.transaction_date) AS last_transaction_date
    FROM staging.transactions AS t
    JOIN staging.accounts AS a
        ON t.account_id = a.account_id
    GROUP BY a.customer_id

)

SELECT
    c.customer_id,
    c.age,
    c.canton,
    c.segment,
    c.annual_income,
    c.employment_status,
    c.relationship_start_date,

    DATE_DIFF(
        'day',
        c.relationship_start_date,
        DATE '2026-11-30'
    ) / 365.25 AS relationship_years,

    -- Accounts
    COALESCE(a.n_accounts, 0) AS n_accounts,
    COALESCE(a.total_balance, 0) AS total_balance,
    COALESCE(a.account_annual_fees, 0) AS account_annual_fees,
    COALESCE(a.deposit_interest_expense, 0) AS deposit_interest_expense,

    -- Cards
    COALESCE(card.n_cards, 0) AS n_cards,
    COALESCE(card.n_credit_cards, 0) AS n_credit_cards,
    COALESCE(card.card_annual_fees, 0) AS card_annual_fees,
    COALESCE(card.monthly_card_spending, 0) AS monthly_card_spending,

    -- Mortgages
    COALESCE(m.n_mortgages, 0) AS n_mortgages,
    COALESCE(m.mortgage_exposure, 0) AS mortgage_exposure,
    COALESCE(m.total_property_value, 0) AS total_property_value,
    COALESCE(m.mortgage_interest_income, 0) AS mortgage_interest_income,

    -- Investments
    COALESCE(i.n_portfolios, 0) AS n_portfolios,
    COALESCE(i.total_aum, 0) AS total_aum,
    COALESCE(i.investment_annual_fees, 0) AS investment_annual_fees,

    -- Transaction activity
    COALESCE(t.n_transactions, 0) AS n_transactions,
    COALESCE(t.transaction_volume, 0) AS transaction_volume,
    COALESCE(t.net_transaction_flow, 0) AS net_transaction_flow,
    t.last_transaction_date,

    -- Number of individual product holdings
    COALESCE(a.n_accounts, 0)
        + COALESCE(card.n_cards, 0)
        + COALESCE(m.n_mortgages, 0)
        + COALESCE(i.n_portfolios, 0)
        AS n_products,

    -- Number of distinct product families
    CAST(COALESCE(a.n_accounts, 0) > 0 AS INTEGER)
        + CAST(COALESCE(card.n_cards, 0) > 0 AS INTEGER)
        + CAST(COALESCE(m.n_mortgages, 0) > 0 AS INTEGER)
        + CAST(COALESCE(i.n_portfolios, 0) > 0 AS INTEGER)
        AS n_product_families

FROM staging.customers AS c

LEFT JOIN account_summary AS a
    ON c.customer_id = a.customer_id

LEFT JOIN card_summary AS card
    ON c.customer_id = card.customer_id

LEFT JOIN mortgage_summary AS m
    ON c.customer_id = m.customer_id

LEFT JOIN investment_summary AS i
    ON c.customer_id = i.customer_id

LEFT JOIN transaction_summary AS t
    ON c.customer_id = t.customer_id;
    