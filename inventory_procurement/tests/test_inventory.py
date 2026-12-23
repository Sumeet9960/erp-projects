"""Run from the project folder:  python -m unittest discover -s tests -v"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import inventory as inv


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        inv.DB = os.path.join(self.tmp.name, "t.db")
        self.con = inv.init_db()
        self.con.execute("INSERT INTO suppliers(name) VALUES ('Test Supplier')")
        self.con.execute("INSERT INTO items(item_code, name, unit, reorder_level, safety_stock, lot_size) VALUES ('X-1','Item X','nos',10,5,20)")
        self.con.execute("INSERT INTO stock(item_id) VALUES (1)")
        self.po = inv.create_po(self.con, 1, [("X-1", 100, 10.0, "2026-01-10")], "2026-01-01")

    def tearDown(self):
        self.con.close(); self.tmp.cleanup()

    def stock(self):
        r = self.con.execute("SELECT qty_on_hand, total_value FROM stock WHERE item_id = 1").fetchone()
        return r["qty_on_hand"], r["total_value"]


class TestMovements(Base):
    def test_goods_receipt_updates_stock_value_and_documents(self):
        inv.post_movement(self.con, "101", "X-1", 40, 1, "2026-01-08")
        self.assertEqual(self.stock(), (40, 400.0))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM material_documents").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT status FROM purchase_orders").fetchone()[0], "PARTIAL")
        self.assertTrue(inv.trial_balance_ok(self.con))

    def test_over_receipt_rejected_and_nothing_saved(self):
        with self.assertRaises(ValueError):
            inv.post_movement(self.con, "101", "X-1", 101, 1)
        self.assertEqual(self.stock(), (0, 0.0))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM material_documents").fetchone()[0], 0)

    def test_po_closes_when_fully_received(self):
        inv.post_movement(self.con, "101", "X-1", 100, 1)
        self.assertEqual(self.con.execute("SELECT status FROM purchase_orders").fetchone()[0], "CLOSED")

    def test_moving_average_price(self):
        po2 = inv.create_po(self.con, 1, [("X-1", 100, 20.0, "2026-01-20")], "2026-01-05")
        inv.post_movement(self.con, "101", "X-1", 100, 1)
        inv.post_movement(self.con, "101", "X-1", 100, 2)
        qty, value = self.stock()
        self.assertEqual((qty, value), (200, 3000.0))                     # MAP = 15
        inv.post_movement(self.con, "201", "X-1", 50)                      # issued at MAP 15
        self.assertEqual(self.stock(), (150, 2250.0))

    def test_issue_more_than_stock_blocked(self):
        inv.post_movement(self.con, "101", "X-1", 10, 1)
        with self.assertRaises(ValueError):
            inv.post_movement(self.con, "201", "X-1", 11)
        self.assertEqual(self.stock()[0], 10)

    def test_reversal_restores_stock_and_cannot_repeat(self):
        d = inv.post_movement(self.con, "101", "X-1", 30, 1)
        inv.reverse_document(self.con, d)
        self.assertEqual(self.stock(), (0, 0.0))
        self.assertIsNotNone(self.con.execute("SELECT reversed_by FROM material_documents WHERE doc_id = ?", (d,)).fetchone()[0])
        with self.assertRaises(ValueError):
            inv.reverse_document(self.con, d)
        self.assertTrue(inv.trial_balance_ok(self.con))

    def test_return_to_vendor_makes_quantity_pending_again(self):
        inv.post_movement(self.con, "101", "X-1", 100, 1)
        inv.post_movement(self.con, "122", "X-1", 10, 1)
        self.assertEqual(self.stock()[0], 90)
        pending = self.con.execute("SELECT qty_pending FROM v_pending_po_lines").fetchone()[0]
        self.assertEqual(pending, 10)

    def test_scrap_posts_to_scrap_account(self):
        inv.post_movement(self.con, "101", "X-1", 10, 1)
        inv.post_movement(self.con, "551", "X-1", 2)
        scrap = self.con.execute("SELECT debit FROM accounting_documents WHERE account = 'SCRAP'").fetchone()[0]
        self.assertEqual(scrap, 20.0)


class TestInvoices(Base):
    def test_invoice_within_tolerance_posts_with_price_difference(self):
        inv.post_movement(self.con, "101", "X-1", 100, 1)               # received value 1000
        _, status, var = inv.post_invoice(self.con, 1, 1015.0, "A1")    # +1.5%
        self.assertEqual((status, var), ("POSTED", 15.0))
        self.assertEqual(self.con.execute("SELECT debit FROM accounting_documents WHERE account = 'PRICE_DIFF'").fetchone()[0], 15.0)
        self.assertTrue(inv.trial_balance_ok(self.con))

    def test_invoice_outside_tolerance_is_blocked_then_released(self):
        inv.post_movement(self.con, "101", "X-1", 100, 1)
        inv_id, status, _ = inv.post_invoice(self.con, 1, 1100.0, "A2")  # +10%
        self.assertEqual(status, "BLOCKED")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM accounting_documents WHERE source = 'INV:1'").fetchone()[0], 0)
        inv.release_invoice(self.con, inv_id)
        self.assertEqual(self.con.execute("SELECT status FROM invoices").fetchone()[0], "POSTED")
        self.assertTrue(inv.trial_balance_ok(self.con))

    def test_cannot_invoice_goods_not_received(self):
        with self.assertRaises(ValueError):
            inv.post_invoice(self.con, 1, 500.0, "A3")

    def test_cannot_invoice_same_goods_twice(self):
        inv.post_movement(self.con, "101", "X-1", 100, 1)
        inv.post_invoice(self.con, 1, 1000.0, "A4")
        with self.assertRaises(ValueError):
            inv.post_invoice(self.con, 1, 1000.0, "A5")


class TestPlanning(Base):
    def test_mrp_creates_lot_rounded_requisition_once(self):
        created = inv.run_mrp(self.con, "2026-02-01")
        # available = 0 stock + 100 open PO = 100 > reorder 10, so nothing is needed yet
        self.assertEqual(created, [])
        inv.post_movement(self.con, "101", "X-1", 100, 1)
        inv.post_movement(self.con, "201", "X-1", 95)                    # stock 5 <= reorder 10
        created = inv.run_mrp(self.con, "2026-02-01")
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["qty"] % 20, 0)                      # whole lots of 20
        self.assertEqual(inv.run_mrp(self.con, "2026-02-01"), [])        # open requisition counted

    def test_convert_requisition_creates_po(self):
        inv.post_movement(self.con, "101", "X-1", 100, 1)
        inv.post_movement(self.con, "201", "X-1", 95)
        pr = inv.run_mrp(self.con)[0]["pr_id"]
        po_id = inv.convert_pr(self.con, pr, 1, 11.0, "2026-03-01")
        self.assertEqual(self.con.execute("SELECT status FROM purchase_requisitions").fetchone()[0], "CONVERTED")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM po_items WHERE po_id = ?", (po_id,)).fetchone()[0], 1)


class TestSeededSystem(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        inv.DB = os.path.join(self.tmp.name, "s.db")
        self.con = inv.init_db(); inv.seed(self.con)

    def tearDown(self):
        self.con.close(); self.tmp.cleanup()

    def test_books_balance(self):
        self.assertTrue(inv.trial_balance_ok(self.con))

    def test_stock_account_equals_stock_table_value(self):
        book = self.con.execute("SELECT balance FROM v_trial_balance WHERE account = 'STOCK'").fetchone()[0]
        table = self.con.execute("SELECT ROUND(SUM(total_value), 2) FROM stock").fetchone()[0]
        self.assertEqual(book, table)

    def test_abc_classes_present_and_cumulative_reaches_100(self):
        rows = self.con.execute("SELECT abc_class, cumulative_pct FROM v_abc_analysis").fetchall()
        self.assertEqual({r[0] for r in rows}, {"A", "B", "C"})
        self.assertEqual(rows[-1][1], 100.0)

    def test_vendor_on_time_between_0_and_100(self):
        for r in self.con.execute("SELECT on_time_pct FROM v_vendor_performance"):
            self.assertTrue(0 <= r[0] <= 100)


if __name__ == "__main__":
    unittest.main()
