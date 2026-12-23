"""Web interface for the Maintenance Tracker.   Run: python app.py  ->  http://127.0.0.1:5001"""
import os
from datetime import date
from flask import Flask, request, redirect, url_for, render_template_string, flash
from markupsafe import Markup, escape
import maintenance as mt

app = Flask(__name__)
app.secret_key = "dev-only"
if not os.path.exists(mt.DB):
    _c = mt.init_db(); mt.seed(_c); _c.close()

BASE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Maintenance Tracker</title><style>
body{font:14px/1.45 Arial,sans-serif;margin:0;background:#f4f6f8;color:#1b2330}nav{background:#0070c0;padding:10px 16px}nav a{color:#fff;margin-right:16px;text-decoration:none;font-weight:600}
.w{max-width:1100px;margin:16px auto;padding:0 16px}.c{background:#fff;border:1px solid #dde1e6;border-radius:8px;padding:14px;margin-bottom:14px;overflow-x:auto}h2{font-size:15px;margin:0 0 10px}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #e6e9ed;white-space:nowrap}th{color:#667085;font-size:12px}
.t{padding:2px 8px;border-radius:99px;font-weight:700;font-size:12px}.A{background:#fde8e6;color:#b42318}.B{background:#fff1e0;color:#b54708}.C{background:#eceff3;color:#667085}
.msg{padding:10px 12px;border-radius:6px;margin-bottom:12px}.good{background:#e3f4ea}.error{background:#fde8e6}
input,select,button{font:inherit;padding:6px 8px;margin:2px 6px 2px 0}button{background:#0070c0;color:#fff;border:0;border-radius:6px;cursor:pointer}form.i{display:inline}
.r{display:grid;grid-template-columns:200px 1fr 90px;gap:8px;align-items:center;margin:4px 0;font-size:13px}.tr{background:#e6e9ed;height:12px;border-radius:4px}.f{background:#4b94d6;height:100%;border-radius:4px}.m{color:#667085;font-size:12px}
</style></head><body><nav><a href="/">Overview</a><a href="/reliability">Reliability</a><a href="/cost">Cost</a></nav>
<div class="w">{% for cat,m in get_flashed_messages(with_categories=true) %}<div class="msg {{cat}}">{{m}}</div>{% endfor %}{{body|safe}}</div></body></html>"""


def page(tpl, **ctx):
    return render_template_string(BASE, body=render_template_string(tpl, **ctx))


def act(fn, ok, back="home"):
    con = mt.connect()
    try:
        res = fn(con)                                   # do the work first, then report success
        flash(ok(res) if callable(ok) else ok, "good")
    except (ValueError, KeyError) as e:
        flash(str(e), "error")
    finally:
        con.close()
    return redirect(url_for(back))


def bars(items, unit=""):
    mx = max([v for _, v in items] + [1])
    return Markup("".join(f'<div class="r"><div>{escape(l)}</div><div class="tr"><div class="f" style="width:{max(v/mx*100,0):.0f}%"></div></div><div class="m">{v:,.0f}{unit}</div></div>' for l, v in items))


@app.route("/")
def home():
    today = request.args.get("today", date.today().isoformat())
    con = mt.connect()
    risk, over = mt.risk_ranking(con, today), mt.overdue(con, today)
    openb = [dict(r) for r in con.execute("SELECT * FROM v_open_breakdowns")]
    tags = [r["tag"] for r in con.execute("SELECT tag FROM equipment ORDER BY tag")]
    con.close()
    return page("""<div class="c"><h2>Which machine first? (risk ranking, as of {{today}})</h2><table><tr><th>Tag</th><th>Equipment</th><th>Crit.</th><th>Score</th><th>Why</th></tr>
    {% for r in risk %}<tr><td>{{r.tag}}</td><td>{{r.name}}</td><td><span class="t {{r.criticality}}">{{r.criticality}}</span></td><td>{{r.risk_score}}</td><td>{{r.why}}</td></tr>{% endfor %}</table></div>
    <div class="c"><h2>Overdue preventive maintenance</h2>{% if over %}<table><tr><th>Tag</th><th>Task</th><th>Due</th><th>Days overdue</th><th>Technician</th><th>Mark done</th></tr>
    {% for o in over %}<tr><td>{{o.tag}}</td><td>{{o.task}}</td><td>{{o.next_due}}</td><td>{{o.days_overdue}}</td><td>{{o.technician}}</td>
    <td><form class="i" method="post" action="/complete/{{o.schedule_id}}"><input name="hours" type="number" step="0.5" min="0" value="1" style="width:70px" title="Labour hours"><button>Done today</button></form></td></tr>{% endfor %}</table>
    {% else %}<p>Nothing overdue.</p>{% endif %}</div>
    <div class="c"><h2>Open breakdowns</h2>{% if openb %}<table><tr><th>ID</th><th>Tag</th><th>Reported</th><th>Cause</th><th>Resolve</th></tr>
    {% for b in openb %}<tr><td>{{b.breakdown_id}}</td><td>{{b.tag}}</td><td>{{b.reported_at}}</td><td>{{b.cause}}</td><td><form class="i" method="post" action="/resolve/{{b.breakdown_id}}">
    <input name="at" placeholder="YYYY-MM-DD HH:MM" required><input name="hours" type="number" step="0.5" min="0" value="2" style="width:70px" title="Labour hours">
    <input name="part" placeholder="Part (optional)" style="width:120px"><input name="cost" type="number" step="0.01" min="0" placeholder="Cost" style="width:80px"><button>Resolve</button></form></td></tr>{% endfor %}</table>
    {% else %}<p>No open breakdowns.</p>{% endif %}</div>
    <div class="c"><h2>Log a breakdown</h2><form method="post" action="/breakdown"><select name="tag">{% for t in tags %}<option>{{t}}</option>{% endfor %}</select>
    <input name="at" placeholder="YYYY-MM-DD HH:MM" required><input name="cause" placeholder="Cause" required><button>Log</button></form></div>""",
        today=today, risk=risk, over=over, openb=openb, tags=tags)


@app.post("/complete/<int:sid>")
def complete(sid):
    return act(lambda c: mt.complete_task(c, sid, labour_hours=float(request.form.get("hours") or 1)), lambda n: f"Task done. Next due {n}.")


@app.post("/breakdown")
def breakdown():
    f = request.form
    return act(lambda c: mt.log_breakdown(c, f["tag"], f["at"], f["cause"]), "Breakdown logged.")


@app.post("/resolve/<int:bid>")
def resolve(bid):
    f = request.form
    parts = [(f["part"], 1, float(f["cost"]))] if f.get("part") and f.get("cost") else []
    return act(lambda c: mt.resolve_breakdown(c, bid, f["at"], float(f.get("hours") or 0), parts), "Breakdown resolved and work order created.")


@app.route("/reliability")
def reliability():
    con = mt.connect(); rel = mt.reliability(con, date.today().isoformat()); con.close()
    ok = [(r["tag"] + " " + r["name"], r["mtbf_hours"]) for r in rel if r["mtbf_hours"]]
    return page("""<div class="c"><h2>MTBF (hours between failures, higher is better)</h2>{{bars(ok, ' h')}}</div>
    <div class="c"><h2>Reliability table</h2><table><tr><th>Tag</th><th>Equipment</th><th>Breakdowns</th><th>MTTR (h)</th><th>MTBF (h)</th><th>Availability %</th></tr>
    {% for r in rel %}<tr><td>{{r.tag}}</td><td>{{r.name}}</td><td>{{r.breakdowns}}</td><td>{{r.mttr_hours if r.mttr_hours is not none else '-'}}</td><td>{{'{:,.0f}'.format(r.mtbf_hours) if r.mtbf_hours else '-'}}</td><td>{{r.availability_pct if r.availability_pct is not none else '-'}}</td></tr>{% endfor %}</table>
    <p class="m">MTBF = operating hours since installation divided by number of failures. MTTR = average repair time. Availability = MTBF / (MTBF + MTTR). Open breakdowns count as failures but not in MTTR.</p></div>""", rel=rel, ok=ok, bars=bars)


@app.route("/cost")
def cost():
    con = mt.connect(); ec = [dict(r) for r in con.execute("SELECT * FROM v_equipment_cost")]
    wo = [dict(r) for r in con.execute("SELECT * FROM v_work_order_cost ORDER BY wo_id DESC")]; con.close()
    return page("""<div class="c"><h2>Maintenance cost by equipment (INR)</h2>{{bars(items)}}</div>
    <div class="c"><h2>Work orders</h2><table><tr><th>WO</th><th>Tag</th><th>Type</th><th>Date</th><th>Labour</th><th>Parts</th><th>Total</th></tr>
    {% for w in wo %}<tr><td>{{w.wo_id}}</td><td>{{w.tag}}</td><td>{{w.wo_type}}</td><td>{{w.completed_on}}</td><td>{{'{:,.0f}'.format(w.labour_cost)}}</td><td>{{'{:,.0f}'.format(w.parts_cost)}}</td><td>{{'{:,.0f}'.format(w.total_cost)}}</td></tr>{% endfor %}</table></div>""",
        items=[(e["tag"] + " " + e["name"], e["total_cost"]) for e in ec], wo=wo, bars=bars)


if __name__ == "__main__":
    app.run(port=5001, debug=True)
