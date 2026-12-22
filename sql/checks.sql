-- Seven data quality checks in SQL, on the same messy example.
-- Runs in DuckDB, from the main folder of this project. Everything is read as text, so nothing is fixed on the way in.
CREATE OR REPLACE VIEW raw AS
SELECT * FROM read_csv('examples/shop_sales_messy.csv', all_varchar = true, null_padding = true);

-- Blanks and stand-ins like "n/a" both mean missing. Completely empty rows are left out here.
CREATE OR REPLACE VIEW tidy AS
SELECT trim("Order ID") AS order_id, trim("Date") AS order_date, trim("Product") AS product, trim("Store") AS store,
       trim("Quantity") AS quantity, trim("Unit Price") AS unit_price, trim("Total") AS total,
       CASE WHEN lower(trim("Payment")) IN ('', 'n/a', 'na', 'null', 'nan', '-', '--', '?') THEN NULL ELSE trim("Payment") END AS payment
FROM raw
WHERE coalesce(trim("Order ID"), '') <> '';

-- 1. How many rows are there, and how many are empty?
SELECT count(*) AS all_rows, count(*) FILTER (coalesce(trim("Order ID"), '') = '') AS empty_rows
FROM raw;

-- 2. Which orders are in the file more than once?
SELECT order_id, count(*) AS times
FROM tidy
GROUP BY order_id
HAVING count(*) > 1
ORDER BY order_id;

-- 3. How many orders have no payment type? Each order is counted once.
SELECT count(DISTINCT order_id) AS orders_with_no_payment
FROM tidy
WHERE payment IS NULL;

-- 4. How many different ways is each store spelt?
SELECT lower(store) AS store, count(DISTINCT store) AS spellings, string_agg(DISTINCT store, ', ' ORDER BY store) AS written_as
FROM tidy
GROUP BY lower(store)
ORDER BY store;

-- 5. How many dates are not written as YYYY-MM-DD?
SELECT count(*) AS dates_to_fix
FROM tidy
WHERE NOT regexp_full_match(order_date, '\d{4}-\d{2}-\d{2}');

-- 6. How many prices have a pound sign, so a spreadsheet can't add them up?
SELECT count(*) FILTER (unit_price LIKE '%£%') AS unit_prices, count(*) FILTER (total LIKE '%£%') AS totals
FROM tidy;

-- 7. Does quantity x price equal the total on every order? No rows means yes.
WITH numbers AS (
    SELECT DISTINCT order_id, CAST(quantity AS DECIMAL(10, 2)) AS quantity,
           CAST(regexp_replace(unit_price, '[^0-9.]', '', 'g') AS DECIMAL(10, 2)) AS unit_price,
           CAST(regexp_replace(total, '[^0-9.]', '', 'g') AS DECIMAL(10, 2)) AS total
    FROM tidy
)
SELECT * FROM numbers WHERE quantity * unit_price <> total;
