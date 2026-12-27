"""
clean.py — Step 1 of Zippto Night Owl analysis.

Uses ONLY Python standard library (zero extra installs needed), runs in ~4 seconds on
all 340,249 raw rows, and produces:
  - data/clean/orders_clean.csv.gz     (delivered, non-test, deduped orders + refund cols)
  - outputs/data_quality_log.csv       (M1: every issue, rows affected, fix, before/after)
  - outputs/data_quality_summary.json  (key counts consumed by analyze.py, app.py, report)

Key cleaning decisions (commented for clarity):
  1. Convert UTC timestamps (source_system == 'legacy_pos', ending in 'Z') to IST (+05:30)
     BEFORE deduplicating or classifying night vs day (00:00-04:00 IST).
  2. Standardize all 13 raw city spellings (trim whitespace, lowercase, map aliases like
     BLR/Bangalore, Bombay, Gurgaon, Hyd) to 4 canonical names BEFORE deduplicating.
  3. Deduplicate on order_id AFTER normalizing city and timestamp (preferring 'app' rows
     deterministically). Raw exact dedup only catches 1,133 rows; normalized dedup catches
     all 3,702 duplicate rows (the extra 2,569 are cross-system / spelling-variant twins).
  4. Exclude QA/test orders (is_test == True or customer_id == 'C_TEST_QA').
  5. Separate REFUNDED negative rows (order_id ending in '-R') and link them to their
     parent DELIVERED order via base_order_id. Refunds are always logged +360 min after the
     parent order, so refund GMV is attributed to the parent order's IST hour and week.
  6. Keep DELIVERED orders only for business KPIs (per questions.md definitions).
"""

from pathlib import Path
from datetime import datetime, timedelta
import collections
import csv
import gzip
import json

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"
OUT_DIR = ROOT / "outputs"

LAUNCH_IST = datetime(2026, 9, 28, 0, 0, 0)   # Week 9 Monday 00:00 IST
WEEK_ORIGIN = datetime(2026, 8, 3, 0, 0, 0)   # Week 1 Monday 00:00 IST

CITY_MAP = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
}

CANONICAL_CITIES = {"Bengaluru", "Mumbai", "Gurugram", "Hyderabad"}


def to_ist(ts_str: str, source_system: str) -> datetime:
    """Parse timestamp and convert legacy_pos (UTC 'Z') to tz-naive IST (+05:30)."""
    if source_system == "legacy_pos":
        return datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%SZ") + timedelta(hours=5, minutes=30)
    return datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")


def assign_hour_band(hour: int) -> str:
    if hour == 0:
        return "00-01 (Night)"
    if hour == 1:
        return "01-02 (Night)"
    if hour == 2:
        return "02-03 (Night)"
    if hour == 3:
        return "03-04 (Night)"
    if hour < 11:
        return "06-11 (Morning)"
    if hour < 16:
        return "11-16 (Afternoon)"
    if hour < 21:
        return "16-21 (Evening)"
    return "21-24 (Late Eve)"


def clean_orders() -> tuple[list[dict], list[dict], dict]:
    CLEAN_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Load raw orders and dimension tables
    with open(RAW_DIR / "orders.csv", newline="", encoding="utf-8") as fh:
        orders_raw = list(csv.DictReader(fh))
    with open(RAW_DIR / "stores.csv", newline="", encoding="utf-8") as fh:
        stores = {r["store_id"]: r for r in csv.DictReader(fh)}
    with open(RAW_DIR / "customers.csv", newline="", encoding="utf-8") as fh:
        customers = {r["customer_id"]: r for r in csv.DictReader(fh)}
    with open(RAW_DIR / "riders.csv", newline="", encoding="utf-8") as fh:
        riders = {r["rider_id"]: r for r in csv.DictReader(fh)}
    with open(RAW_DIR / "experiment_assignment.csv", newline="", encoding="utf-8") as fh:
        exp = {r["customer_id"]: r for r in csv.DictReader(fh)}

    raw_rows = len(orders_raw)
    dq_log = []

    # --- Raw audit stats BEFORE mutating ---
    raw_utc_rows = 0
    utc_night_before = 0
    utc_night_after = 0
    non_canonical_city_rows = 0
    raw_city_set = set()
    exact_raw_tuples = set()
    exact_raw_dups = 0
    raw_test_rows = 0

    normalized = []
    for r in orders_raw:
        # Exact raw duplicate check (before any normalization)
        tup = tuple(r.values())
        if tup in exact_raw_tuples:
            exact_raw_dups += 1
        else:
            exact_raw_tuples.add(tup)

        src = r["source_system"]
        ts_raw = r["created_at"]
        is_test = r["is_test"] == "True" or r["customer_id"] == "C_TEST_QA"
        if is_test:
            raw_test_rows += 1

        # DQ-01: UTC -> IST conversion
        if src == "legacy_pos":
            assert ts_raw.endswith("Z"), f"Unexpected legacy_pos timestamp: {ts_raw}"
            raw_utc_rows += 1
            dt_utc = datetime.strptime(ts_raw, "%Y-%m-%dT%H:%M:%SZ")
            dt_ist = dt_utc + timedelta(hours=5, minutes=30)
            if r["status"] == "DELIVERED" and not is_test:
                if dt_utc.hour < 4:
                    utc_night_before += 1
                if dt_ist.hour < 4:
                    utc_night_after += 1
        else:
            assert not ts_raw.endswith("Z"), f"Unexpected app timestamp: {ts_raw}"
            dt_ist = datetime.strptime(ts_raw, "%Y-%m-%d %H:%M:%S")

        # DQ-02: City spelling normalization
        city_raw = r["city"]
        raw_city_set.add(city_raw)
        if city_raw not in CANONICAL_CITIES:
            non_canonical_city_rows += 1
        city_clean = CITY_MAP[city_raw.strip().lower()]

        normalized.append({
            "order_id": r["order_id"],
            "customer_id": r["customer_id"],
            "store_id": r["store_id"],
            "rider_id": r["rider_id"],
            "city": city_clean,
            "created_at_ist": dt_ist,
            "source_system": src,
            "status": r["status"],
            "gmv": float(r["gmv"]),
            "discount": float(r["discount"]),
            "delivery_fee": float(r["delivery_fee"]),
            "promo_code": r["promo_code"] if r["promo_code"] else "NONE",
            "promised_minutes": int(r["promised_minutes"]),
            "delivered_minutes": float(r["delivered_minutes"]) if r["delivered_minutes"] != "" else None,
            "is_test": is_test,
        })

    dq_log.append({
        "issue_id": "DQ-01",
        "issue": "Mixed UTC and IST timestamps",
        "column": "created_at / source_system",
        "rows_affected": raw_utc_rows,
        "fix": "Convert legacy_pos ('Z' UTC) timestamps by +05:30 to IST; keep app timestamps as IST",
        "rows_before": raw_rows,
        "rows_after": raw_rows,
        "notes": (
            f"All {raw_utc_rows:,} legacy_pos rows end in 'Z'. On delivered non-test legacy_pos rows, "
            f"orders in 00:00-04:00 shift from {utc_night_before:,} (wrong UTC) to {utc_night_after:,} (true IST)."
        ),
    })

    dq_log.append({
        "issue_id": "DQ-02",
        "issue": "Inconsistent city spellings & whitespace",
        "column": "city",
        "rows_affected": non_canonical_city_rows,
        "fix": "Trim whitespace, lowercase, map 13 variants (BLR, Bangalore, Bombay, Gurgaon, Hyd, etc.) to 4 canonical names",
        "rows_before": raw_rows,
        "rows_after": raw_rows,
        "notes": f"{len(raw_city_set)} unique raw spellings collapsed to 4 canonical cities ({non_canonical_city_rows:,} non-canonical rows fixed).",
    })

    # --- DQ-03: Deduplicate on order_id AFTER normalization (prefer 'app') ---
    normalized.sort(key=lambda x: (x["order_id"], 0 if x["source_system"] == "app" else 1))
    seen_ids = {}
    dedup = []
    dup_by_status = collections.Counter()
    dup_test_rows = 0
    dup_diff_content = 0

    for rec in normalized:
        oid = rec["order_id"]
        # Signature ignoring source_system confirms whether twins are truly identical
        sig = (
            rec["customer_id"], rec["store_id"], rec["rider_id"], rec["city"],
            rec["created_at_ist"], rec["status"], rec["gmv"], rec["discount"],
            rec["delivery_fee"], rec["promo_code"], rec["promised_minutes"],
            rec["delivered_minutes"], rec["is_test"],
        )
        if oid in seen_ids:
            if seen_ids[oid] != sig:
                dup_diff_content += 1
            dup_by_status[rec["status"]] += 1
            if rec["is_test"]:
                dup_test_rows += 1
            continue
        seen_ids[oid] = sig
        dedup.append(rec)

    assert dup_diff_content == 0, f"Unexpected differing duplicate order_ids: {dup_diff_content}"
    dup_rows_removed = raw_rows - len(dedup)
    cross_system_dups = dup_rows_removed - exact_raw_dups

    dq_log.append({
        "issue_id": "DQ-03",
        "issue": "Duplicate order rows (exact + cross-system/spelling)",
        "column": "order_id",
        "rows_affected": dup_rows_removed,
        "fix": "Deduplicate on order_id AFTER city & UTC->IST normalization (preferring source_system='app')",
        "rows_before": raw_rows,
        "rows_after": len(dedup),
        "notes": (
            f"{exact_raw_dups:,} exact raw duplicates + {cross_system_dups:,} cross-system/city-variant "
            f"duplicates = {dup_rows_removed:,} removed (0 content conflicts after normalization; "
            f"DELIVERED: {dup_by_status['DELIVERED']:,}, REFUNDED: {dup_by_status['REFUNDED']:,}, "
            f"CANCELLED: {dup_by_status['CANCELLED']:,}; incl. {dup_test_rows} test rows)."
        ),
    })

    # --- DQ-04: Remove QA / test orders ---
    before_test = len(dedup)
    no_test = []
    test_by_status = collections.Counter()
    for rec in dedup:
        if rec["is_test"]:
            test_by_status[rec["status"]] += 1
        else:
            no_test.append(rec)
    test_removed = before_test - len(no_test)

    dq_log.append({
        "issue_id": "DQ-04",
        "issue": "QA / test orders",
        "column": "is_test / customer_id",
        "rows_affected": test_removed,
        "fix": "Exclude rows where is_test == True or customer_id == 'C_TEST_QA'",
        "rows_before": before_test,
        "rows_after": len(no_test),
        "notes": (
            f"{raw_test_rows:,} raw test rows ({dup_test_rows} were duplicates). "
            f"After dedup, removed {test_removed:,} rows (DELIVERED: {test_by_status['DELIVERED']:,}, "
            f"CANCELLED: {test_by_status['CANCELLED']:,}; all had gmv=Rs.1.00)."
        ),
    })

    # --- DQ-05: Link REFUNDED negative rows ('-R') back to parent DELIVERED order ---
    refund_gmv_by_parent = collections.defaultdict(float)
    refund_cnt_by_parent = collections.defaultdict(int)
    non_ref = []
    refund_rows_linked = 0
    total_refund_gmv = 0.0

    for rec in no_test:
        if rec["status"] == "REFUNDED":
            assert rec["order_id"].endswith("-R"), f"Refund missing -R suffix: {rec['order_id']}"
            assert rec["gmv"] < 0, f"Refund GMV not negative: {rec['gmv']}"
            base_id = rec["order_id"][:-2]
            refund_gmv_by_parent[base_id] += -rec["gmv"]
            refund_cnt_by_parent[base_id] += 1
            refund_rows_linked += 1
            total_refund_gmv += -rec["gmv"]
        else:
            non_ref.append(rec)

    parent_status = {r["order_id"]: r["status"] for r in non_ref}
    for base_id in refund_gmv_by_parent:
        assert parent_status.get(base_id) == "DELIVERED", f"Refund parent invalid: {base_id}"

    dq_log.append({
        "issue_id": "DQ-05",
        "issue": "Refunds logged as separate negative GMV rows",
        "column": "order_id / status / gmv",
        "rows_affected": refund_rows_linked,
        "fix": "Strip '-R' suffix, sum positive refund_gmv, left-join onto parent DELIVERED order",
        "rows_before": len(no_test),
        "rows_after": len(non_ref),
        "notes": (
            f"{refund_rows_linked:,} unique REFUNDED rows (100% linked to DELIVERED orders; "
            f"total refunded GMV Rs.{total_refund_gmv:,.2f}). Logged +360 min after parent order, "
            f"so refund GMV is attributed to the parent order's IST hour/week."
        ),
    })

    # --- DQ-06: Exclude CANCELLED orders per delivered-only scope ---
    deliv = []
    cancelled_rows = 0
    for rec in non_ref:
        if rec["status"] == "CANCELLED":
            cancelled_rows += 1
            continue
        oid = rec["order_id"]
        st = stores[rec["store_id"]]
        cu = customers[rec["customer_id"]]
        ri = riders[rec["rider_id"]]
        ex = exp[rec["customer_id"]]

        # Referential integrity checks
        assert rec["city"] == st["city"] == cu["city"] == ri["city"], f"City mismatch on {oid}"
        assert rec["delivered_minutes"] is not None, f"Missing delivered_minutes on {oid}"
        assert rec["gmv"] > 0 and rec["discount"] <= rec["gmv"], f"Bad money cols on {oid}"

        dt = rec["created_at_ist"]
        ref_gmv = round(refund_gmv_by_parent.get(oid, 0.0), 2)
        hour = dt.hour
        deliv.append({
            "order_id": oid,
            "customer_id": rec["customer_id"],
            "store_id": rec["store_id"],
            "night_enabled": st["night_enabled"] == "True",
            "city": rec["city"],
            "experiment_group": ex["experiment_group"],
            "created_at_ist": dt.strftime("%Y-%m-%d %H:%M:%S"),
            "order_date_ist": dt.strftime("%Y-%m-%d"),
            "hour_ist": hour,
            "hour_band": assign_hour_band(hour),
            "is_night": hour < 4,
            "since_launch": dt >= LAUNCH_IST,
            "week_num": ((dt - WEEK_ORIGIN).days // 7) + 1,
            "gmv": rec["gmv"],
            "discount": rec["discount"],
            "delivery_fee": rec["delivery_fee"],
            "promo_code": rec["promo_code"],
            "refund_gmv": ref_gmv,
            "net_gmv": round(rec["gmv"] - ref_gmv, 2),
            "promised_minutes": rec["promised_minutes"],
            "delivered_minutes": rec["delivered_minutes"],
            "on_time": rec["delivered_minutes"] <= rec["promised_minutes"],
        })

    dq_log.append({
        "issue_id": "DQ-06",
        "issue": "Cancelled orders excluded per metric scope",
        "column": "status",
        "rows_affected": cancelled_rows,
        "fix": "Filter to status == 'DELIVERED' for all business KPIs",
        "rows_before": len(non_ref),
        "rows_after": len(deliv),
        "notes": f"{cancelled_rows:,} unique non-test CANCELLED orders (no delivered_minutes, no refunds attached).",
    })

    # Write cleaned orders (.csv.gz for compact size & zero extra deps)
    out_clean = CLEAN_DIR / "orders_clean.csv.gz"
    fieldnames = list(deliv[0].keys())
    with gzip.open(out_clean, "wt", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(deliv)

    # Write M1 data quality log CSV
    dq_fields = ["issue_id", "issue", "column", "rows_affected", "fix", "rows_before", "rows_after", "notes"]
    with open(OUT_DIR / "data_quality_log.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=dq_fields)
        w.writeheader()
        w.writerows(dq_log)

    dts = [r["created_at_ist"] for r in deliv]
    post = [r for r in deliv if r["since_launch"]]
    summary = {
        "raw_rows": raw_rows,
        "raw_utc_rows": raw_utc_rows,
        "raw_city_variants": len(raw_city_set),
        "non_canonical_city_rows": non_canonical_city_rows,
        "exact_raw_duplicates": exact_raw_dups,
        "cross_system_or_spelling_duplicates": cross_system_dups,
        "duplicate_rows_removed": dup_rows_removed,
        "dup_by_status": dict(dup_by_status),
        "dup_test_rows": dup_test_rows,
        "raw_test_rows": raw_test_rows,
        "test_rows_removed_after_dedup": test_removed,
        "refund_rows_linked": refund_rows_linked,
        "total_refund_gmv": round(total_refund_gmv, 2),
        "cancelled_rows_excluded": cancelled_rows,
        "clean_delivered_orders": len(deliv),
        "clean_delivered_pre_launch": len(deliv) - len(post),
        "clean_delivered_post_launch": len(post),
        "clean_delivered_post_night": sum(1 for r in post if r["is_night"]),
        "clean_delivered_post_day": sum(1 for r in post if not r["is_night"]),
        "utc_night_before_conversion_deliv": utc_night_before,
        "utc_night_after_conversion_deliv": utc_night_after,
        "date_min_ist": min(dts),
        "date_max_ist": max(dts),
        "clean_file_size_mb": round(out_clean.stat().st_size / (1024 * 1024), 2),
    }
    (OUT_DIR / "data_quality_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return deliv, dq_log, summary


if __name__ == "__main__":
    _, dq_log, summary = clean_orders()
    print("=== M1: DATA QUALITY LOG ===")
    for r in dq_log:
        print(f"  {r['issue_id']} | {r['issue']} | affected={r['rows_affected']:,} | {r['rows_before']:,} -> {r['rows_after']:,}")
    print("\n=== SUMMARY ===")
    for k, v in summary.items():
        print(f"  {k}: {v}")
