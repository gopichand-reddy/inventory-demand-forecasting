-- Bring both order exports to one layout. Everything stays as text until it is checked.
CREATE TABLE stg_orders AS
WITH combined AS (
    SELECT
        'ERP' AS source_system,
        order_line_id,
        TRY_STRPTIME(order_date, '%Y-%m-%d')::DATE AS order_date,
        order_date AS raw_date,
        warehouse_id,
        sku,
        TRY_CAST(quantity AS INTEGER) AS quantity_reported,
        1 AS units_per_quantity
    FROM raw_erp_orders
    UNION ALL
    SELECT
        'Legacy',
        l.LineNo,
        TRY_STRPTIME(l.Dt, '%d/%m/%Y')::DATE,
        l.Dt,
        'W3',                                  -- the legacy system serves one warehouse
        UPPER(REPLACE(l.Item, ' ', '-')),
        TRY_CAST(l.Cases AS INTEGER),
        p.case_pack
    FROM raw_legacy_orders l
    LEFT JOIN raw_products p ON p.sku = UPPER(REPLACE(l.Item, ' ', '-'))
)
SELECT
    *,
    ROW_NUMBER() OVER (PARTITION BY source_system, order_line_id ORDER BY raw_date) AS copy_number
FROM combined;

-- Give every bad row one reason. Nothing is dropped silently.
CREATE TABLE checked_orders AS
SELECT
    s.*,
    CASE
        WHEN copy_number > 1 THEN 'duplicate line'
        WHEN order_date IS NULL THEN 'unreadable date'
        WHEN quantity_reported IS NULL THEN 'missing quantity'
        WHEN quantity_reported <= 0 THEN 'non-positive quantity'
        WHEN p.sku IS NULL THEN 'unknown product'
        WHEN w.warehouse_id IS NULL THEN 'unknown warehouse'
    END AS rejection_reason
FROM stg_orders s
LEFT JOIN raw_products p USING (sku)
LEFT JOIN raw_warehouses w USING (warehouse_id);

CREATE TABLE quarantine_orders AS
SELECT source_system, order_line_id, raw_date, warehouse_id, sku, quantity_reported, rejection_reason
FROM checked_orders
WHERE rejection_reason IS NOT NULL;
