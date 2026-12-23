# ERP-style Projects (Python, SQL, Flask)

![tests](../../actions/workflows/tests.yml/badge.svg)

**Live demos:** [Inventory and Procurement](ADD_LINK) | [Sales Dashboard](ADD_LINK) | [Maintenance Tracker](ADD_LINK)

All data is generated sample data, not company data.

Three projects that imitate real ERP work. Everything runs on Python 3 and SQLite.
Install once: `pip install -r requirements.txt`

| Project | Folder | Command line | Web screens |
|---|---|---|---|
| 1. Inventory and Procurement (mini SAP MM) | `inventory_procurement/` | `python inventory.py demo` | `python app.py` -> http://127.0.0.1:5000 |
| 2. Production and Sales Dashboard | `production_sales_dashboard/` | `python generate_data.py` then `python clean_and_load.py` | `python app.py` -> http://127.0.0.1:5002 |
| 3. Equipment Maintenance Tracker | `maintenance_tracker/` | `python maintenance.py demo` | `python app.py` -> http://127.0.0.1:5001 |

Run the tests in any project folder: `python -m unittest discover -s tests -v`
(Inventory 18 tests, Dashboard 8 tests, Maintenance 11 tests.)

## 1. Inventory and Procurement: a mini SAP MM
Follows the procure-to-pay flow of SAP MM. 10 tables, 9 SQL views.

| What | How it works |
|---|---|
| Movement types | Table-driven: 101 goods receipt, 122 return to vendor, 201 issue to cost center, 261 issue to order, 551 scrapping. Each has a reversal (101 -> 102, original + 1). |
| Material documents | Every goods movement creates a document (like MKPF/MSEG), listed in the MB51 screen. Documents can be reversed once. |
| Valuation | Moving average price. Receipts use the PO price, issues use the current average. |
| Accounting | Each movement books balanced debit and credit lines automatically (stock, GR/IR clearing, consumption, WIP, scrap). The trial balance must always balance, and a test checks it. |
| Invoice verification (MIRO) | 3-way match: PO price x goods received against the invoice. Within 2% it posts (difference goes to a price difference account). Beyond that it is BLOCKED until released. You cannot invoice goods twice or goods not received. |
| MRP run | available = stock + open PO quantity + open requisitions. If at or below the reorder level, it creates a requisition rounded up to whole lots (safety stock included). Running it twice creates nothing new. Requisitions convert to POs. |
| Reports | ABC analysis, vendor on-time delivery and average delay, stock valuation, pending PO lines, supplier-wise purchases. |
| Safety | One transaction per posting (all or nothing), a database rule blocks negative stock, over-receipt is rejected. |

Web screens are named after SAP transactions: MMBE (stock), ME21N (create PO), MIGO (goods movement), MB51 (documents), MIRO (invoice), MRP run, accounting, reports.

## 2. Production and Sales Dashboard
- `generate_data.py` creates 5,000 raw records with a growth trend, seasonality, 6 injected bulk-order days, 120 duplicates and blank values.
- `clean_and_load.py` cleans with pandas and prints a data-quality report (every fix is counted), then calculates 5 KPIs in SQL with 3 filters (month, category, region).
- `analytics.py` adds: anomaly detection (robust z-score against a 29-day rolling median), a 3-month sales forecast checked by a backtest against two simple baselines, and a Pareto (ABC) analysis of products.
- `sales_clean.csv` is what you load into Tableau (steps below).

Honest note about the forecast: on this data the trend model is about as accurate as the naive baseline (the dashboard shows the numbers). Use that as a talking point: a model has to beat a simple baseline to be worth using.

### Build the Tableau dashboard (Tableau Public is free)
1. Connect to Text file and choose `sales_clean.csv`.
2. Calculated field `Sales = [delivered_qty] * [unit_price]`.
3. Calculated field `Fulfilment % = SUM([delivered_qty]) / SUM([order_qty])`.
4. Sheets: Sales by month, Production output by month, Stock level by category (`SUM(units_produced) - SUM(delivered_qty)`), Fulfilment % by region, Top 5 products by Sales.
5. Combine into a dashboard, add filters for Month, product_category and region (apply to all worksheets).
6. Publish to Tableau Public and put the link in your resume.

## 3. Equipment Maintenance Tracker
- 6 tables: equipment, technicians, preventive schedules, breakdown logs, work orders, spare parts used. 5 views.
- Overdue alerts (critical equipment first), breakdowns that open and close with a time check, work orders with labour and spare-part cost.
- Reliability KPIs per machine: MTBF, MTTR and availability = MTBF / (MTBF + MTTR).
- Risk ranking: criticality x (recent breakdowns + overdue tasks + open breakdown) with a plain-English "why", so the planner knows which machine to service first.

## Be honest about the data
All data is generated sample data, not company data. Say so in the interview.

## Deploy (free demo links)
`render.yaml` describes all three apps. On render.com choose New > Blueprint, connect this repository and deploy.
Each app gets its own address. Free services may sleep when unused and take about a minute to wake up, and the sample data resets on restart.
Locally you can test the production server with `gunicorn app:app` inside a project folder.
