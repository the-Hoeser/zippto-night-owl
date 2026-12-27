"""Cross-check all 12 answers with in-memory SQLite SQL against metrics.py."""

from pathlib import Path
import csv
import gzip
import sqlite3
import metrics

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"
OUT_DIR = ROOT / "outputs"


def run_verification() -> list[dict]:
    con = sqlite3.connect(":memory:")
    cur = con.cursor()

    cur.execute("""
        CREATE TABLE orders_clean (
            order_id TEXT, customer_id TEXT, store_id TEXT, night_enabled INTEGER,
            city TEXT, experiment_group TEXT, order_date_ist TEXT, hour_ist INTEGER,
            is_night INTEGER, since_launch INTEGER, week_num INTEGER,
            gmv REAL, discount REAL, delivery_fee REAL, refund_gmv REAL, net_gmv REAL,
            on_time INTEGER
        )
    """)
    with gzip.open(CLEAN_DIR / "orders_clean.csv.gz", "rt", newline="", encoding="utf-8") as fh:
        cur.executemany(
            "INSERT INTO orders_clean VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    r["order_id"], r["customer_id"], r["store_id"], 1 if r["night_enabled"] == "True" else 0,
                    r["city"], r["experiment_group"], r["order_date_ist"], int(r["hour_ist"]),
                    1 if r["is_night"] == "True" else 0, 1 if r["since_launch"] == "True" else 0,
                    int(r["week_num"]), float(r["gmv"]), float(r["discount"]), float(r["delivery_fee"]),
                    float(r["refund_gmv"]), float(r["net_gmv"]), 1 if r["on_time"] == "True" else 0,
                )
                for r in csv.DictReader(fh)
            ],
        )

    cur.execute("CREATE TABLE orders_raw (order_id TEXT, source_system TEXT)")
    with open(RAW_DIR / "orders.csv", newline="", encoding="utf-8") as fh:
        cur.executemany(
            "INSERT INTO orders_raw VALUES (?,?)",
            [(r["order_id"], r["source_system"]) for r in csv.DictReader(fh)],
        )

    cur.execute("CREATE TABLE rider_cost (hour INTEGER, rider_cost_per_order REAL)")
    with open(RAW_DIR / "cost_rider_by_hour.csv", encoding="utf-8") as fh:
        cur.executemany(
            "INSERT INTO rider_cost VALUES (?,?)",
            [(int(r["hour"]), float(r["rider_cost_per_order"])) for r in csv.DictReader(fh)],
        )

    cur.execute("CREATE TABLE stores (store_id TEXT, city TEXT, night_enabled INTEGER)")
    with open(RAW_DIR / "stores.csv", encoding="utf-8") as fh:
        cur.executemany(
            "INSERT INTO stores VALUES (?,?,?)",
            [(r["store_id"], r["city"], 1 if r["night_enabled"] == "True" else 0) for r in csv.DictReader(fh)],
        )

    cur.execute("CREATE TABLE exp (customer_id TEXT, experiment_group TEXT)")
    with open(RAW_DIR / "experiment_assignment.csv", encoding="utf-8") as fh:
        cur.executemany(
            "INSERT INTO exp VALUES (?,?)",
            [(r["customer_id"], r["experiment_group"]) for r in csv.DictReader(fh)],
        )

    py_orders = metrics.load_clean_orders()
    py_ref = metrics.load_reference_data()
    checks = []

    def add_check(q_num: int, label: str, py_val, sql_val, matched: bool, note: str = ""):
        checks.append({
            "q_num": q_num,
            "metric": label,
            "python_metrics_py": str(py_val),
            "sqlite_sql": str(sql_val),
            "match": "YES" if matched else "NO",
            "note": note,
        })

    p1 = metrics.q01_delivered_orders(py_orders)
    s1 = cur.execute("SELECT COUNT(*) FROM orders_clean").fetchone()[0]
    add_check(1, "Delivered orders (16 wks)", p1, s1, p1 == s1)

    p2 = metrics.q02_net_gmv_by_city(py_orders)
    s2 = [
        (c, round(v, 2))
        for c, v in cur.execute("""
            SELECT city, SUM(gmv - refund_gmv) AS net_gmv
            FROM orders_clean WHERE since_launch = 1
            GROUP BY city ORDER BY net_gmv DESC
        """).fetchall()
    ]
    add_check(2, "Net GMV by city (ranked)", p2, s2, p2 == s2)

    p3 = metrics.q03_night_order_share_pct(py_orders)
    s3 = round(cur.execute("SELECT 100.0 * AVG(is_night) FROM orders_clean WHERE since_launch = 1").fetchone()[0], 2)
    add_check(3, "Night order share (%)", p3, s3, p3 == s3)

    p4 = metrics.q04_aov_night_vs_day(py_orders)
    r4 = dict(cur.execute("SELECT is_night, ROUND(AVG(gmv), 2) FROM orders_clean WHERE since_launch = 1 GROUP BY is_night").fetchall())
    s4 = {"night": r4[1], "day": r4[0]}
    add_check(4, "AOV night vs day (INR)", p4, s4, p4 == s4)

    p5 = metrics.q05_ontime_pct_night_vs_day(py_orders)
    r5 = dict(cur.execute("SELECT is_night, ROUND(100.0 * AVG(on_time), 2) FROM orders_clean WHERE since_launch = 1 GROUP BY is_night").fetchall())
    s5 = {"night": r5[1], "day": r5[0]}
    add_check(5, "On-time % night vs day", p5, s5, p5 == s5)

    p6 = metrics.q06_cm_per_order_night_vs_day(py_orders, py_ref)
    s6_n = cur.execute("""
        SELECT ROUND((SUM(0.22*(o.gmv - o.discount) + o.delivery_fee - r.rider_cost_per_order - 7.0)
                      - (SELECT COUNT(*)*56*2300.0 FROM stores WHERE night_enabled = 1)) / COUNT(*), 2)
        FROM orders_clean o JOIN rider_cost r ON o.hour_ist = r.hour
        WHERE o.since_launch = 1 AND o.is_night = 1
    """).fetchone()[0]
    s6_d = cur.execute("""
        SELECT ROUND(SUM(0.22*(o.gmv - o.discount) + o.delivery_fee - r.rider_cost_per_order - 7.0) / COUNT(*), 2)
        FROM orders_clean o JOIN rider_cost r ON o.hour_ist = r.hour
        WHERE o.since_launch = 1 AND o.is_night = 0
    """).fetchone()[0]
    add_check(6, "CM / order night vs day (INR)", (p6["night"], p6["day"]), (s6_n, s6_d), (p6["night"], p6["day"]) == (s6_n, s6_d))

    p7 = metrics.q07_worst_city_night_cm(py_orders, py_ref)
    s7_row = cur.execute("""
        SELECT o.city,
               ROUND((SUM(0.22*(o.gmv - o.discount) + o.delivery_fee - r.rider_cost_per_order - 7.0)
                      - sc.cnt * 56 * 2300.0) / COUNT(*), 2) AS cm_po
        FROM orders_clean o
        JOIN rider_cost r ON o.hour_ist = r.hour
        JOIN (SELECT city, COUNT(*) AS cnt FROM stores WHERE night_enabled = 1 GROUP BY city) sc
          ON o.city = sc.city
        WHERE o.since_launch = 1 AND o.is_night = 1
        GROUP BY o.city ORDER BY cm_po ASC LIMIT 1
    """).fetchone()
    add_check(7, "Worst city night CM/order", p7, s7_row, p7 == s7_row)

    p8 = metrics.q08_night_repeat_rate_pct(py_orders)
    s8 = round(cur.execute("""
        SELECT 100.0 * AVG(CASE WHEN n >= 2 THEN 1 ELSE 0 END)
        FROM (SELECT customer_id, COUNT(*) AS n FROM orders_clean WHERE since_launch = 1 AND is_night = 1 GROUP BY customer_id)
    """).fetchone()[0], 2)
    add_check(8, "Night repeat rate (%)", p8, s8, p8 == s8)

    p9 = metrics.q09_refund_rate_pct_night_vs_day(py_orders)
    r9 = dict(cur.execute("""
        SELECT is_night, ROUND(100.0 * SUM(refund_gmv) / SUM(gmv), 2)
        FROM orders_clean WHERE since_launch = 1 GROUP BY is_night
    """).fetchall())
    s9 = {"night": r9[1], "day": r9[0]}
    add_check(9, "Refund rate % night vs day", p9, s9, p9 == s9)

    p10 = metrics.q10_duplicate_rows_removed(py_ref)
    s10 = cur.execute("SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM orders_raw").fetchone()[0]
    add_check(10, "Duplicate rows removed", p10, s10, p10 == s10, "Refund rows have '-R' suffix so distinct order_id does not collapse refunds")

    p11 = metrics.q11_raw_utc_rows(py_ref)
    s11 = cur.execute("SELECT COUNT(*) FROM orders_raw WHERE source_system = 'legacy_pos'").fetchone()[0]
    add_check(11, "Raw rows stamped in UTC", p11, s11, p11 == s11)

    p12 = metrics.q12_experiment_lift(py_orders, py_ref)
    r12 = dict(cur.execute("""
        SELECT e.experiment_group, COUNT(o.order_id) * 1.0 / COUNT(DISTINCT e.customer_id)
        FROM exp e
        LEFT JOIN (SELECT customer_id, order_id FROM orders_clean WHERE since_launch = 1 AND is_night = 1) o
          ON e.customer_id = o.customer_id
        GROUP BY e.experiment_group
    """).fetchall())
    s12 = {
        "free_delivery": round(r12["free_delivery"], 4),
        "control": round(r12["control"], 4),
        "lift_pct": round((r12["free_delivery"] / r12["control"] - 1.0) * 100.0, 2),
    }
    matched_12 = (
        p12["free_delivery"] == s12["free_delivery"]
        and p12["control"] == s12["control"]
        and p12["lift_pct"] == s12["lift_pct"]
    )
    add_check(12, "Experiment lift (ITT)", (p12["free_delivery"], p12["control"], p12["lift_pct"]),
              (s12["free_delivery"], s12["control"], s12["lift_pct"]), matched_12)

    con.close()

    with open(OUT_DIR / "verification_match_table.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(checks[0].keys()))
        w.writeheader()
        w.writerows(checks)

    return checks


if __name__ == "__main__":
    rows = run_verification()
    n_match = sum(1 for r in rows if r["match"] == "YES")
    print(f"SQL vs Python check: {n_match}/{len(rows)} match")
    for r in rows:
        print(f"  Q{r['q_num']:02d} [{r['match']}] {r['metric']}: py={r['python_metrics_py']} | sql={r['sqlite_sql']}")
