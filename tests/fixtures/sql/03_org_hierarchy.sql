-- Valid WITH RECURSIVE hierarchy CTE (SQLite / DuckDB / Snowflake / Postgres compatible)
WITH RECURSIVE org_tree(emp_id, manager_id, depth) AS (
    SELECT id, manager_id, 0
    FROM raw.employees
    WHERE manager_id IS NULL
    UNION ALL
    SELECT e.id, e.manager_id, t.depth + 1
    FROM raw.employees e
    JOIN org_tree t ON e.manager_id = t.emp_id
)
SELECT emp_id, manager_id, depth
FROM org_tree;
