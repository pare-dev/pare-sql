-- Clean Postgres materialized view building on analytics.stg_orders
CREATE MATERIALIZED VIEW IF NOT EXISTS analytics.customer_summary AS
WITH customer_totals AS (
    SELECT
        customer_id,
        COUNT(*) AS order_count,
        SUM(total_amount) AS lifetime_value
    FROM analytics.stg_orders
    GROUP BY customer_id
)
SELECT
    c.customer_id,
    c.order_count,
    c.lifetime_value
FROM customer_totals c
JOIN raw.customers rc ON c.customer_id = rc.id;
