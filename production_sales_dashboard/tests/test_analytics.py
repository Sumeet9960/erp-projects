"""Run from the project folder:  python -m unittest discover -s tests -v"""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pandas as pd
import analytics, clean_and_load, generate_data


def make_clean():
    raw = pd.DataFrame(generate_data.build())
    raw = raw.replace("", pd.NA)
    for c in ["unit_price", "delivered_qty"]:
        raw[c] = pd.to_numeric(raw[c])
    return clean_and_load.clean_data(raw)


class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df, cls.rep = make_clean()

    def test_raw_has_5000_records(self):
        self.assertEqual(self.rep["raw_records"], 5000)

    def test_duplicates_removed(self):
        self.assertEqual(self.rep["duplicates_removed"], 120)
        self.assertEqual(self.df["order_id"].is_unique, True)

    def test_no_missing_values_after_cleaning(self):
        self.assertEqual(int(self.df[["order_date", "region", "unit_price", "delivered_qty"]].isna().sum().sum()), 0)

    def test_record_counts_add_up(self):
        r = self.rep
        self.assertEqual(r["raw_records"] - r["duplicates_removed"] - r["dropped_missing_date"], r["clean_records"])


class TestAnalytics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.df, _ = make_clean()

    def test_all_injected_anomaly_days_are_found(self):
        found, _ = analytics.anomalies(self.df)
        self.assertTrue(set(generate_data.ANOMALY_DATES) <= set(found["date"]))

    def test_no_false_alarms_on_normal_days(self):
        found, _ = analytics.anomalies(self.df)
        self.assertLessEqual(len(set(found["date"]) - set(generate_data.ANOMALY_DATES)), 1)

    def test_forecast_shape_and_backtest_present(self):
        f = analytics.forecast(self.df)
        self.assertEqual(len(f["forecast"]), 3)
        self.assertEqual(len(f["history"]), 12)
        self.assertEqual(set(f["backtest"]), {"trend_model_mape", "naive_last_month_mape", "moving_avg_3m_mape"})
        self.assertTrue(all(v > 0 for _, v in f["forecast"]))

    def test_pareto_cumulative_reaches_100(self):
        p = analytics.pareto(self.df)
        self.assertEqual(p["cumulative_pct"].iloc[-1], 100.0)
        self.assertEqual(p["abc_class"].iloc[0], "A")


if __name__ == "__main__":
    unittest.main()
