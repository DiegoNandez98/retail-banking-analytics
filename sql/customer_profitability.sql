CREATE OR REPLACE TABLE mart.customer_profitability AS

WITH assumptions AS (

    SELECT
        CAST(0.0100 AS DECIMAL(6, 4)) AS ftp_rate,
        100 AS base_customer_cost,
        20 AS cost_per_account,
        15 AS cost_per_card,
        150 AS cost_per_mortgage,
        75 AS cost_per_portfolio

),

components AS (

    SELECT
        c.*,

        p.ftp_rate,

        -- Deposit margin
        total_balance * p.ftp_rate
            - deposit_interest_expense
            AS deposit_margin,

        -- Mortgage margin
        mortgage_interest_income
            - mortgage_exposure * p.ftp_rate
            AS mortgage_margin,

        -- Fee income
        account_annual_fees
            + card_annual_fees
            + investment_annual_fees
            AS total_fee_income,

        -- Estimated servicing costs
        p.base_customer_cost
            + n_accounts * p.cost_per_account
            + n_cards * p.cost_per_card
            + n_mortgages * p.cost_per_mortgage
            + n_portfolios * p.cost_per_portfolio
            AS servicing_cost

    FROM mart.customer_360 AS c
    CROSS JOIN assumptions AS p

)

SELECT
    *,

    deposit_margin + mortgage_margin
        AS net_interest_contribution,

    deposit_margin
        + mortgage_margin
        + total_fee_income
        AS operating_contribution,

    deposit_margin
        + mortgage_margin
        + total_fee_income
        - servicing_cost
        AS contribution_margin

FROM components;
