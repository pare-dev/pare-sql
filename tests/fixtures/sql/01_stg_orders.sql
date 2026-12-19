-- Clean ANSI + Postgres multi-view pipeline (base staging view)
CREATE OR REPLACE VIEW analytics.stg_orders AS
SELECT
    o.order_id,
    o.customer_id,
    o.total_amount,
    CASE
        WHEN o.total_amount >= 500 THEN 'high'
        WHEN o.total_amount >= 100 THEN 'medium'
        ELSE 'low'
    END AS order_tier
FROM raw.orders o
WHERE o.status = 'completed';
