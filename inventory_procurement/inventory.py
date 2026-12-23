"""Inventory and Procurement system: a mini SAP MM simulator (Python + SQLite).

What it models
  * Movement types 101, 102, 122, 201, 202, 261, 262, 551, 552 (table-driven, reversal = original + 1)
  * Material documents for every goods movement and automatic double-entry accounting documents
  * Moving average price (MAP) valuation
  * Invoice verification (MIRO) with a 3-way match and a price tolerance
  * MRP run: creates purchase requisitions from reorder point, safety stock and lot size
  * ABC analysis, vendor on-time performance, trial balance

Usage
    python inventory.py demo
    python inventory.py init | seed
    python inventory.py report stock|alerts|pending|suppliers|docs|abc|vendors|trial|po_value
    python inventory.py mrp
"""
import sqlite3, sys, os, math
from contextlib import contextmanager
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "inventory.db")
SCHEMA = os.path.join(HERE, "schema.sql")
TOLERANCE = 0.02            # invoice may differ from received value by 2% and still post

REPORTS = {"stock": "v_stock_valuation", "alerts": "v_reorder_alerts", "pending": "v_pending_po_lines",
           "suppliers": "v_supplier_purchases", "docs": "v_material_docs", "abc": "v_abc_analysis",
           "vendors": "v_vendor_performance", "trial": "v_trial_balance", "po_value": "v_po_value"}


def connect():
    con = sqlite3.connect(DB)
    con.isolation_level = None                      # we control transactions explicitly
    con.execute("PRAGMA foreign_keys = ON")
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def tx(con):
    """One all-or-nothing unit of work."""
    con.execute("BEGIN")
    try:
        yield
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise


def init_db():
    if os.path.exists(DB):
        os.remove(DB)
    con = connect()
    con.executescript(open(SCHEMA).read())
    return con


def _item(con, code):
    row = con.execute("SELECT * FROM items WHERE item_code = ?", (code,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown item {code}")
    return row


def _net_received(con, po_item_id):
    return con.execute(
        """SELECT COALESCE(SUM(CASE WHEN mvt_code = '101' THEN qty ELSE -qty END), 0)
           FROM material_documents WHERE po_item_id = ? AND mvt_code IN ('101','102','122')""",
        (po_item_id,)).fetchone()[0]


def _refresh_po_status(con, po_id):
    lines = con.execute("SELECT po_item_id, qty_ordered FROM po_items WHERE po_id = ?", (po_id,)).fetchall()
    got = [(_net_received(con, l["po_item_id"]), l["qty_ordered"]) for l in lines]
    if all(r >= q for r, q in got):
        status = "CLOSED"
    elif any(r > 0 for r, q in got):
        status = "PARTIAL"
    else:
        status = "OPEN"
    con.execute("UPDATE purchase_orders SET status = ? WHERE po_id = ?", (status, po_id))
    return status


def _book(con, source, doc_date, debit_acc, credit_acc, value):
    if value:
        con.execute("INSERT INTO accounting_documents(doc_date, source, account, debit) VALUES (?,?,?,?)",
                    (doc_date, source, debit_acc, value))
        con.execute("INSERT INTO accounting_documents(doc_date, source, account, credit) VALUES (?,?,?,?)",
                    (doc_date, source, credit_acc, value))


def _post(con, mvt, item_code, qty, po_item_id, doc_date, note, reversal_of=None, forced_value=None):
    """Core goods-movement engine. Runs inside the caller's transaction."""
    mt = con.execute("SELECT * FROM movement_types WHERE mvt_code = ?", (mvt,)).fetchone()
    if mt is None:
        raise ValueError(f"Unknown movement type {mvt}")
    if qty <= 0:
        raise ValueError("Quantity must be positive")
    item = _item(con, item_code)
    price = None
    if mt["needs_po"]:
        if po_item_id is None:
            raise ValueError(f"Movement type {mvt} needs a PO line")
        line = con.execute("SELECT * FROM po_items WHERE po_item_id = ?", (po_item_id,)).fetchone()
        if line is None or line["item_id"] != item["item_id"]:
            raise ValueError("PO line does not exist or does not match the item")
        received = _net_received(con, po_item_id)
        if mvt == "101" and qty > line["qty_ordered"] - received:
            raise ValueError(f"Receipt of {qty} rejected: only {line['qty_ordered'] - received} pending on this PO line")
        if mvt in ("102", "122") and qty > received:
            raise ValueError(f"Cannot return {qty}: only {received} received on this PO line")
        price = line["unit_price"]

    st = con.execute("SELECT qty_on_hand, total_value FROM stock WHERE item_id = ?", (item["item_id"],)).fetchone()
    sign = mt["stock_sign"]
    if forced_value is not None:
        value = forced_value
    elif mt["needs_po"]:
        value = qty * price                                   # receipts and returns use the PO price
    else:
        value = qty * (st["total_value"] / st["qty_on_hand"] if st["qty_on_hand"] else 0)   # issues use MAP
    value = round(value, 2)
    new_qty = st["qty_on_hand"] + sign * qty
    if new_qty < 0:
        raise ValueError(f"Cannot post {mvt}: not enough stock of {item_code} (on hand {st['qty_on_hand']})")
    if sign < 0:
        value = min(value, round(st["total_value"], 2))
    new_value = 0.0 if new_qty == 0 else round(st["total_value"] + sign * value, 2)

    doc_date = doc_date or date.today().isoformat()
    con.execute("UPDATE stock SET qty_on_hand = ?, total_value = ? WHERE item_id = ?",
                (new_qty, new_value, item["item_id"]))
    doc_id = con.execute(
        """INSERT INTO material_documents(doc_date, mvt_code, item_id, qty, po_item_id, amount, reversal_of, note)
           VALUES (?,?,?,?,?,?,?,?)""",
        (doc_date, mvt, item["item_id"], qty, po_item_id, value, reversal_of, note)).lastrowid
    if sign > 0:
        _book(con, f"MATDOC:{doc_id}", doc_date, "STOCK", mt["counter_account"], value)
    else:
        _book(con, f"MATDOC:{doc_id}", doc_date, mt["counter_account"], "STOCK", value)
    if po_item_id is not None:
        _refresh_po_status(con, line["po_id"])
    return doc_id


def post_movement(con, mvt, item_code, qty, po_item_id=None, doc_date=None, note=None):
    """Post a goods movement (MIGO). Returns the material document number."""
    with tx(con):
        return _post(con, mvt, item_code, qty, po_item_id, doc_date, note)


def reverse_document(con, doc_id, doc_date=None):
    """Cancel a material document. The reversal movement type is the original + 1 (101 -> 102)."""
    with tx(con):
        d = con.execute(
            """SELECT m.*, t.reversal_code, i.item_code FROM material_documents m
               JOIN movement_types t ON t.mvt_code = m.mvt_code JOIN items i ON i.item_id = m.item_id
               WHERE m.doc_id = ?""", (doc_id,)).fetchone()
        if d is None:
            raise ValueError(f"Material document {doc_id} not found")
        if d["reversed_by"]:
            raise ValueError(f"Document {doc_id} is already reversed")
        if d["reversal_of"]:
            raise ValueError("A reversal document cannot be reversed")
        if not d["reversal_code"]:
            raise ValueError(f"Movement type {d['mvt_code']} cannot be reversed")
        new = _post(con, d["reversal_code"], d["item_code"], d["qty"], d["po_item_id"], doc_date,
                    f"Reversal of {doc_id}", reversal_of=doc_id, forced_value=d["amount"])
        con.execute("UPDATE material_documents SET reversed_by = ? WHERE doc_id = ?", (new, doc_id))
        return new


def create_po(con, supplier_id, lines, order_date=None):
    """lines = [(item_code, qty, unit_price, delivery_date)]"""
    with tx(con):
        po_id = con.execute("INSERT INTO purchase_orders(supplier_id, order_date) VALUES (?,?)",
                            (supplier_id, order_date or date.today().isoformat())).lastrowid
        for code, qty, price, delivery in lines:
            con.execute("""INSERT INTO po_items(po_id, item_id, qty_ordered, unit_price, delivery_date)
                           VALUES (?,?,?,?,?)""", (po_id, _item(con, code)["item_id"], qty, price, delivery))
        return po_id


def post_invoice(con, po_id, amount, supplier_ref, inv_date=None):
    """MIRO with 3-way match: PO price x goods received must agree with the invoice within the tolerance.
    Returns (inv_id, status, variance)."""
    inv_date = inv_date or date.today().isoformat()
    with tx(con):
        if con.execute("SELECT 1 FROM purchase_orders WHERE po_id = ?", (po_id,)).fetchone() is None:
            raise ValueError(f"PO {po_id} does not exist")
        received_value = con.execute(
            """SELECT COALESCE(SUM(CASE WHEN m.mvt_code = '101' THEN m.amount ELSE -m.amount END), 0)
               FROM material_documents m JOIN po_items pi ON pi.po_item_id = m.po_item_id
               WHERE pi.po_id = ? AND m.mvt_code IN ('101','102','122')""", (po_id,)).fetchone()[0]
        invoiced = con.execute("SELECT COALESCE(SUM(expected_amount), 0) FROM invoices WHERE po_id = ?",
                               (po_id,)).fetchone()[0]
        expected = round(received_value - invoiced, 2)
        if expected <= 0:
            raise ValueError("Nothing left to invoice: no goods received, or everything is already invoiced")
        variance = round(amount - expected, 2)
        status = "POSTED" if abs(variance) / expected <= TOLERANCE else "BLOCKED"
        inv_id = con.execute(
            """INSERT INTO invoices(po_id, supplier_ref, inv_date, amount, expected_amount, status)
               VALUES (?,?,?,?,?,?)""", (po_id, supplier_ref, inv_date, amount, expected, status)).lastrowid
        if status == "POSTED":
            _book_invoice(con, inv_id, inv_date, expected, amount)
        return inv_id, status, variance


def _book_invoice(con, inv_id, d, expected, amount):
    src = f"INV:{inv_id}"
    con.execute("INSERT INTO accounting_documents(doc_date, source, account, debit) VALUES (?,?,?,?)", (d, src, "GRIR", expected))
    variance = round(amount - expected, 2)
    if variance > 0:
        con.execute("INSERT INTO accounting_documents(doc_date, source, account, debit) VALUES (?,?,?,?)", (d, src, "PRICE_DIFF", variance))
    elif variance < 0:
        con.execute("INSERT INTO accounting_documents(doc_date, source, account, credit) VALUES (?,?,?,?)", (d, src, "PRICE_DIFF", -variance))
    con.execute("INSERT INTO accounting_documents(doc_date, source, account, credit) VALUES (?,?,?,?)", (d, src, "VENDOR", amount))


def release_invoice(con, inv_id):
    """Manually release an invoice blocked for payment, then book it."""
    with tx(con):
        inv = con.execute("SELECT * FROM invoices WHERE inv_id = ?", (inv_id,)).fetchone()
        if inv is None or inv["status"] != "BLOCKED":
            raise ValueError("Only a blocked invoice can be released")
        con.execute("UPDATE invoices SET status = 'POSTED' WHERE inv_id = ?", (inv_id,))
        _book_invoice(con, inv_id, date.today().isoformat(), inv["expected_amount"], inv["amount"])


def run_mrp(con, today=None):
    """Material requirements planning on reorder point. For every item:
    available = stock + open PO quantity + open requisitions. If available <= reorder level,
    create a requisition rounded up to whole lots. Running it twice creates nothing new."""
    today = today or date.today().isoformat()
    created = []
    with tx(con):
        for it in con.execute("SELECT * FROM items ORDER BY item_code").fetchall():
            stock = con.execute("SELECT qty_on_hand FROM stock WHERE item_id = ?", (it["item_id"],)).fetchone()[0]
            open_po = con.execute(
                """SELECT COALESCE(SUM(MAX(pi.qty_ordered - COALESCE(
                          (SELECT SUM(CASE WHEN m.mvt_code = '101' THEN m.qty ELSE -m.qty END)
                           FROM material_documents m WHERE m.po_item_id = pi.po_item_id
                             AND m.mvt_code IN ('101','102','122')), 0), 0)), 0)
                   FROM po_items pi WHERE pi.item_id = ?""", (it["item_id"],)).fetchone()[0]
            open_pr = con.execute("SELECT COALESCE(SUM(qty), 0) FROM purchase_requisitions WHERE item_id = ? AND status = 'OPEN'",
                                  (it["item_id"],)).fetchone()[0]
            available = stock + open_po + open_pr
            if available <= it["reorder_level"]:
                shortage = it["reorder_level"] + it["safety_stock"] - available + 1
                qty = math.ceil(shortage / it["lot_size"]) * it["lot_size"]
                pr = con.execute("""INSERT INTO purchase_requisitions(item_id, qty, source, created_date)
                                    VALUES (?,?, 'MRP', ?)""", (it["item_id"], qty, today)).lastrowid
                created.append({"pr_id": pr, "item_code": it["item_code"], "qty": qty, "available": available})
    return created


def convert_pr(con, pr_id, supplier_id, unit_price, delivery_date, order_date=None):
    """Turn an open requisition into a purchase order."""
    with tx(con):
        pr = con.execute("SELECT * FROM purchase_requisitions WHERE pr_id = ?", (pr_id,)).fetchone()
        if pr is None or pr["status"] != "OPEN":
            raise ValueError("Requisition not found or already converted")
        po_id = con.execute("INSERT INTO purchase_orders(supplier_id, order_date) VALUES (?,?)",
                            (supplier_id, order_date or date.today().isoformat())).lastrowid
        con.execute("""INSERT INTO po_items(po_id, item_id, qty_ordered, unit_price, delivery_date)
                       VALUES (?,?,?,?,?)""", (po_id, pr["item_id"], pr["qty"], unit_price, delivery_date))
        con.execute("UPDATE purchase_requisitions SET status = 'CONVERTED', po_id = ? WHERE pr_id = ?", (po_id, pr_id))
        return po_id


def trial_balance_ok(con):
    d, c = con.execute("SELECT COALESCE(SUM(debit),0), COALESCE(SUM(credit),0) FROM accounting_documents").fetchone()
    return round(d, 2) == round(c, 2)


def seed(con):
    con.executemany("INSERT INTO suppliers(name, phone, city) VALUES (?,?,?)", [
        ("Vidarbha Steel Traders", "0712-2000001", "Nagpur"),
        ("Chandrapur Industrial Supplies", "07172-300002", "Chandrapur"),
        ("Central Lubricants Pvt Ltd", "0712-2000003", "Nagpur"),
        ("Hind Electricals", "07172-300004", "Chandrapur")])
    con.executemany("""INSERT INTO items(item_code, name, unit, reorder_level, safety_stock, lot_size, preferred_supplier_id)
                       VALUES (?,?,?,?,?,?,?)""", [
        ("RM-001", "Mild steel plate 10mm", "kg", 500, 100, 1000, 1),
        ("RM-002", "Steel rod 12mm", "kg", 400, 100, 1000, 1),
        ("CN-101", "Conveyor belt 800mm", "metre", 20, 5, 20, 2),
        ("LB-201", "Gear oil 90", "litre", 50, 10, 100, 3),
        ("EL-301", "Motor starter 15kW", "nos", 5, 2, 5, 4),
        ("SP-401", "Bearing 6310", "nos", 30, 10, 50, 2),
        ("SP-402", "V-belt B-76", "nos", 25, 5, 50, 2),
        ("SF-501", "Safety helmet", "nos", 40, 10, 50, 2)])
    for i in range(1, 9):
        con.execute("INSERT INTO stock(item_id) VALUES (?)", (i,))
    po = {}
    for key, sup, d, lines in [
        ("po1", 1, "2026-07-05", [("RM-001", 2000, 62.0, "2026-07-20"), ("RM-002", 1500, 58.5, "2026-07-20")]),
        ("po2", 2, "2026-07-12", [("CN-101", 60, 1450.0, "2026-07-25"), ("SP-401", 120, 380.0, "2026-07-25"), ("SP-402", 90, 145.0, "2026-07-28")]),
        ("po3", 3, "2026-08-02", [("LB-201", 200, 210.0, "2026-08-10")]),
        ("po4", 4, "2026-08-10", [("EL-301", 12, 9800.0, "2026-08-20")]),
        ("po5", 2, "2026-09-01", [("SF-501", 150, 120.0, "2026-09-08"), ("SP-401", 60, 395.0, "2026-09-10")]),
        ("po6", 1, "2026-09-15", [("RM-001", 1000, 64.0, "2026-09-25")])]:
        po[key] = create_po(con, sup, lines, d)
    # (po_item_id, qty, receipt date): some on time, some late, some partial
    for pi, qty, d in [(1, 2000, "2026-07-20"), (2, 1500, "2026-07-22"), (3, 60, "2026-07-25"), (4, 120, "2026-07-25"),
                       (5, 50, "2026-07-30"), (6, 200, "2026-08-10"), (7, 12, "2026-08-24"), (8, 150, "2026-09-08"),
                       (9, 30, "2026-09-12"), (10, 600, "2026-09-30")]:
        code = con.execute("SELECT i.item_code FROM po_items p JOIN items i ON i.item_id = p.item_id WHERE p.po_item_id = ?", (pi,)).fetchone()[0]
        post_movement(con, "101", code, qty, pi, d, "Goods receipt")
    for mvt, code, qty, d in [("261", "RM-001", 2300, "2026-10-02"), ("261", "RM-002", 1250, "2026-10-03"),
                              ("261", "CN-101", 20, "2026-10-05"), ("201", "SP-401", 130, "2026-10-06"),
                              ("201", "LB-201", 160, "2026-10-07"), ("201", "SF-501", 120, "2026-10-08"),
                              ("201", "SP-402", 30, "2026-10-09"), ("201", "EL-301", 2, "2026-10-10")]:
        post_movement(con, mvt, code, qty, None, d, "Issue")
    post_movement(con, "122", "SP-401", 5, 4, "2026-10-12", "Defective bearings returned")
    post_movement(con, "551", "SF-501", 3, None, "2026-10-14", "Damaged helmets scrapped")
    wrong = post_movement(con, "101", "SP-402", 10, 5, "2026-10-15", "Entered by mistake")
    reverse_document(con, wrong, "2026-10-15")
    post_invoice(con, po["po1"], 211750.00, "VST/2026/114", "2026-07-28")     # exact match
    post_invoice(con, po["po3"], 42420.00, "CLP/0831", "2026-08-15")          # +1.0%, inside tolerance
    post_invoice(con, po["po4"], 126000.00, "HE/778", "2026-08-30")           # +7.1%, blocked for payment


def show(con, view):
    rows = con.execute(f"SELECT * FROM {view}").fetchall()
    if not rows:
        print("(no rows)"); return
    cols = rows[0].keys()
    fmt = lambda v: "-" if v is None else (f"{v:,.2f}" if isinstance(v, float) else str(v))
    w = [max(len(c), *(len(fmt(r[c])) for r in rows)) for c in cols]
    print("  ".join(c.ljust(x) for c, x in zip(cols, w)))
    print("  ".join("-" * x for x in w))
    for r in rows:
        print("  ".join(fmt(r[c]).ljust(x) for c, x in zip(cols, w)))


def demo():
    con = init_db(); seed(con)
    for title, view in [("STOCK VALUATION (moving average price)", "v_stock_valuation"),
                        ("REORDER ALERTS", "v_reorder_alerts"), ("PENDING PO LINES", "v_pending_po_lines"),
                        ("ABC ANALYSIS", "v_abc_analysis"), ("VENDOR PERFORMANCE", "v_vendor_performance"),
                        ("TRIAL BALANCE", "v_trial_balance")]:
        print(f"\n=== {title} ==="); show(con, view)
    print("\nTrial balance balanced:", trial_balance_ok(con))
    print("\n=== INVOICES ===")
    for r in con.execute("SELECT inv_id, po_id, supplier_ref, amount, expected_amount, status FROM invoices"):
        print(dict(r))
    print("\n=== MRP RUN ===")
    for c in run_mrp(con, "2026-10-30"):
        print(c)
    print("Second MRP run creates:", len(run_mrp(con, "2026-10-30")), "new requisitions")
    print("\n=== PROTECTION TESTS ===")
    for label, fn in [("Over-receipt on PO line 1", lambda: post_movement(con, "101", "RM-001", 5, 1)),
                      ("Issue more than stock", lambda: post_movement(con, "201", "EL-301", 999)),
                      ("Reverse a reversal document", lambda: reverse_document(con, con.execute(
                          "SELECT doc_id FROM material_documents WHERE reversal_of IS NOT NULL").fetchone()[0]))]:
        try:
            fn(); print(label, "-> allowed (unexpected)")
        except ValueError as e:
            print(label, "-> blocked:", e)


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] == "demo":
        demo()
    elif a[0] == "init":
        init_db(); print("Database created.")
    elif a[0] == "seed":
        c = init_db(); seed(c); print("Sample data loaded.")
    elif a[0] == "report" and len(a) == 2 and a[1] in REPORTS:
        show(connect(), REPORTS[a[1]])
    elif a[0] == "mrp":
        print(run_mrp(connect()))
    else:
        print(__doc__)
