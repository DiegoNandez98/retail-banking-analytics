CREATE OR REPLACE TABLE mart.mortgage_portfolio AS

WITH metrics AS (

    SELECT
        m.*,
        c.segment,
        c.canton,

        outstanding_principal
            / NULLIF(property_value, 0) AS ltv,

        outstanding_principal * interest_rate
            AS annual_interest_income,

        DATE_DIFF(
            'day',
            DATE '2026-11-30',
            maturity_date
        ) AS days_to_maturity

    FROM staging.mortgages AS m
    JOIN staging.customers AS c
        ON m.customer_id = c.customer_id

)

SELECT
    *,

    CASE
        WHEN ltv IS NULL THEN 'Unknown'
        WHEN ltv <= 0.60 THEN 'Low'
        WHEN ltv <= 0.80 THEN 'Medium'
        ELSE 'High'
    END AS ltv_bucket,

    CASE
        WHEN days_to_maturity IS NULL THEN 'Unknown'
        WHEN days_to_maturity <= 0 THEN 'Matured'
        WHEN days_to_maturity <= 365 THEN '0-1 years'
        WHEN days_to_maturity <= 1095 THEN '1-3 years'
        WHEN days_to_maturity <= 1825 THEN '3-5 years'
        ELSE '5+ years'
    END AS maturity_bucket

FROM metrics;


CREATE OR REPLACE TABLE mart.ftp_sensitivity AS

WITH shocks(shock_bps) AS (

    VALUES (-100), (-50), (0), (50), (100)

),

portfolio AS (

    SELECT
        segment,
        ftp_rate,
        SUM(total_balance) AS deposits,
        SUM(mortgage_exposure) AS mortgages,
        SUM(contribution_margin) AS baseline_margin

    FROM mart.customer_profitability

    GROUP BY segment, ftp_rate

),

scenarios AS (

    SELECT
        p.*,
        s.shock_bps,

        CAST(
            s.shock_bps * 0.0001 AS DECIMAL(6,4)
        ) AS delta_rate

    FROM portfolio AS p
    CROSS JOIN shocks AS s

)

SELECT
    segment,
    shock_bps,

    ftp_rate + delta_rate AS scenario_ftp_rate,

    baseline_margin,

    (deposits - mortgages) * delta_rate
        AS margin_change,

    baseline_margin
        + (deposits - mortgages) * delta_rate
        AS scenario_margin

FROM scenarios;
