"""Run from the project folder:  python -m unittest discover -s tests -v"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import maintenance as mt


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        mt.DB = os.path.join(self.tmp.name, "t.db")
        self.con = mt.init_db(); mt.seed(self.con)

    def tearDown(self):
        self.con.close(); self.tmp.cleanup()


class TestPreventive(Base):
    def test_overdue_sorted_by_criticality_then_days(self):
        o = mt.overdue(self.con, "2026-10-30")
        crit = [x["criticality"] for x in o]
        self.assertEqual(crit, sorted(crit))
        self.assertEqual(o[0]["tag"], "CR-201")

    def test_complete_task_rolls_due_date_and_creates_work_order(self):
        nxt = mt.complete_task(self.con, 5, "2026-10-30", 2.0, [("MEGGER", 1, 500.0)])
        self.assertEqual(nxt, "2027-01-28")                                # 90 days later
        self.assertFalse(any(x["schedule_id"] == 5 for x in mt.overdue(self.con, "2026-10-30")))
        cost = self.con.execute("SELECT parts_cost, labour_cost FROM v_work_order_cost ORDER BY wo_id DESC LIMIT 1").fetchone()
        self.assertEqual((cost["parts_cost"], cost["labour_cost"]), (500.0, 700.0))

    def test_unknown_schedule_rejected(self):
        with self.assertRaises(ValueError):
            mt.complete_task(self.con, 999)


class TestBreakdowns(Base):
    def test_cannot_open_second_breakdown_on_machine_already_down(self):
        with self.assertRaises(ValueError):
            mt.log_breakdown(self.con, "CP-501", "2026-10-26 08:00", "Another fault")

    def test_resolve_before_report_time_rejected_and_nothing_saved(self):
        wo_before = self.con.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]
        with self.assertRaises(ValueError):
            mt.resolve_breakdown(self.con, 7, "2026-10-01 09:00")
        self.assertIsNone(self.con.execute("SELECT resolved_at FROM breakdown_logs WHERE breakdown_id = 7").fetchone()[0])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0], wo_before)

    def test_resolve_creates_work_order_with_parts_cost(self):
        mt.resolve_breakdown(self.con, 7, "2026-10-27 09:00", 3.0, [("VALVE", 1, 3000.0)])
        row = self.con.execute("SELECT total_cost FROM v_work_order_cost WHERE wo_type = 'BREAKDOWN' ORDER BY wo_id DESC LIMIT 1").fetchone()
        self.assertEqual(row[0], 3000.0 + 3.0 * 350)
        with self.assertRaises(ValueError):
            mt.resolve_breakdown(self.con, 7, "2026-10-28 09:00")             # already resolved


class TestReliability(Base):
    def test_mttr_matches_hand_calculation(self):
        r = {x["tag"]: x for x in mt.reliability(self.con, "2026-10-30")}
        self.assertEqual(r["CV-101"]["mttr_hours"], 3.5)                       # (4.5 + 2.5) / 2
        self.assertEqual(r["FN-401"]["mttr_hours"], 11.0)                      # (10 + 12) / 2

    def test_availability_between_0_and_100_and_none_without_data(self):
        for x in mt.reliability(self.con, "2026-10-30"):
            if x["availability_pct"] is not None:
                self.assertTrue(0 < x["availability_pct"] <= 100)
        self.assertIsNone({x["tag"]: x for x in mt.reliability(self.con, "2026-10-30")}["OH-601"]["mtbf_hours"])


class TestRisk(Base):
    def test_ranking_puts_critical_unreliable_machine_first_and_explains_why(self):
        r = mt.risk_ranking(self.con, "2026-10-30")
        self.assertEqual(r[0]["tag"], "CV-101")
        self.assertIn("overdue", r[0]["why"])
        self.assertEqual(r[-1]["tag"], "OH-601")
        self.assertEqual(r[-1]["why"], "no issues")

    def test_open_breakdown_is_flagged(self):
        why = {x["tag"]: x["why"] for x in mt.risk_ranking(self.con, "2026-10-30")}
        self.assertIn("currently down", why["CP-501"])


class TestCost(Base):
    def test_equipment_cost_equals_sum_of_work_orders(self):
        total_view = self.con.execute("SELECT ROUND(SUM(total_cost), 2) FROM v_equipment_cost").fetchone()[0]
        total_wo = self.con.execute("SELECT ROUND(SUM(total_cost), 2) FROM v_work_order_cost").fetchone()[0]
        self.assertEqual(total_view, total_wo)


if __name__ == "__main__":
    unittest.main()
