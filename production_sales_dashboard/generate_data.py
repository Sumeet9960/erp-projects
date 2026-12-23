"""Creates raw_sales_production.csv: 5,000 records with a growth trend, seasonality, 6 injected
anomaly days (bulk orders), 120 duplicate rows and blank values, so every analysis step has real work to do."""
import random, csv, math
from datetime import date, timedelta

ANOMALY_DATES = ["2025-12-11", "2026-02-04", "2026-03-19", "2026-05-07", "2026-07-22", "2026-09-03"]
PRODUCTS = {
    "Structural Steel": [("MS Angle 50x50", 62), ("MS Channel 100", 68), ("MS Flat 40x6", 58)],
    "Rebar & Wire":     [("TMT Bar 12mm", 64), ("TMT Bar 16mm", 63), ("Binding Wire", 72)],
    "Plates & Sheets":  [("HR Plate 10mm", 66), ("CR Sheet 1.6mm", 74)],
    "Pipes & Tubes":    [("ERW Pipe 2in", 80), ("Square Tube 40x40", 78)],
}
REGIONS = ["Vidarbha", "Marathwada", "Western Maharashtra", "Konkan", "Telangana"]
START = date(2025, 10, 1)


def build(seed=42):
    rnd = random.Random(seed)
    days = [START + timedelta(days=i) for i in range(365)]
    # demand grows about 2.5% a month and has a yearly seasonal swing
    weights = [(1 + 0.025 * i / 30) * (1 + 0.15 * math.sin(2 * math.pi * i / 365)) for i in range(365)]
    rows = []

    def make(order_id, d, bulk=False):
        cat = rnd.choice(list(PRODUCTS)); prod, price = rnd.choice(PRODUCTS[cat])
        ordered = rnd.randint(300, 450) if bulk else rnd.randint(5, 60)
        delivered = ordered if bulk else max(0, ordered - rnd.choice([0, 0, 0, 0, 1, 2, 3, 5, 8]))
        return {"order_id": order_id, "order_date": d.isoformat(), "region": rnd.choice(REGIONS),
                "product_category": cat, "product": prod,
                "units_produced": max(ordered + rnd.randint(-5, 15), 1), "order_qty": ordered, "delivered_qty": delivered,
                "unit_price": round(price * rnd.uniform(0.96, 1.05), 2)}

    for i in range(1, 4851):
        rows.append(make(f"ORD{i:05d}", rnd.choices(days, weights)[0]))
    for k, ds in enumerate(ANOMALY_DATES):
        for j in range(5):
            rows.append(make(f"BLK{k}{j}", date.fromisoformat(ds), bulk=True))
    for r in rnd.sample(rows, 90):  r["region"] = ""
    for r in rnd.sample(rows, 70):  r["unit_price"] = ""
    for r in rnd.sample(rows, 60):  r["delivered_qty"] = ""
    for r in rnd.sample(rows, 25):  r["order_date"] = ""
    rows += rnd.sample(rows, 120)
    rnd.shuffle(rows)
    return rows


if __name__ == "__main__":
    rows = build()
    with open("raw_sales_production.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    print(f"Wrote {len(rows)} raw records")
