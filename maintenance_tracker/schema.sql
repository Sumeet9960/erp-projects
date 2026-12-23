-- Equipment Maintenance Tracker: 6 tables + 5 views
PRAGMA foreign_keys = ON;

CREATE TABLE technicians (
    technician_id INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    trade         TEXT NOT NULL
);

CREATE TABLE equipment (
    equipment_id INTEGER PRIMARY KEY,
    tag          TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    area         TEXT NOT NULL,
    criticality  TEXT NOT NULL DEFAULT 'B' CHECK (criticality IN ('A','B','C')),
    installed_on TEXT NOT NULL
);

CREATE TABLE maintenance_schedules (                   -- preventive maintenance plan
    schedule_id    INTEGER PRIMARY KEY,
    equipment_id   INTEGER NOT NULL REFERENCES equipment(equipment_id),
    task           TEXT NOT NULL,
    frequency_days INTEGER NOT NULL CHECK (frequency_days > 0),
    last_done      TEXT NOT NULL,
    next_due       TEXT NOT NULL,
    technician_id  INTEGER REFERENCES technicians(technician_id)
);

CREATE TABLE breakdown_logs (                          -- corrective maintenance
    breakdown_id  INTEGER PRIMARY KEY,
    equipment_id  INTEGER NOT NULL REFERENCES equipment(equipment_id),
    reported_at   TEXT NOT NULL,
    resolved_at   TEXT,
    cause         TEXT,
    technician_id INTEGER REFERENCES technicians(technician_id),
    CHECK (resolved_at IS NULL OR resolved_at >= reported_at)
);

CREATE TABLE work_orders (                             -- one per preventive task done or breakdown repaired
    wo_id         INTEGER PRIMARY KEY,
    equipment_id  INTEGER NOT NULL REFERENCES equipment(equipment_id),
    wo_type       TEXT NOT NULL CHECK (wo_type IN ('PREVENTIVE','BREAKDOWN')),
    schedule_id   INTEGER REFERENCES maintenance_schedules(schedule_id),
    breakdown_id  INTEGER REFERENCES breakdown_logs(breakdown_id),
    completed_on  TEXT NOT NULL,
    labour_hours  REAL NOT NULL CHECK (labour_hours >= 0),
    labour_rate   REAL NOT NULL DEFAULT 350 CHECK (labour_rate >= 0),
    technician_id INTEGER REFERENCES technicians(technician_id),
    CHECK ((wo_type = 'PREVENTIVE' AND schedule_id IS NOT NULL) OR (wo_type = 'BREAKDOWN' AND breakdown_id IS NOT NULL))
);

CREATE TABLE spare_parts_used (                        -- parts consumed by a work order
    use_id     INTEGER PRIMARY KEY,
    wo_id      INTEGER NOT NULL REFERENCES work_orders(wo_id),
    part_code  TEXT NOT NULL,
    qty        INTEGER NOT NULL CHECK (qty > 0),
    unit_cost  REAL NOT NULL CHECK (unit_cost >= 0)
);

CREATE VIEW v_work_order_cost AS
SELECT w.wo_id, e.tag, w.wo_type, w.completed_on,
       ROUND(w.labour_hours * w.labour_rate, 2) AS labour_cost,
       ROUND(COALESCE(SUM(p.qty * p.unit_cost), 0), 2) AS parts_cost,
       ROUND(w.labour_hours * w.labour_rate + COALESCE(SUM(p.qty * p.unit_cost), 0), 2) AS total_cost
FROM work_orders w JOIN equipment e ON e.equipment_id = w.equipment_id
LEFT JOIN spare_parts_used p ON p.wo_id = w.wo_id GROUP BY w.wo_id;

CREATE VIEW v_equipment_cost AS
SELECT e.tag, e.name,
       COUNT(c.wo_id) AS work_orders,
       ROUND(COALESCE(SUM(c.total_cost), 0), 2) AS total_cost,
       ROUND(COALESCE(SUM(CASE WHEN c.wo_type = 'BREAKDOWN' THEN c.total_cost END), 0), 2) AS breakdown_cost
FROM equipment e LEFT JOIN v_work_order_cost c ON c.tag = e.tag GROUP BY e.equipment_id ORDER BY total_cost DESC;

CREATE VIEW v_open_breakdowns AS
SELECT b.breakdown_id, e.tag, e.name, e.criticality, b.reported_at, b.cause
FROM breakdown_logs b JOIN equipment e ON e.equipment_id = b.equipment_id WHERE b.resolved_at IS NULL;

CREATE VIEW v_schedule_status AS
SELECT s.schedule_id, e.tag, e.name, e.criticality, s.task, s.last_done, s.next_due, s.frequency_days
FROM maintenance_schedules s JOIN equipment e ON e.equipment_id = s.equipment_id;

CREATE VIEW v_breakdown_hours AS
SELECT b.breakdown_id, b.equipment_id, e.tag, b.reported_at, b.resolved_at,
       ROUND((julianday(b.resolved_at) - julianday(b.reported_at)) * 24, 2) AS repair_hours
FROM breakdown_logs b JOIN equipment e ON e.equipment_id = b.equipment_id WHERE b.resolved_at IS NOT NULL;
