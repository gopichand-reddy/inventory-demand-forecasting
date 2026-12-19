-- Star schema: one fact table at order-line grain, with product, warehouse and date dimensions.
CREATE TABLE dim_product (
    product_key INTEGER PRIMARY KEY,
    sku VARCHAR NOT NULL UNIQUE,
    category VARCHAR NOT NULL,
    unit_cost DECIMAL(10, 2) NOT NULL CHECK (unit_cost > 0),
    case_pack INTEGER NOT NULL CHECK (case_pack > 0),
    lead_time_weeks INTEGER NOT NULL CHECK (lead_time_weeks > 0)
);
INSERT INTO dim_product
SELECT ROW_NUMBER() OVER (ORDER BY sku), sku, category, unit_cost, case_pack, lead_time_weeks
FROM raw_products;

CREATE TABLE dim_warehouse (
    warehouse_key INTEGER PRIMARY KEY,
    warehouse_id VARCHAR NOT NULL UNIQUE,
    warehouse_name VARCHAR NOT NULL,
    source_system VARCHAR NOT NULL
);
INSERT INTO dim_warehouse
SELECT ROW_NUMBER() OVER (ORDER BY warehouse_id), warehouse_id, warehouse_name, source_system
FROM raw_warehouses;

CREATE TABLE dim_date (
    date_key INTEGER PRIMARY KEY,
    full_date DATE NOT NULL UNIQUE,
    week_start DATE NOT NULL,
    month_number INTEGER NOT NULL,
    quarter_number INTEGER NOT NULL,
    year_number INTEGER NOT NULL
);
INSERT INTO dim_date
SELECT STRFTIME(d, '%Y%m%d')::INTEGER, d::DATE, DATE_TRUNC('week', d)::DATE,
       MONTH(d), QUARTER(d), YEAR(d)
FROM (
    SELECT UNNEST(GENERATE_SERIES(
        DATE_TRUNC('week', MIN(order_date)),
        DATE_TRUNC('week', MAX(order_date)) + INTERVAL 6 DAY,
        INTERVAL 1 DAY)) AS d
    FROM checked_orders
    WHERE rejection_reason IS NULL
);

CREATE TABLE fact_demand (
    order_line_id VARCHAR NOT NULL,
    date_key INTEGER NOT NULL REFERENCES dim_date (date_key),
    product_key INTEGER NOT NULL REFERENCES dim_product (product_key),
    warehouse_key INTEGER NOT NULL REFERENCES dim_warehouse (warehouse_key),
    units INTEGER NOT NULL CHECK (units > 0),
    PRIMARY KEY (warehouse_key, order_line_id)
);
INSERT INTO fact_demand
SELECT o.order_line_id, d.date_key, p.product_key, w.warehouse_key,
       o.quantity_reported * o.units_per_quantity
FROM checked_orders o
JOIN dim_date d ON d.full_date = o.order_date
JOIN dim_product p USING (sku)
JOIN dim_warehouse w USING (warehouse_id)
WHERE o.rejection_reason IS NULL;

-- Weekly series for forecasting. Weeks without orders are real zeros, not gaps.
CREATE VIEW mart_weekly_demand AS
WITH grid AS (
    SELECT p.product_key, p.sku, w.warehouse_key, w.warehouse_id, d.week_start
    FROM dim_product p
    CROSS JOIN dim_warehouse w
    CROSS JOIN (SELECT DISTINCT week_start FROM dim_date) d
),
weekly AS (
    SELECT f.product_key, f.warehouse_key, d.week_start, SUM(f.units) AS units
    FROM fact_demand f
    JOIN dim_date d USING (date_key)
    GROUP BY ALL
)
SELECT g.sku, g.warehouse_id, g.week_start,
       COALESCE(w.units, 0)::INTEGER AS units,
       (pr.sku IS NOT NULL)::INTEGER AS on_promotion
FROM grid g
LEFT JOIN weekly w USING (product_key, warehouse_key, week_start)
LEFT JOIN raw_promotions pr ON pr.sku = g.sku AND pr.week_start = g.week_start;
