"""Web dashboard: 5 KPIs with 3 filters, forecast, anomaly detection, Pareto.   Run: python app.py  ->  http://127.0.0.1:5002
The first run creates the data automatically."""
import os, sqlite3
import pandas as pd
from flask import Flask, request, render_template_string
from markupsafe import Markup, escape
import analytics, clean_and_load, generate_data

HERE = os.path.dirname(os.path.abspath(__file__))
if not os.path.exists(clean_and_load.CLEAN):
    if not os.path.exists(clean_and_load.RAW):
        import csv
        rows = generate_data.build()
        with open(clean_and_load.RAW, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    clean_and_load.run_pipeline()

df = pd.read_csv(clean_and_load.CLEAN)
con = sqlite3.connect(":memory:", check_same_thread=False)
df.to_sql("sales_clean", con, index=False)
QUERIES = [q.strip() for q in open(os.path.join(HERE, "kpis.sql")).read().split(";") if "SELECT" in q]
TITLES = ["KPI 1: Monthly sales (INR)", "KPI 2: Production output (units)", "KPI 3: Stock level by category (units)",
          "KPI 4: Order fulfilment rate (%)", "KPI 5: Top 5 products by sales (INR)"]
ANOM, _ = analytics.anomalies(df)
FC = analytics.forecast(df)
PARETO = analytics.pareto(df)
months, cats, regions = sorted(df.order_date.str[:7].unique()), sorted(df.product_category.unique()), sorted(df.region.unique())
app = Flask(__name__)

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Production and Sales Dashboard</title><style>
body{font:14px/1.45 Arial,sans-serif;margin:0;background:#f4f6f8;color:#1b2330}header{background:#0070c0;color:#fff;padding:12px 16px;font-weight:700;font-size:16px}
.w{max-width:1100px;margin:16px auto;padding:0 16px}form{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px;align-items:end}
label{display:flex;flex-direction:column;font-size:12px;color:#667085;gap:3px}select,button{font:inherit;padding:7px 9px;border:1px solid #cfd4da;border-radius:6px}button{background:#0070c0;color:#fff;border:0}
.g{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px;margin-bottom:14px}.c{background:#fff;border:1px solid #dde1e6;border-radius:8px;padding:14px;overflow-x:auto}
.c h2{font-size:14px;margin:0 0 10px}.r{display:grid;grid-template-columns:130px 1fr 80px;gap:8px;align-items:center;margin:5px 0;font-size:13px}
.t{background:#e6e9ed;height:14px;border-radius:4px}.f{background:#4b94d6;height:100%;border-radius:4px}.v{text-align:right;color:#667085}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:5px 8px;border-bottom:1px solid #e6e9ed;white-space:nowrap}th{color:#667085;font-size:12px}
.m{color:#667085;font-size:12px;margin-top:8px}.A{color:#b42318;font-weight:700}.B{color:#b54708;font-weight:700}.C{color:#667085;font-weight:700}
</style></head><body><header>Production and Sales Dashboard</header><div class="w">
<form method="get">
<label>Month<select name="month"><option value="">All</option>{% for m in months %}<option {{'selected' if m==sel.month}}>{{m}}</option>{% endfor %}</select></label>
<label>Product category<select name="category"><option value="">All</option>{% for m in cats %}<option {{'selected' if m==sel.category}}>{{m}}</option>{% endfor %}</select></label>
<label>Region<select name="region"><option value="">All</option>{% for m in regions %}<option {{'selected' if m==sel.region}}>{{m}}</option>{% endfor %}</select></label>
<button>Apply filters</button></form>
<div class="g">{% for title, rows in panels %}<div class="c"><h2>{{title}}</h2>
{% for label, val, pct in rows %}<div class="r"><div>{{label}}</div><div class="t"><div class="f" style="width:{{pct}}%"></div></div><div class="v">{{val}}</div></div>{% else %}<p>(no data)</p>{% endfor %}</div>{% endfor %}</div>
<div class="c" style="margin-bottom:14px"><h2>Sales forecast (next 3 months, all data)</h2>{{chart}}
<p class="m">Solid line is actual monthly sales (anomalies replaced by the local median). Dashed line is a linear trend forecast.
Backtest on the last 3 months, MAPE: trend model {{bt.trend_model_mape}}%, naive last month {{bt.naive_last_month_mape}}%, 3-month average {{bt.moving_avg_3m_mape}}%.
The model is only worth using if it beats the baselines, so read these numbers before trusting the line.</p></div>
<div class="g"><div class="c"><h2>Anomaly days (robust z-score above 4)</h2><table><tr><th>Date</th><th>Sales</th><th>Expected</th><th>z</th></tr>
{% for a in anom %}<tr><td>{{a.date}}</td><td>{{'{:,.0f}'.format(a.sales)}}</td><td>{{'{:,.0f}'.format(a.expected)}}</td><td>{{a.robust_z}}</td></tr>{% endfor %}</table>
<p class="m">Likely bulk orders or data entry errors. Check these before reporting.</p></div>
<div class="c"><h2>Pareto: products by sales</h2><table><tr><th>Product</th><th>Sales</th><th>Cumulative %</th><th>Class</th></tr>
{% for p in pareto %}<tr><td>{{p.product}}</td><td>{{'{:,.0f}'.format(p.sales)}}</td><td>{{p.cumulative_pct}}</td><td class="{{p.abc_class}}">{{p.abc_class}}</td></tr>{% endfor %}</table></div></div>
</div></body></html>"""


def forecast_svg():
    hist, fc = FC["history"], FC["forecast"]
    pts = hist + fc
    W, H, L, B, T = 960, 260, 70, 30, 15
    mx = max(v for _, v in pts) * 1.1
    xs = lambda i: L + i * (W - L - 20) / (len(pts) - 1)
    ys = lambda v: T + (H - T - B) * (1 - v / mx)
    path = lambda arr, off: " ".join(f"{xs(i + off):.1f},{ys(v):.1f}" for i, (_, v) in enumerate(arr))
    grid = "".join(f'<line x1="{L}" x2="{W-20}" y1="{ys(mx*k/4):.1f}" y2="{ys(mx*k/4):.1f}" stroke="#e6e9ed"/><text x="{L-6}" y="{ys(mx*k/4)+4:.1f}" font-size="11" text-anchor="end" fill="#667085">{mx*k/4/1000:,.0f}k</text>' for k in range(5))
    labels = "".join(f'<text x="{xs(i):.1f}" y="{H-8}" font-size="11" text-anchor="middle" fill="#667085">{m[2:]}</text>' for i, (m, _) in enumerate(pts) if i % 2 == 0)
    link = f"{xs(len(hist)-1):.1f},{ys(hist[-1][1]):.1f} {xs(len(hist)):.1f},{ys(fc[0][1]):.1f}"
    svg = (f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" aria-label="Sales forecast chart">{grid}{labels}'
           f'<polyline fill="none" stroke="#0070c0" stroke-width="3" points="{path(hist, 0)}"/>'
           f'<polyline fill="none" stroke="#b54708" stroke-width="3" stroke-dasharray="7 5" points="{link} {path(fc, len(hist))}"/></svg>')
    return Markup(svg)


@app.route("/")
def index():
    sel = {k: request.args.get(k) or None for k in ("month", "category", "region")}
    panels = []
    for title, q in zip(TITLES, QUERIES):
        out = pd.read_sql_query(q, con, params=sel)
        if out.empty:
            panels.append((title, [])); continue
        labels, vals = out.iloc[:, 0].astype(str), out.iloc[:, 1].astype(float)
        mx = max(vals.max(), 1)
        panels.append((title, [(l, f"{v:,.1f}" if "rate" in title else f"{v:,.0f}", round(v / mx * 100)) for l, v in zip(labels, vals)]))
    return render_template_string(PAGE, panels=panels, months=months, cats=cats, regions=regions,
                                  sel={k: v or "" for k, v in sel.items()}, chart=forecast_svg(), bt=FC["backtest"],
                                  anom=ANOM.to_dict("records"), pareto=PARETO.to_dict("records"))


if __name__ == "__main__":
    app.run(port=5002, debug=True)
