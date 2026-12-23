"""Web interface for the mini SAP MM simulator.   Run: python app.py  ->  http://127.0.0.1:5000
Screens are named after the SAP transactions they imitate."""
import os
from datetime import date
from flask import Flask, request, redirect, url_for, render_template_string, flash
from markupsafe import Markup, escape
import inventory as inv

app = Flask(__name__)
app.secret_key = "dev-only"
if not os.path.exists(inv.DB):
    _c = inv.init_db(); inv.seed(_c); _c.close()

BASE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mini SAP MM</title><style>
body{font:14px/1.45 Arial,sans-serif;margin:0;background:#f4f6f8;color:#1b2330}
nav{background:#0070c0;padding:10px 16px;display:flex;flex-wrap:wrap;gap:4px 16px}nav a{color:#fff;text-decoration:none;font-weight:600}
.w{max-width:1100px;margin:16px auto;padding:0 16px}.c{background:#fff;border:1px solid #dde1e6;border-radius:8px;padding:14px;margin-bottom:14px;overflow-x:auto}
h2{font-size:15px;margin:0 0 10px}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #e6e9ed;white-space:nowrap}th{color:#667085;font-size:12px}
td.n,th.n{text-align:right}.k{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:14px}
.k div{background:#fff;border:1px solid #dde1e6;border-radius:8px;padding:12px}.k b{display:block;font-size:22px}.k span{color:#667085;font-size:12px}
.t{padding:2px 8px;border-radius:99px;font-weight:700;font-size:12px}.ok{background:#e3f4ea;color:#1a7f4b}.bad{background:#fde8e6;color:#b42318}.mid{background:#fff1e0;color:#b54708}
.msg{padding:10px 12px;border-radius:6px;margin-bottom:12px}.good{background:#e3f4ea}.error{background:#fde8e6}
input,select,button{font:inherit;padding:6px 8px;margin:2px 6px 2px 0}button{background:#0070c0;color:#fff;border:0;border-radius:6px;cursor:pointer}
.r{display:grid;grid-template-columns:150px 1fr 90px;gap:8px;align-items:center;margin:4px 0;font-size:13px}.tr{background:#e6e9ed;height:12px;border-radius:4px}.f{background:#4b94d6;height:100%;border-radius:4px}
form.i{display:inline}.m{color:#667085;font-size:12px}
</style></head><body><nav><a href="/">Dashboard</a><a href="/mmbe">MMBE Stock</a><a href="/me21n">ME21N Create PO</a><a href="/migo">MIGO Goods movement</a>
<a href="/mb51">MB51 Documents</a><a href="/miro">MIRO Invoice</a><a href="/mrp">MRP Run</a><a href="/fagll">Accounting</a><a href="/reports">Reports</a></nav>
<div class="w">{% for cat,m in get_flashed_messages(with_categories=true) %}<div class="msg {{cat}}">{{m}}</div>{% endfor %}{{body|safe}}</div></body></html>"""


def page(tpl, **ctx):
    return render_template_string(BASE, body=render_template_string(tpl, **ctx))


def q(sql, *args):
    con = inv.connect()
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def run(fn, ok_msg, back):
    con = inv.connect()
    try:
        res = fn(con)
        flash(ok_msg(res) if callable(ok_msg) else ok_msg, "good")
    except (ValueError, KeyError) as e:
        flash(str(e), "error")
    finally:
        con.close()
    return redirect(url_for(back))


def table(rows, cols):
    if not rows:
        return Markup("<p>(none)</p>")
    h = "".join(f"<th>{escape(c)}</th>" for c in cols)
    b = "".join("<tr>" + "".join(f"<td>{escape('-' if r[c] is None else (f'{r[c]:,.2f}' if isinstance(r[c], float) else r[c]))}</td>" for c in cols) + "</tr>" for r in rows)
    return Markup(f"<table><tr>{h}</tr>{b}</table>")


def bars(items):
    mx = max([v for _, v in items] + [1])
    return Markup("".join(f'<div class="r"><div>{escape(l)}</div><div class="tr"><div class="f" style="width:{max(v/mx*100,0):.0f}%"></div></div><div class="m">{v:,.0f}</div></div>' for l, v in items))


@app.route("/")
def dashboard():
    con = inv.connect()
    val = con.execute("SELECT COALESCE(SUM(total_value),0) FROM stock").fetchone()[0]
    low = con.execute("SELECT COUNT(*) FROM v_reorder_alerts").fetchone()[0]
    openpo = con.execute("SELECT COUNT(*) FROM purchase_orders WHERE status != 'CLOSED'").fetchone()[0]
    blocked = con.execute("SELECT COUNT(*) FROM invoices WHERE status = 'BLOCKED'").fetchone()[0]
    prs = con.execute("SELECT COUNT(*) FROM purchase_requisitions WHERE status = 'OPEN'").fetchone()[0]
    ok = inv.trial_balance_ok(con)
    con.close()
    sv = [(r["name"], r["stock_value"]) for r in q("SELECT name, stock_value FROM v_stock_valuation ORDER BY stock_value DESC")]
    vp = [(r["supplier"], r["on_time_pct"]) for r in q("SELECT supplier, on_time_pct FROM v_vendor_performance")]
    return page("""<div class="k"><div><b>₹{{'{:,.0f}'.format(val)}}</b><span>Stock value</span></div><div><b>{{low}}</b><span>Items at or below reorder level</span></div>
    <div><b>{{openpo}}</b><span>Open purchase orders</span></div><div><b>{{blocked}}</b><span>Invoices blocked for payment</span></div>
    <div><b>{{prs}}</b><span>Open requisitions</span></div><div><b class="{{'ok' if ok else 'bad'}}" style="background:none">{{'Balanced' if ok else 'OUT OF BALANCE'}}</b><span>Debits equal credits</span></div></div>
    <div class="c"><h2>Stock value by item (INR)</h2>{{bars(sv)}}</div><div class="c"><h2>Supplier on-time delivery (%)</h2>{{bars(vp)}}</div>""",
        val=val, low=low, openpo=openpo, blocked=blocked, prs=prs, ok=ok, sv=sv, vp=vp, bars=bars)


@app.route("/mmbe")
def mmbe():
    rows = q("SELECT * FROM v_stock_valuation")
    return page("""<div class="c"><h2>Stock overview with moving average price</h2><table><tr><th>Code</th><th>Item</th><th>Unit</th><th class="n">On hand</th><th class="n">MAP</th><th class="n">Value</th><th>Status</th></tr>
    {% for r in rows %}<tr><td>{{r.item_code}}</td><td>{{r.name}}</td><td>{{r.unit}}</td><td class="n">{{r.qty_on_hand}}</td><td class="n">{{'{:,.2f}'.format(r.moving_avg_price)}}</td><td class="n">{{'{:,.2f}'.format(r.stock_value)}}</td>
    <td>{% if r.qty_on_hand <= r.reorder_level %}<span class="t bad">REORDER</span>{% else %}<span class="t ok">OK</span>{% endif %}</td></tr>{% endfor %}</table></div>""", rows=rows)


@app.route("/me21n", methods=["GET", "POST"])
def me21n():
    if request.method == "POST":
        f = request.form
        return run(lambda c: inv.create_po(c, int(f["supplier"]), [(f["item"], int(f["qty"]), float(f["price"]), f["delivery"])]),
                   lambda po: f"Purchase order {po} created.", "me21n")
    return page("""<div class="c"><h2>Create purchase order</h2><form method="post">
    <select name="supplier">{% for s in sup %}<option value="{{s.supplier_id}}">{{s.name}}</option>{% endfor %}</select>
    <select name="item">{% for i in items %}<option value="{{i.item_code}}">{{i.item_code}} {{i.name}}</option>{% endfor %}</select>
    <input name="qty" type="number" min="1" placeholder="Quantity" required><input name="price" type="number" step="0.01" min="0" placeholder="Unit price" required>
    <input name="delivery" type="date" value="{{today}}" required><button>Create PO</button></form></div>
    <div class="c"><h2>Purchase orders</h2>{{table(po, ['po_id','supplier','order_date','status','po_value'])}}</div>""",
        sup=q("SELECT * FROM suppliers"), items=q("SELECT * FROM items ORDER BY item_code"), today=date.today().isoformat(),
        po=q("SELECT * FROM v_po_value ORDER BY po_id DESC"), table=table)


@app.route("/migo", methods=["GET", "POST"])
def migo():
    if request.method == "POST":
        f = request.form
        po_item = int(f["po_item"]) if f.get("po_item") else None
        return run(lambda c: inv.post_movement(c, f["mvt"], f["item"], int(f["qty"]), po_item, note=f.get("note") or None),
                   lambda d: f"Material document {d} posted.", "migo")
    return page("""<div class="c"><h2>Goods movement (MIGO)</h2><form method="post">
    <select name="mvt">{% for m in mvts %}<option value="{{m.mvt_code}}">{{m.mvt_code}} {{m.description}}</option>{% endfor %}</select>
    <select name="item">{% for i in items %}<option value="{{i.item_code}}">{{i.item_code}} {{i.name}}</option>{% endfor %}</select>
    <input name="qty" type="number" min="1" placeholder="Quantity" required>
    <select name="po_item"><option value="">No PO (issues and scrapping)</option>{% for p in pend %}<option value="{{p.po_item_id}}">PO {{p.po_id}} | {{p.item_code}} | pending {{p.qty_pending}}</option>{% endfor %}</select>
    <input name="note" placeholder="Note (optional)"><button>Post</button></form>
    <p class="m">101, 102 and 122 need a PO line. Issues are valued at the moving average price.</p></div>
    <div class="c"><h2>Open PO lines</h2>{{table(pend, ['po_id','po_item_id','item_code','qty_ordered','qty_received','qty_pending','delivery_date'])}}</div>""",
        mvts=q("SELECT * FROM movement_types"), items=q("SELECT * FROM items ORDER BY item_code"), pend=q("SELECT * FROM v_pending_po_lines"), table=table)


@app.route("/mb51")
def mb51():
    docs = q("SELECT * FROM v_material_docs ORDER BY doc_id DESC")
    return page("""<div class="c"><h2>Material documents</h2><table><tr><th>Doc</th><th>Date</th><th>Mvt</th><th>Description</th><th>Item</th><th class="n">Qty</th><th class="n">Amount</th><th>Status</th><th></th></tr>
    {% for d in docs %}<tr><td>{{d.doc_id}}</td><td>{{d.doc_date}}</td><td>{{d.mvt_code}}</td><td>{{d.description}}</td><td>{{d.item_code}}</td><td class="n">{{d.qty}}</td><td class="n">{{'{:,.2f}'.format(d.amount)}}</td>
    <td>{% if d.reversed_by %}<span class="t mid">REVERSED by {{d.reversed_by}}</span>{% elif d.reversal_of %}<span class="t mid">reversal of {{d.reversal_of}}</span>{% endif %}</td>
    <td>{% if not d.reversed_by and not d.reversal_of %}<form class="i" method="post" action="/reverse/{{d.doc_id}}"><button>Reverse</button></form>{% endif %}</td></tr>{% endfor %}</table></div>""", docs=docs)


@app.post("/reverse/<int:doc_id>")
def reverse(doc_id):
    return run(lambda c: inv.reverse_document(c, doc_id), lambda n: f"Reversed with document {n}.", "mb51")


@app.route("/miro", methods=["GET", "POST"])
def miro():
    if request.method == "POST":
        f = request.form
        def go(c):
            return inv.post_invoice(c, int(f["po"]), float(f["amount"]), f["ref"])
        con = inv.connect()
        try:
            _, status, var = go(con)
            flash(f"Invoice {status.lower()}. Variance vs goods received: {var:,.2f}.", "good" if status == "POSTED" else "error")
        except ValueError as e:
            flash(str(e), "error")
        finally:
            con.close()
        return redirect(url_for("miro"))
    return page("""<div class="c"><h2>Enter invoice (3-way match, tolerance {{tol}}%)</h2><form method="post">
    <select name="po">{% for p in pos %}<option value="{{p.po_id}}">PO {{p.po_id}} {{p.supplier}}</option>{% endfor %}</select>
    <input name="ref" placeholder="Supplier invoice no." required><input name="amount" type="number" step="0.01" min="0.01" placeholder="Invoice amount" required><button>Post invoice</button></form></div>
    <div class="c"><h2>Invoices</h2><table><tr><th>ID</th><th>PO</th><th>Reference</th><th class="n">Invoice</th><th class="n">Expected</th><th>Status</th><th></th></tr>
    {% for i in invs %}<tr><td>{{i.inv_id}}</td><td>{{i.po_id}}</td><td>{{i.supplier_ref}}</td><td class="n">{{'{:,.2f}'.format(i.amount)}}</td><td class="n">{{'{:,.2f}'.format(i.expected_amount)}}</td>
    <td><span class="t {{'ok' if i.status=='POSTED' else 'bad'}}">{{i.status}}</span></td>
    <td>{% if i.status=='BLOCKED' %}<form class="i" method="post" action="/release/{{i.inv_id}}"><button>Release</button></form>{% endif %}</td></tr>{% endfor %}</table></div>""",
        pos=q("SELECT * FROM v_po_value ORDER BY po_id"), invs=q("SELECT * FROM invoices ORDER BY inv_id DESC"), tol=int(inv.TOLERANCE * 100))


@app.post("/release/<int:inv_id>")
def release(inv_id):
    return run(lambda c: inv.release_invoice(c, inv_id), "Invoice released and booked.", "miro")


@app.route("/mrp", methods=["GET", "POST"])
def mrp():
    if request.method == "POST":
        return run(lambda c: inv.run_mrp(c), lambda r: f"MRP created {len(r)} requisition(s)." if r else "MRP found nothing to order.", "mrp")
    return page("""<div class="c"><h2>Material requirements planning</h2><form method="post"><button>Run MRP</button></form>
    <p class="m">Available = stock + open PO quantity + open requisitions. If it is at or below the reorder level, a requisition is created in whole lots.</p></div>
    <div class="c"><h2>Purchase requisitions</h2><table><tr><th>PR</th><th>Item</th><th class="n">Qty</th><th>Source</th><th>Date</th><th>Status</th><th>Convert to PO</th></tr>
    {% for p in prs %}<tr><td>{{p.pr_id}}</td><td>{{p.item_code}}</td><td class="n">{{p.qty}}</td><td>{{p.source}}</td><td>{{p.created_date}}</td><td>{{p.status}}{% if p.po_id %} (PO {{p.po_id}}){% endif %}</td>
    <td>{% if p.status=='OPEN' %}<form class="i" method="post" action="/convert/{{p.pr_id}}"><input name="price" type="number" step="0.01" placeholder="Price" required style="width:90px">
    <input name="delivery" type="date" value="{{today}}" required><button>Convert</button></form>{% endif %}</td></tr>{% endfor %}</table></div>""",
        prs=q("""SELECT p.*, i.item_code, i.preferred_supplier_id FROM purchase_requisitions p JOIN items i ON i.item_id = p.item_id ORDER BY p.pr_id DESC"""), today=date.today().isoformat())


@app.post("/convert/<int:pr_id>")
def convert(pr_id):
    f = request.form
    sup = q("SELECT i.preferred_supplier_id s FROM purchase_requisitions p JOIN items i ON i.item_id = p.item_id WHERE p.pr_id = ?", pr_id)
    sid = (sup[0]["s"] if sup else None) or 1
    return run(lambda c: inv.convert_pr(c, pr_id, sid, float(f["price"]), f["delivery"]), lambda po: f"Purchase order {po} created from requisition {pr_id}.", "mrp")


@app.route("/fagll")
def fagll():
    ok = inv.trial_balance_ok(inv.connect())
    return page("""<div class="c"><h2>Trial balance <span class="t {{'ok' if ok else 'bad'}}">{{'Balanced' if ok else 'Out of balance'}}</span></h2>{{table(tb, ['account','debit','credit','balance'])}}</div>
    <div class="c"><h2>Latest accounting entries</h2>{{table(lines, ['line_id','doc_date','source','account','debit','credit'])}}</div>""",
        ok=ok, tb=q("SELECT * FROM v_trial_balance"), lines=q("SELECT * FROM accounting_documents ORDER BY line_id DESC LIMIT 30"), table=table)


@app.route("/reports")
def reports():
    return page("""<div class="c"><h2>ABC analysis (by consumption value)</h2>{{table(abc, ['item_code','name','consumption_value','cumulative_pct','abc_class'])}}</div>
    <div class="c"><h2>Vendor performance</h2>{{table(vp, ['supplier','receipts','on_time_pct','avg_delay_days'])}}</div>
    <div class="c"><h2>Reorder alerts</h2>{{table(al, ['item_code','name','qty_on_hand','reorder_level','shortfall'])}}</div>
    <div class="c"><h2>Supplier-wise purchases</h2>{{table(sp, ['supplier','orders','total_purchase_value'])}}</div>""",
        abc=q("SELECT * FROM v_abc_analysis"), vp=q("SELECT * FROM v_vendor_performance"), al=q("SELECT * FROM v_reorder_alerts"),
        sp=q("SELECT * FROM v_supplier_purchases"), table=table)


if __name__ == "__main__":
    app.run(debug=True)
