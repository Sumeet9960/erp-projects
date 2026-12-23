-- Five KPIs. Three optional filters: :month ('YYYY-MM'), :category, :region (pass NULL for all).
-- Used by clean_and_load.py. The same logic is what you rebuild as Tableau calculated fields.

-- KPI 1: Monthly sales (revenue)
SELECT strftime('%Y-%m', order_date) AS month, ROUND(SUM(delivered_qty * unit_price), 2) AS sales
FROM sales_clean
WHERE (:month IS NULL OR strftime('%Y-%m', order_date) = :month)
  AND (:category IS NULL OR product_category = :category)
  AND (:region IS NULL OR region = :region)
GROUP BY month ORDER BY month;

-- KPI 2: Production output (units)
SELECT strftime('%Y-%m', order_date) AS month, SUM(units_produced) AS production_output
FROM sales_clean
WHERE (:month IS NULL OR strftime('%Y-%m', order_date) = :month)
  AND (:category IS NULL OR product_category = :category)
  AND (:region IS NULL OR region = :region)
GROUP BY month ORDER BY month;

-- KPI 3: Stock level (produced minus delivered, units)
SELECT product_category, SUM(units_produced) - SUM(delivered_qty) AS stock_level
FROM sales_clean
WHERE (:month IS NULL OR strftime('%Y-%m', order_date) = :month)
  AND (:category IS NULL OR product_category = :category)
  AND (:region IS NULL OR region = :region)
GROUP BY product_category ORDER BY stock_level DESC;

-- KPI 4: Order fulfilment rate (delivered / ordered, %)
SELECT region, ROUND(100.0 * SUM(delivered_qty) / SUM(order_qty), 1) AS fulfilment_rate_pct
FROM sales_clean
WHERE (:month IS NULL OR strftime('%Y-%m', order_date) = :month)
  AND (:category IS NULL OR product_category = :category)
  AND (:region IS NULL OR region = :region)
GROUP BY region ORDER BY fulfilment_rate_pct DESC;

-- KPI 5: Top products by sales
SELECT product, ROUND(SUM(delivered_qty * unit_price), 2) AS sales
FROM sales_clean
WHERE (:month IS NULL OR strftime('%Y-%m', order_date) = :month)
  AND (:category IS NULL OR product_category = :category)
  AND (:region IS NULL OR region = :region)
GROUP BY product ORDER BY sales DESC LIMIT 5;
