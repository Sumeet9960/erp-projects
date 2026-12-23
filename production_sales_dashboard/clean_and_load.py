"""Cleans the raw data with pandas, writes a data-quality report, loads SQLite and runs the 5 KPI queries.

    python clean_and_load.py
    python clean_and_load.py --month 2026-03 --category "Pipes & Tubes" --region Vidarbha
"""
import argparse, os, sqlite3
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RAW, CLEAN = os.path.join(HERE, "raw_sales_production.csv"), os.path.join(HERE, "sales_clean.csv")


def clean_data(raw):
    """Returns (clean_df, report). Every fix is counted so nothing changes silently."""
    rep = {"raw_records": len(raw)}
    df = raw.drop_duplicates(subset="order_id").copy()
    rep["duplicates_removed"] = rep["raw_records"] - len(df)
    n = len(df); df = df.dropna(subset=["order_date"]).copy()
    rep["dropped_missing_date"] = n - len(df)
    rep["filled_region_unknown"] = int(df["region"].isna().sum())
    df["region"] = df["region"].fillna("Unknown")
    rep["filled_price_with_product_median"] = int(df["unit_price"].isna().sum())
    df["unit_price"] = df["unit_price"].fillna(df.groupby("product")["unit_price"].transform("median"))
    rep["filled_delivered_with_ordered"] = int(df["delivered_qty"].isna().sum())
    df["delivered_qty"] = df["delivered_qty"].fillna(df["order_qty"])
    df["order_date"] = pd.to_datetime(df["order_date"]).dt.strftime("%Y-%m-%d")
    rep["clean_records"] = len(df)
    return df, rep


def run_pipeline():
    df, rep = clean_data(pd.read_csv(RAW))
    df.to_csv(CLEAN, index=False)
    return df, rep


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--month"); ap.add_argument("--category"); ap.add_argument("--region")
    args = ap.parse_args()
    df, rep = run_pipeline()
    print("DATA QUALITY REPORT")
    for k, v in rep.items():
        print(f"  {k:36s}{v}")
    con = sqlite3.connect(":memory:"); df.to_sql("sales_clean", con, index=False)
    params = {"month": args.month, "category": args.category, "region": args.region}
    print("\nFilters:", {k: v or "all" for k, v in params.items()}, "\n")
    titles = ["KPI 1: Monthly sales", "KPI 2: Production output", "KPI 3: Stock level",
              "KPI 4: Order fulfilment rate", "KPI 5: Top products by sales"]
    for title, q in zip(titles, [x.strip() for x in open(os.path.join(HERE, "kpis.sql")).read().split(";") if "SELECT" in x]):
        print(title)
        out = pd.read_sql_query(q, con, params=params)
        print(out.head(12).to_string(index=False) if len(out) else "(no rows)", "\n")
