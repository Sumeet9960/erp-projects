-- Mini SAP MM simulator: 10 tables + 9 views.
PRAGMA foreign_keys = ON;

CREATE TABLE suppliers (
    supplier_id INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    phone       TEXT,
    city        TEXT
);

CREATE TABLE items (                                   -- material master
    item_id               INTEGER PRIMARY KEY,
    item_code             TEXT NOT NULL UNIQUE,
    name                  TEXT NOT NULL,
    unit                  TEXT NOT NULL,
    reorder_level         INTEGER NOT NULL DEFAULT 10 CHECK (reorder_level >= 0),
    safety_stock          INTEGER NOT NULL DEFAULT 0  CHECK (safety_stock >= 0),
    lot_size              INTEGER NOT NULL DEFAULT 1  CHECK (lot_size > 0),
    preferred_supplier_id INTEGER REFERENCES suppliers(supplier_id)
);

CREATE TABLE stock (                                   -- quantity and value per material
    item_id     INTEGER PRIMARY KEY REFERENCES items(item_id),
    qty_on_hand INTEGER NOT NULL DEFAULT 0 CHECK (qty_on_hand >= 0),     -- blocks negative stock
    total_value REAL    NOT NULL DEFAULT 0 CHECK (total_value >= 0)      -- moving average price = value / qty
);

CREATE TABLE movement_types (                          -- table-driven goods movements
    mvt_code        TEXT PRIMARY KEY,
    description     TEXT NOT NULL,
    stock_sign      INTEGER NOT NULL CHECK (stock_sign IN (1, -1)),
    needs_po        INTEGER NOT NULL CHECK (needs_po IN (0, 1)),
    reversal_code   TEXT,
    counter_account TEXT NOT NULL
);
INSERT INTO movement_types VALUES
 ('101','Goods receipt for purchase order',  1, 1, '102', 'GRIR'),
 ('102','Reversal of goods receipt',        -1, 1, '101', 'GRIR'),
 ('122','Return delivery to vendor',        -1, 1, NULL,  'GRIR'),
 ('201','Goods issue to cost center',       -1, 0, '202', 'CONSUMPTION'),
 ('202','Reversal of issue to cost center',  1, 0, '201', 'CONSUMPTION'),
 ('261','Goods issue to order',             -1, 0, '262', 'WIP'),
 ('262','Reversal of issue to order',        1, 0, '261', 'WIP'),
 ('551','Scrapping',                        -1, 0, '552', 'SCRAP'),
 ('552','Reversal of scrapping',             1, 0, '551', 'SCRAP');

CREATE TABLE purchase_requisitions (
    pr_id        INTEGER PRIMARY KEY,
    item_id      INTEGER NOT NULL REFERENCES items(item_id),
    qty          INTEGER NOT NULL CHECK (qty > 0),
    status       TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','CONVERTED')),
    source       TEXT NOT NULL DEFAULT 'MANUAL',   -- MANUAL or MRP
    created_date TEXT NOT NULL,
    po_id        INTEGER REFERENCES purchase_orders(po_id)
);

CREATE TABLE purchase_orders (
    po_id       INTEGER PRIMARY KEY,
    supplier_id INTEGER NOT NULL REFERENCES suppliers(supplier_id),
    order_date  TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','PARTIAL','CLOSED'))
);

CREATE TABLE po_items (
    po_item_id    INTEGER PRIMARY KEY,
    po_id         INTEGER NOT NULL REFERENCES purchase_orders(po_id),
    item_id       INTEGER NOT NULL REFERENCES items(item_id),
    qty_ordered   INTEGER NOT NULL CHECK (qty_ordered > 0),
    unit_price    REAL    NOT NULL CHECK (unit_price >= 0),
    delivery_date TEXT    NOT NULL,
    UNIQUE (po_id, item_id)
);

CREATE TABLE material_documents (                      -- audit trail of every goods movement
    doc_id      INTEGER PRIMARY KEY,
    doc_date    TEXT NOT NULL,
    mvt_code    TEXT NOT NULL REFERENCES movement_types(mvt_code),
    item_id     INTEGER NOT NULL REFERENCES items(item_id),
    qty         INTEGER NOT NULL CHECK (qty > 0),
    po_item_id  INTEGER REFERENCES po_items(po_item_id),
    amount      REAL    NOT NULL,                      -- value posted
    reversal_of INTEGER REFERENCES material_documents(doc_id),
    reversed_by INTEGER REFERENCES material_documents(doc_id),
    note        TEXT
);

CREATE TABLE invoices (                                -- invoice verification with tolerance check
    inv_id          INTEGER PRIMARY KEY,
    po_id           INTEGER NOT NULL REFERENCES purchase_orders(po_id),
    supplier_ref    TEXT NOT NULL,
    inv_date        TEXT NOT NULL,
    amount          REAL NOT NULL CHECK (amount > 0),
    expected_amount REAL NOT NULL,                     -- value received and not yet invoiced
    status          TEXT NOT NULL CHECK (status IN ('POSTED','BLOCKED'))
);

CREATE TABLE accounting_documents (                    -- double-entry lines created automatically
    line_id  INTEGER PRIMARY KEY,
    doc_date TEXT NOT NULL,
    source   TEXT NOT NULL,                            -- MATDOC:12 or INV:3
    account  TEXT NOT NULL,
    debit    REAL NOT NULL DEFAULT 0,
    credit   REAL NOT NULL DEFAULT 0
);

-- Views ---------------------------------------------------------------
CREATE VIEW v_stock_valuation AS                       -- MMBE style stock overview
SELECT i.item_code, i.name, i.unit, s.qty_on_hand,
       ROUND(CASE WHEN s.qty_on_hand > 0 THEN s.total_value / s.qty_on_hand ELSE 0 END, 2) AS moving_avg_price,
       ROUND(s.total_value, 2) AS stock_value, i.reorder_level
FROM items i JOIN stock s ON s.item_id = i.item_id;

CREATE VIEW v_reorder_alerts AS
SELECT i.item_code, i.name, s.qty_on_hand, i.reorder_level,
       (i.reorder_level - s.qty_on_hand) AS shortfall
FROM items i JOIN stock s ON s.item_id = i.item_id
WHERE s.qty_on_hand <= i.reorder_level ORDER BY shortfall DESC;

CREATE VIEW v_pending_po_lines AS
SELECT po.po_id, pi.po_item_id, i.item_code, i.name, pi.qty_ordered,
       COALESCE(r.net_received, 0) AS qty_received,
       pi.qty_ordered - COALESCE(r.net_received, 0) AS qty_pending, pi.delivery_date
FROM po_items pi
JOIN purchase_orders po ON po.po_id = pi.po_id
JOIN items i ON i.item_id = pi.item_id
LEFT JOIN (SELECT po_item_id,
                  SUM(CASE WHEN mvt_code = '101' THEN qty ELSE -qty END) AS net_received
           FROM material_documents WHERE mvt_code IN ('101','102','122') GROUP BY po_item_id) r
       ON r.po_item_id = pi.po_item_id
WHERE pi.qty_ordered - COALESCE(r.net_received, 0) > 0;

CREATE VIEW v_po_value AS
SELECT po.po_id, su.name AS supplier, po.order_date, po.status,
       SUM(pi.qty_ordered * pi.unit_price) AS po_value
FROM purchase_orders po
JOIN suppliers su ON su.supplier_id = po.supplier_id
JOIN po_items pi ON pi.po_id = po.po_id GROUP BY po.po_id;

CREATE VIEW v_supplier_purchases AS
SELECT su.name AS supplier, COUNT(DISTINCT po.po_id) AS orders,
       SUM(pi.qty_ordered * pi.unit_price) AS total_purchase_value
FROM suppliers su
JOIN purchase_orders po ON po.supplier_id = su.supplier_id
JOIN po_items pi ON pi.po_id = po.po_id
GROUP BY su.supplier_id ORDER BY total_purchase_value DESC;

CREATE VIEW v_material_docs AS                         -- MB51 style movement list
SELECT m.doc_id, m.doc_date, m.mvt_code, t.description, i.item_code, m.qty,
       m.amount, m.po_item_id, m.reversal_of, m.reversed_by
FROM material_documents m
JOIN movement_types t ON t.mvt_code = m.mvt_code
JOIN items i ON i.item_id = m.item_id
ORDER BY m.doc_id;

CREATE VIEW v_abc_analysis AS                          -- ABC classification by consumption value
WITH c AS (
  SELECT i.item_code, i.name, COALESCE(SUM(m.amount), 0) AS consumption_value
  FROM items i LEFT JOIN material_documents m
       ON m.item_id = i.item_id AND m.mvt_code IN ('201','261') AND m.reversed_by IS NULL
  GROUP BY i.item_id),
r AS (
  SELECT *, SUM(consumption_value) OVER (ORDER BY consumption_value DESC, item_code) AS cum,
         SUM(consumption_value) OVER () AS total FROM c)
SELECT item_code, name, ROUND(consumption_value, 2) AS consumption_value,
       ROUND(100.0 * cum / total, 1) AS cumulative_pct,
       CASE WHEN 100.0 * (cum - consumption_value) / total < 80 THEN 'A'
            WHEN 100.0 * (cum - consumption_value) / total < 95 THEN 'B' ELSE 'C' END AS abc_class
FROM r ORDER BY consumption_value DESC;

CREATE VIEW v_vendor_performance AS                    -- on-time delivery and delay per supplier
SELECT su.name AS supplier, COUNT(*) AS receipts,
       ROUND(100.0 * SUM(CASE WHEN m.doc_date <= pi.delivery_date THEN 1 ELSE 0 END) / COUNT(*), 1) AS on_time_pct,
       ROUND(AVG(MAX(julianday(m.doc_date) - julianday(pi.delivery_date), 0)), 1) AS avg_delay_days
FROM material_documents m
JOIN po_items pi ON pi.po_item_id = m.po_item_id
JOIN purchase_orders po ON po.po_id = pi.po_id
JOIN suppliers su ON su.supplier_id = po.supplier_id
WHERE m.mvt_code = '101' AND m.reversed_by IS NULL AND m.reversal_of IS NULL
GROUP BY su.supplier_id ORDER BY on_time_pct DESC;

CREATE VIEW v_trial_balance AS
SELECT account, ROUND(SUM(debit), 2) AS debit, ROUND(SUM(credit), 2) AS credit,
       ROUND(SUM(debit) - SUM(credit), 2) AS balance
FROM accounting_documents GROUP BY account ORDER BY account;
