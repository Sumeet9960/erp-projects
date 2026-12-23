"""Anomaly detection, demand forecasting with a backtest, and Pareto analysis.

  anomalies(df)  : robust z-score of daily sales against a 29-day rolling median (MAD based)
  forecast(df)   : linear-trend forecast of monthly sales, checked by a backtest against two simple baselines
  pareto(df)     : products ranked by sales with cumulative share (A = first 80%)
"""
import numpy as np
import pandas as pd


def _daily(df):
    d = df.assign(sales=df["delivered_qty"] * df["unit_price"])
    s = d.groupby("order_date")["sales"].sum()
    s.index = pd.to_datetime(s.index)
    return s.asfreq("D", fill_value=0.0)


def anomalies(df, window=29, threshold=4.0):
    """Flag days whose sales are far from the local normal. Uses median and MAD so the spikes
    themselves do not hide from the test. Returns (flagged_days_df, adjusted_daily_series)."""
    s = _daily(df)
    med = s.rolling(window, center=True, min_periods=10).median()
    mad = (s - med).abs().rolling(window, center=True, min_periods=10).median().replace(0, np.nan)
    z = 0.6745 * (s - med) / mad
    flag = z > threshold
    out = pd.DataFrame({"date": s.index[flag].strftime("%Y-%m-%d"), "sales": s[flag].round(0).values,
                        "expected": med[flag].round(0).values, "robust_z": z[flag].round(1).values})
    adjusted = s.copy(); adjusted[flag] = med[flag]            # replace spikes with the local median
    return out.reset_index(drop=True), adjusted


def forecast(df, horizon=3, holdout=3):
    """Linear-trend forecast on anomaly-adjusted monthly sales. The backtest trains on all but the last
    `holdout` months, predicts them, and reports MAPE next to two baselines, so you can see if the model adds value."""
    _, adj = anomalies(df)
    m = adj.resample("MS").sum()
    y = m.values; x = np.arange(len(y))

    def fit_predict(train_y, steps):
        b, a = np.polyfit(np.arange(len(train_y)), train_y, 1)
        return a + b * np.arange(len(train_y), len(train_y) + steps)

    mape = lambda actual, pred: float(np.mean(np.abs((actual - pred) / actual)) * 100)
    train, test = y[:-holdout], y[-holdout:]
    backtest = {"trend_model_mape": round(mape(test, fit_predict(train, holdout)), 1),
                "naive_last_month_mape": round(mape(test, np.repeat(train[-1], holdout)), 1),
                "moving_avg_3m_mape": round(mape(test, np.repeat(train[-3:].mean(), holdout)), 1)}
    future = fit_predict(y, horizon)
    months = [(m.index[-1] + pd.DateOffset(months=i + 1)).strftime("%Y-%m") for i in range(horizon)]
    return {"history": [(d.strftime("%Y-%m"), float(v)) for d, v in m.items()],
            "forecast": [(mo, float(v)) for mo, v in zip(months, future)], "backtest": backtest}


def pareto(df):
    d = df.assign(sales=df["delivered_qty"] * df["unit_price"])
    p = d.groupby("product")["sales"].sum().sort_values(ascending=False)
    cum = p.cumsum() / p.sum() * 100
    before = cum - p / p.sum() * 100
    return pd.DataFrame({"product": p.index, "sales": p.round(0).values, "cumulative_pct": cum.round(1).values,
                         "abc_class": np.where(before < 80, "A", np.where(before < 95, "B", "C"))})


if __name__ == "__main__":
    import os
    df = pd.read_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sales_clean.csv"))
    a, _ = anomalies(df); print("ANOMALY DAYS\n", a.to_string(index=False))
    f = forecast(df); print("\nBACKTEST (lower MAPE is better)\n", f["backtest"]); print("\nFORECAST\n", f["forecast"])
    print("\nPARETO\n", pareto(df).to_string(index=False))
