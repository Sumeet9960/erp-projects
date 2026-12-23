"""Equipment Maintenance Tracker (Python + SQLite).

  * Preventive schedules with overdue alerts, breakdown logs and work orders with labour and spare-part costs
  * Reliability KPIs per machine: MTBF, MTTR and availability
  * Risk score that ranks which machine needs attention first (and says why)

Usage
    python maintenance.py demo [--today YYYY-MM-DD]
    python maintenance.py init | seed
    python maintenance.py overdue | reliability | risk | cost [--today YYYY-MM-DD]
"""
import sqlite3, sys, os, argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DB, SCHEMA = os.path.join(HERE, "maintenance.db"), os.path.join(HERE, "schema.sql")
CRIT_WEIGHT = {"A": 3, "B": 2, "C": 1}
FMT = "%Y-%m-%d %H:%M"


def connect():
    con = sqlite3.connect(DB)
    con.isolation_level = None
    con.execute("PRAGMA foreign_keys = ON")
    con.row_factory = sqlite3.Row
    return con


@contextmanager
def tx(con):
    con.execute("BEGIN")
    try:
        yield
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK"); raise


def init_db():
    if os.path.exists(DB):
        os.remove(DB)
    con = connect()
    con.executescript(open(SCHEMA).read())
    return con


def _equipment(con, tag):
    row = con.execute("SELECT * FROM equipment WHERE tag = ?", (tag,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown equipment tag {tag}")
    return row


def overdue(con, today):
    return [dict(r) for r in con.execute("""
        SELECT s.schedule_id, e.tag, e.name, e.criticality, s.task, s.next_due,
               CAST(julianday(:t) - julianday(s.next_due) AS INTEGER) AS days_overdue, t.name AS technician
        FROM maintenance_schedules s JOIN equipment e ON e.equipment_id = s.equipment_id
        LEFT JOIN technicians t ON t.technician_id = s.technician_id
        WHERE s.next_due < :t ORDER BY e.criticality, days_overdue DESC""", {"t": today})]


def log_breakdown(con, tag, reported_at, cause, technician_id=None):
    eq = _equipment(con, tag)
    if con.execute("SELECT 1 FROM breakdown_logs WHERE equipment_id = ? AND resolved_at IS NULL", (eq["equipment_id"],)).fetchone():
        raise ValueError(f"{tag} already has an open breakdown")
    with tx(con):
        return con.execute("INSERT INTO breakdown_logs(equipment_id, reported_at, cause, technician_id) VALUES (?,?,?,?)",
                           (eq["equipment_id"], reported_at, cause, technician_id)).lastrowid


def resolve_breakdown(con, breakdown_id, resolved_at, labour_hours=0.0, parts=(), technician_id=None):
    """Close a breakdown and create its work order. parts = [(part_code, qty, unit_cost)].
    Everything is saved together or not at all."""
    with tx(con):
        b = con.execute("SELECT * FROM breakdown_logs WHERE breakdown_id = ?", (breakdown_id,)).fetchone()
        if b is None:
            raise ValueError(f"Breakdown {breakdown_id} not found")
        if b["resolved_at"]:
            raise ValueError(f"Breakdown {breakdown_id} is already resolved")
        try:
            con.execute("UPDATE breakdown_logs SET resolved_at = ? WHERE breakdown_id = ?", (resolved_at, breakdown_id))
        except sqlite3.IntegrityError:
            raise ValueError("Resolved time cannot be earlier than the reported time")
        wo = con.execute("""INSERT INTO work_orders(equipment_id, wo_type, breakdown_id, completed_on, labour_hours, technician_id)
                            VALUES (?, 'BREAKDOWN', ?, ?, ?, ?)""",
                         (b["equipment_id"], breakdown_id, resolved_at[:10], labour_hours, technician_id or b["technician_id"])).lastrowid
        for code, qty, cost in parts:
            con.execute("INSERT INTO spare_parts_used(wo_id, part_code, qty, unit_cost) VALUES (?,?,?,?)", (wo, code, qty, cost))
        return wo


def complete_task(con, schedule_id, done_on=None, labour_hours=1.0, parts=()):
    """Do a preventive task: roll next_due forward and record the work order."""
    done_on = done_on or date.today().isoformat()
    with tx(con):
        s = con.execute("SELECT * FROM maintenance_schedules WHERE schedule_id = ?", (schedule_id,)).fetchone()
        if s is None:
            raise ValueError(f"Schedule {schedule_id} not found")
        nxt = (date.fromisoformat(done_on) + timedelta(days=s["frequency_days"])).isoformat()
        con.execute("UPDATE maintenance_schedules SET last_done = ?, next_due = ? WHERE schedule_id = ?", (done_on, nxt, schedule_id))
        wo = con.execute("""INSERT INTO work_orders(equipment_id, wo_type, schedule_id, completed_on, labour_hours, technician_id)
                            VALUES (?, 'PREVENTIVE', ?, ?, ?, ?)""",
                         (s["equipment_id"], schedule_id, done_on, labour_hours, s["technician_id"])).lastrowid
        for code, qty, cost in parts:
            con.execute("INSERT INTO spare_parts_used(wo_id, part_code, qty, unit_cost) VALUES (?,?,?,?)", (wo, code, qty, cost))
        return nxt


def reliability(con, today):
    """MTBF = operating hours between failures, MTTR = mean time to repair, availability = MTBF / (MTBF + MTTR).
    Operating hours = hours from installation (or first record) to today minus total repair time."""
    out = []
    for e in con.execute("SELECT * FROM equipment ORDER BY tag").fetchall():
        reps = [r["repair_hours"] for r in con.execute(
            "SELECT repair_hours FROM v_breakdown_hours WHERE equipment_id = ?", (e["equipment_id"],))]
        n_all = con.execute("SELECT COUNT(*) FROM breakdown_logs WHERE equipment_id = ?", (e["equipment_id"],)).fetchone()[0]
        span = (datetime.fromisoformat(today) - datetime.fromisoformat(e["installed_on"])).total_seconds() / 3600
        row = {"tag": e["tag"], "name": e["name"], "breakdowns": n_all, "mttr_hours": None, "mtbf_hours": None, "availability_pct": None}
        if reps and n_all:
            mttr = sum(reps) / len(reps)
            uptime = max(span - sum(reps), 0)
            mtbf = uptime / n_all
            row.update(mttr_hours=round(mttr, 1), mtbf_hours=round(mtbf, 0), availability_pct=round(100 * mtbf / (mtbf + mttr), 2))
        out.append(row)
    return out


def risk_ranking(con, today):
    """Risk score = criticality weight x (1 + breakdowns in the last 180 days + overdue tasks + open breakdown * 3)
    + 0.1 x total overdue days. The 'why' column tells the planner what drives each score."""
    cutoff = (datetime.fromisoformat(today) - timedelta(days=180)).strftime(FMT)
    over = {}
    for o in overdue(con, today):
        a = over.setdefault(o["tag"], [0, 0]); a[0] += 1; a[1] += o["days_overdue"]
    ranked = []
    for e in con.execute("SELECT * FROM equipment").fetchall():
        recent = con.execute("SELECT COUNT(*) FROM breakdown_logs WHERE equipment_id = ? AND reported_at >= ?", (e["equipment_id"], cutoff)).fetchone()[0]
        open_b = con.execute("SELECT COUNT(*) FROM breakdown_logs WHERE equipment_id = ? AND resolved_at IS NULL", (e["equipment_id"],)).fetchone()[0]
        n_over, days = over.get(e["tag"], [0, 0])
        score = CRIT_WEIGHT[e["criticality"]] * (1 + recent + n_over + 3 * open_b) + 0.1 * days
        why = [f"{recent} breakdown(s) in 180 days"] if recent else []
        if n_over: why.append(f"{n_over} overdue task(s), {days} days in total")
        if open_b: why.append("currently down")
        ranked.append({"tag": e["tag"], "name": e["name"], "criticality": e["criticality"], "risk_score": round(score, 1),
                       "why": "; ".join(why) or "no issues"})
    return sorted(ranked, key=lambda r: -r["risk_score"])


def seed(con):
    con.executemany("INSERT INTO technicians(name, trade) VALUES (?,?)", [("R. Patil", "Mechanical"), ("S. Meshram", "Electrical"), ("A. Khan", "Mechanical")])
    con.executemany("INSERT INTO equipment(tag, name, area, criticality, installed_on) VALUES (?,?,?,?,?)", [
        ("CV-101", "Raw material conveyor", "Stockyard", "A", "2024-01-15"), ("CR-201", "Primary crusher", "Crushing", "A", "2023-06-01"),
        ("PM-301", "Cooling water pump", "Utilities", "B", "2024-03-10"), ("FN-401", "Furnace ID fan", "Melt shop", "A", "2023-09-20"),
        ("CP-501", "Air compressor", "Utilities", "C", "2025-02-01"), ("OH-601", "Overhead crane 20T", "Rolling mill", "B", "2024-07-01")])
    for eq, task, freq, last, tech in [(1, "Belt tracking and idler check", 30, "2026-09-05", 1), (1, "Gearbox oil change", 180, "2026-05-02", 1),
            (2, "Liner wear inspection", 45, "2026-08-20", 3), (3, "Bearing grease and alignment", 60, "2026-08-25", 1),
            (4, "Motor insulation resistance test", 90, "2026-07-10", 2), (5, "Filter cleaning", 30, "2026-10-12", 3),
            (6, "Wire rope and brake inspection", 90, "2026-09-10", 2)]:
        con.execute("""INSERT INTO maintenance_schedules(equipment_id, task, frequency_days, last_done, next_due, technician_id)
                       VALUES (?,?,?,?,?,?)""", (eq, task, freq, last, (date.fromisoformat(last) + timedelta(days=freq)).isoformat(), tech))
    for eq, rep, res, cause, tech, hrs, parts in [
        (1, "2026-08-14 06:30", "2026-08-14 11:00", "Belt slipped off idler", 1, 4.5, [("IDLER-ROLL", 2, 1800.0)]),
        (1, "2026-09-22 14:10", "2026-09-22 16:40", "Return roller seized", 3, 2.5, [("ROLLER-BRG", 4, 650.0)]),
        (2, "2026-07-30 09:00", "2026-08-01 17:00", "Jaw plate cracked", 3, 40.0, [("JAW-PLATE", 1, 85000.0)]),
        (3, "2026-10-03 22:15", "2026-10-04 03:45", "Mechanical seal leak", 1, 5.5, [("MECH-SEAL", 1, 4200.0)]),
        (4, "2026-09-12 02:20", "2026-09-12 12:20", "Bearing overheating", 2, 10.0, [("BRG-6310", 2, 384.0)]),
        (4, "2026-10-19 18:00", "2026-10-20 06:00", "Damper actuator failure", 2, 12.0, [("ACTUATOR", 1, 22000.0)])]:
        b = con.execute("INSERT INTO breakdown_logs(equipment_id, reported_at, cause, technician_id) VALUES (?,?,?,?)", (eq, rep, cause, tech)).lastrowid
        resolve_breakdown(con, b, res, hrs, parts)
    log_breakdown(con, "CP-501", "2026-10-25 10:30", "Unloader valve stuck", 3)        # still open
    complete_task(con, 6, "2026-10-28", 1.5, [("FILTER-ELEM", 2, 900.0)])


def table(rows):
    if not rows:
        print("(none)"); return
    cols = list(rows[0].keys()); fmt = lambda v: "-" if v is None else (f"{v:,.2f}" if isinstance(v, float) else str(v))
    w = [max(len(c), *(len(fmt(r[c])) for r in rows)) for c in cols]
    print("  ".join(c.ljust(x) for c, x in zip(cols, w))); print("  ".join("-" * x for x in w))
    for r in rows:
        print("  ".join(fmt(r[c]).ljust(x) for c, x in zip(cols, w)))


def main():
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument("cmd", nargs="?", default="demo"); ap.add_argument("--today", default="2026-10-30")
    a = ap.parse_args()
    if a.cmd == "demo":
        con = init_db(); seed(con)
        print(f"=== OVERDUE PREVENTIVE MAINTENANCE (as of {a.today}) ==="); table(overdue(con, a.today))
        print("\n=== RELIABILITY: MTBF, MTTR, AVAILABILITY ==="); table(reliability(con, a.today))
        print("\n=== RISK RANKING: WHICH MACHINE FIRST? ==="); table(risk_ranking(con, a.today))
        print("\n=== MAINTENANCE COST BY EQUIPMENT ==="); table([dict(r) for r in con.execute("SELECT * FROM v_equipment_cost")])
    elif a.cmd == "init":
        init_db(); print("Database created.")
    elif a.cmd == "seed":
        c = init_db(); seed(c); print("Sample data loaded.")
    else:
        con = connect()
        {"overdue": lambda: table(overdue(con, a.today)), "reliability": lambda: table(reliability(con, a.today)),
         "risk": lambda: table(risk_ranking(con, a.today)),
         "cost": lambda: table([dict(r) for r in con.execute("SELECT * FROM v_equipment_cost")])}.get(a.cmd, lambda: print(__doc__))()


if __name__ == "__main__":
    main()
