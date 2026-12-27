"""Standalone functions for each business metric (Q1-Q12) and the SRM check."""

from pathlib import Path
from datetime import date
import collections
import csv
import gzip
import json
import math

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"
OUT_DIR = ROOT / "outputs"


def load_clean_orders() -> list[dict]:
    rows = []
    with gzip.open(CLEAN_DIR / "orders_clean.csv.gz", "rt", newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append({
                "order_id": r["order_id"],
                "customer_id": r["customer_id"],
                "store_id": r["store_id"],
                "night_enabled": r["night_enabled"] == "True",
                "city": r["city"],
                "experiment_group": r["experiment_group"],
                "order_date_ist": r["order_date_ist"],
                "hour_ist": int(r["hour_ist"]),
                "is_night": r["is_night"] == "True",
                "since_launch": r["since_launch"] == "True",
                "week_num": int(r["week_num"]),
                "gmv": float(r["gmv"]),
                "discount": float(r["discount"]),
                "delivery_fee": float(r["delivery_fee"]),
                "refund_gmv": float(r["refund_gmv"]),
                "net_gmv": float(r["net_gmv"]),
                "on_time": r["on_time"] == "True",
            })
    return rows


def load_reference_data() -> dict:
    cost_sheet = json.loads((RAW_DIR / "cost_sheet.json").read_text(encoding="utf-8"))
    rider_by_hr = {
        int(r["hour"]): float(r["rider_cost_per_order"])
        for r in csv.DictReader(open(RAW_DIR / "cost_rider_by_hour.csv", encoding="utf-8"))
    }
    stores = list(csv.DictReader(open(RAW_DIR / "stores.csv", encoding="utf-8")))
    exp_map = {
        r["customer_id"]: r["experiment_group"]
        for r in csv.DictReader(open(RAW_DIR / "experiment_assignment.csv", encoding="utf-8"))
    }
    dq_summary = json.loads((OUT_DIR / "data_quality_summary.json").read_text(encoding="utf-8"))
    return {
        "cost_sheet": cost_sheet,
        "rider_by_hr": rider_by_hr,
        "night_stores": [s["store_id"] for s in stores if s["night_enabled"] == "True"],
        "exp_map": exp_map,
        "dq_summary": dq_summary,
    }


def _post_launch(orders: list[dict]) -> list[dict]:
    return [r for r in orders if r["since_launch"]]


def q01_delivered_orders(orders: list[dict]) -> int:
    return len(orders)


def q02_net_gmv_by_city(orders: list[dict]) -> list[tuple[str, float]]:
    totals = collections.defaultdict(float)
    for r in _post_launch(orders):
        totals[r["city"]] += r["gmv"] - r["refund_gmv"]
    return sorted(((c, round(v, 2)) for c, v in totals.items()), key=lambda x: -x[1])


def q03_night_order_share_pct(orders: list[dict]) -> float:
    post = _post_launch(orders)
    return round(sum(1 for r in post if r["is_night"]) / len(post) * 100.0, 2)


def q04_aov_night_vs_day(orders: list[dict]) -> dict:
    post = _post_launch(orders)
    n_gmv = [r["gmv"] for r in post if r["is_night"]]
    d_gmv = [r["gmv"] for r in post if not r["is_night"]]
    return {"night": round(sum(n_gmv) / len(n_gmv), 2), "day": round(sum(d_gmv) / len(d_gmv), 2)}


def q05_ontime_pct_night_vs_day(orders: list[dict]) -> dict:
    post = _post_launch(orders)
    n = [r["on_time"] for r in post if r["is_night"]]
    d = [r["on_time"] for r in post if not r["is_night"]]
    return {"night": round(sum(n) / len(n) * 100.0, 2), "day": round(sum(d) / len(d) * 100.0, 2)}


def q06_cm_per_order_night_vs_day(orders: list[dict], ref: dict) -> dict:
    cs = ref["cost_sheet"]
    gm_rate = float(cs["gross_margin_on_goods"])
    pkg = float(cs["packaging_cost_per_order"])
    sn_cost = float(cs["night_store_cost_per_store_per_night_inr"])
    rider_by_hr = ref["rider_by_hr"]

    # Full store x night calendar since launch (16 stores x 56 nights = 896)
    n_nights = (date(2026, 11, 22) - date(2026, 9, 28)).days + 1
    total_store_cost = len(ref["night_stores"]) * n_nights * sn_cost

    def _cm(rows: list[dict], fixed_cost: float) -> float:
        net_rev = sum(gm_rate * (r["gmv"] - r["discount"]) + r["delivery_fee"] for r in rows)
        var_cost = sum(rider_by_hr[r["hour_ist"]] + pkg for r in rows)
        return round((net_rev - var_cost - fixed_cost) / len(rows), 2)

    post = _post_launch(orders)
    night = [r for r in post if r["is_night"]]
    day = [r for r in post if not r["is_night"]]
    return {
        "night": _cm(night, total_store_cost),
        "day": _cm(day, 0.0),
        "total_store_cost": total_store_cost,
        "store_nights": len(ref["night_stores"]) * n_nights,
    }


def q07_worst_city_night_cm(orders: list[dict], ref: dict) -> tuple[str, float]:
    cs = ref["cost_sheet"]
    gm_rate = float(cs["gross_margin_on_goods"])
    pkg = float(cs["packaging_cost_per_order"])
    sn_cost = float(cs["night_store_cost_per_store_per_night_inr"])
    rider_by_hr = ref["rider_by_hr"]
    n_nights = (date(2026, 11, 22) - date(2026, 9, 28)).days + 1

    by_city = collections.defaultdict(list)
    for r in _post_launch(orders):
        if r["is_night"]:
            by_city[r["city"]].append(r)

    results = []
    for city, rows in by_city.items():
        net_rev = sum(gm_rate * (r["gmv"] - r["discount"]) + r["delivery_fee"] for r in rows)
        var_cost = sum(rider_by_hr[r["hour_ist"]] + pkg for r in rows)
        fixed = 4 * n_nights * sn_cost
        results.append((city, round((net_rev - var_cost - fixed) / len(rows), 2)))
    return min(results, key=lambda x: x[1])


def q08_night_repeat_rate_pct(orders: list[dict]) -> float:
    cnt = collections.Counter(r["customer_id"] for r in _post_launch(orders) if r["is_night"])
    return round(sum(1 for v in cnt.values() if v >= 2) / len(cnt) * 100.0, 2)


def q09_refund_rate_pct_night_vs_day(orders: list[dict]) -> dict:
    post = _post_launch(orders)
    night = [r for r in post if r["is_night"]]
    day = [r for r in post if not r["is_night"]]
    return {
        "night": round(sum(r["refund_gmv"] for r in night) / sum(r["gmv"] for r in night) * 100.0, 2),
        "day": round(sum(r["refund_gmv"] for r in day) / sum(r["gmv"] for r in day) * 100.0, 2),
    }


def q10_duplicate_rows_removed(ref: dict) -> int:
    return int(ref["dq_summary"]["duplicate_rows_removed"])


def q11_raw_utc_rows(ref: dict) -> int:
    return int(ref["dq_summary"]["raw_utc_rows"])


def q12_experiment_lift(orders: list[dict], ref: dict) -> dict:
    exp_map = ref["exp_map"]
    n_free = sum(1 for g in exp_map.values() if g == "free_delivery")
    n_ctrl = sum(1 for g in exp_map.values() if g == "control")
    o_free = sum(1 for r in _post_launch(orders) if r["is_night"] and r["experiment_group"] == "free_delivery")
    o_ctrl = sum(1 for r in _post_launch(orders) if r["is_night"] and r["experiment_group"] == "control")
    r_free, r_ctrl = o_free / n_free, o_ctrl / n_ctrl
    return {
        "free_delivery": round(r_free, 4),
        "control": round(r_ctrl, 4),
        "lift_pct": round((r_free / r_ctrl - 1.0) * 100.0, 2),
        "n_free": n_free,
        "n_ctrl": n_ctrl,
    }


def srm_chi_square(n_free: int, n_ctrl: int) -> dict:
    exp = (n_free + n_ctrl) / 2.0
    chi2 = ((n_free - exp) ** 2 + (n_ctrl - exp) ** 2) / exp
    p_val = math.erfc(math.sqrt(chi2 / 2.0))
    return {"chi2": round(chi2, 4), "df": 1, "p_value": round(p_val, 4), "balanced": bool(p_val >= 0.05)}


if __name__ == "__main__":
    orders = load_clean_orders()
    ref = load_reference_data()
    print("Q01:", q01_delivered_orders(orders))
    print("Q02:", q02_net_gmv_by_city(orders))
    print("Q03:", q03_night_order_share_pct(orders))
    print("Q04:", q04_aov_night_vs_day(orders))
    print("Q05:", q05_ontime_pct_night_vs_day(orders))
    print("Q06:", q06_cm_per_order_night_vs_day(orders, ref))
    print("Q07:", q07_worst_city_night_cm(orders, ref))
    print("Q08:", q08_night_repeat_rate_pct(orders))
    print("Q09:", q09_refund_rate_pct_night_vs_day(orders))
    print("Q10:", q10_duplicate_rows_removed(ref))
    print("Q11:", q11_raw_utc_rows(ref))
    q12 = q12_experiment_lift(orders, ref)
    print("Q12:", q12)
    print("SRM chi2:", srm_chi_square(q12["n_free"], q12["n_ctrl"]))
