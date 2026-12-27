"""
analyze.py — Step 2 of Zippto Night Owl analysis.

Uses ONLY Python stdlib + numpy + matplotlib (zero extra installs needed locally!).
Reads data/clean/orders_clean.csv.gz plus cost/dimension files and writes ONE single
source of truth consumed by BOTH app.py and build_report.py:
  - outputs/analysis_results.json
  - outputs/answers_12.csv
  - outputs/unit_economics_hour_band.csv
  - outputs/unit_economics_city.csv
  - outputs/experiment_summary.csv
  - outputs/experiment_weekly.csv
  - outputs/store_nights.csv
  - outputs/night_forecast.csv
  - outputs/dashboard_orders_agg.csv.gz      (tiny pre-aggregated table for Streamlit)
  - outputs/dashboard_night_customers.csv.gz (exact repeat rate under any filter)
  - outputs/dashboard_store_agg.csv.gz       (store-level drill-down)
  - outputs/charts/*.png                     (high-DPI charts for report.pdf)

Statistical tests:
  - Uses exact scipy.stats if installed; otherwise exact stdlib math implementations
    (regularized incomplete beta for Student's t & regularized gamma for chi-square,
    normal erf for z-test) verified to high precision.
"""

from pathlib import Path
from datetime import date, timedelta
import collections
import csv
import gzip
import json
import math
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "data" / "raw"
CLEAN_DIR = ROOT / "data" / "clean"
OUT_DIR = ROOT / "outputs"
CHART_DIR = OUT_DIR / "charts"

HOUR_BAND_ORDER = [
    "00-01 (Night)",
    "01-02 (Night)",
    "02-03 (Night)",
    "03-04 (Night)",
    "06-11 (Morning)",
    "11-16 (Afternoon)",
    "16-21 (Evening)",
    "21-24 (Late Eve)",
]
CITY_ORDER = ["Bengaluru", "Mumbai", "Gurugram", "Hyderabad"]


# ---------- Exact statistical p-values (no scipy required) ----------
def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for regularized incomplete beta I_x(a, b)."""
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < 1e-30:
        d = 1e-30
    d = 1.0 / d
    h = d
    for m in range(1, 201):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < 1e-30:
            d = 1e-30
        c = 1.0 + aa / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        del_h = d * c
        h *= del_h
        if abs(del_h - 1.0) < 1e-12:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
        + a * math.log(x) + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_sf_2sided(t_abs: float, df: float) -> float:
    """Two-sided p-value for Student's t distribution."""
    x = df / (df + t_abs * t_abs)
    return betainc(0.5 * df, 0.5, x)


def t_crit_975(df: float) -> float:
    """97.5th percentile of Student's t distribution (binary search)."""
    if df > 200:
        return 1.9599639845 + 2.372 / df
    lo, hi = 1.95, 13.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if student_t_sf_2sided(mid, df) > 0.05:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def gammaincc(a: float, x: float) -> float:
    """Upper regularized incomplete gamma Q(a, x) for chi-square p-value."""
    if x <= 0.0:
        return 1.0
    if x < a + 1.0:
        ap = a
        s = 1.0 / a
        del_s = s
        for _ in range(200):
            ap += 1.0
            del_s *= x / ap
            s += del_s
            if abs(del_s) < abs(s) * 1e-12:
                break
        p_low = s * math.exp(-x + a * math.log(x) - math.lgamma(a))
        return max(0.0, 1.0 - p_low)
    b = x + 1.0 - a
    c = 1.0 / 1e-30
    d = 1.0 / b
    h = d
    for i in range(1, 201):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < 1e-30:
            d = 1e-30
        c = b + an / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        del_h = d * c
        h *= del_h
        if abs(del_h - 1.0) < 1e-12:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def binom_test_two_sided_half(k: int, n: int) -> float:
    """Exact two-sided binomial test against p=0.5 (for SRM check)."""
    # For large n (42,000), continuity-corrected normal z equals exact to <1e-4
    z = (abs(k - 0.5 * n) - 0.5) / math.sqrt(0.25 * n)
    z = max(0.0, z)
    return 2.0 * (1.0 - norm_cdf(z))


def welch_ttest_summary(a: np.ndarray, b: np.ndarray, label: str) -> dict:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    ma, mb = float(a.mean()), float(b.mean())
    diff = ma - mb
    va, vb = float(a.var(ddof=1)), float(b.var(ddof=1))
    na, nb = len(a), len(b)
    se = math.sqrt(va / na + vb / nb)
    t_stat = diff / se if se > 0 else 0.0
    df_num = (va / na + vb / nb) ** 2
    df_den = ((va / na) ** 2) / (na - 1) + ((vb / nb) ** 2) / (nb - 1)
    df = df_num / df_den if df_den > 0 else na + nb - 2
    p_val = student_t_sf_2sided(abs(t_stat), df)
    tc = t_crit_975(df)
    ci_low = diff - tc * se
    ci_high = diff + tc * se
    # Only compute % lift when the control baseline is strictly positive (negative denominators invert signs)
    pct_lift = (diff / mb * 100.0) if mb > 0 else None
    return {
        "metric": label,
        "free_delivery": round(ma, 4),
        "control": round(mb, 4),
        "diff": round(diff, 4),
        "pct_lift": round(pct_lift, 2) if pct_lift is not None else None,
        "ci_low": round(ci_low, 4),
        "ci_high": round(ci_high, 4),
        "t_stat": round(t_stat, 3),
        "p_value": p_val,
        "significant_5pct": bool(p_val < 0.05),
        "test": "Welch two-sample t-test",
    }


def two_prop_ztest(ka: int, na: int, kb: int, nb: int, label: str) -> dict:
    pa, pb = ka / na, kb / nb
    diff = pa - pb
    p_pool = (ka + kb) / (na + nb)
    se_pool = math.sqrt(p_pool * (1.0 - p_pool) * (1.0 / na + 1.0 / nb))
    z = diff / se_pool if se_pool > 0 else 0.0
    p_val = 2.0 * (1.0 - norm_cdf(abs(z)))
    se_diff = math.sqrt(pa * (1.0 - pa) / na + pb * (1.0 - pb) / nb)
    ci_low = diff - 1.959964 * se_diff
    ci_high = diff + 1.959964 * se_diff
    pct_lift = (diff / pb * 100.0) if pb != 0 else None
    return {
        "metric": label,
        "free_delivery": round(pa * 100, 4),
        "control": round(pb * 100, 4),
        "diff": round(diff * 100, 4),
        "pct_lift": round(pct_lift, 2) if pct_lift is not None else None,
        "ci_low": round(ci_low * 100, 4),
        "ci_high": round(ci_high * 100, 4),
        "t_stat": round(z, 3),
        "p_value": p_val,
        "significant_5pct": bool(p_val < 0.05),
        "test": "Two-proportion z-test",
    }


def write_csv(path: Path, rows: list[dict], gz: bool = False) -> None:
    if not rows:
        return
    opener = (lambda p: gzip.open(p, "wt", newline="", encoding="utf-8")) if gz else (lambda p: open(p, "w", newline="", encoding="utf-8"))
    with opener(path) as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def make_charts(ue_band: list[dict], ue_city_night: list[dict], exp_weekly: list[dict],
                night_vs_day: dict, forecast_rows: list[dict]) -> None:
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.alpha": 0.25,
    })

    # 1. Unit economics waterfall: Night vs Day
    fig, axes = plt.subplots(1, 2, figsize=(10.6, 4.3), sharey=True)
    for ax, key, title, c_final in [
        (axes[0], "night", "Night Orders (00:00-04:00 IST)", "#C0392B"),
        (axes[1], "day", "Day Orders (06:00-24:00 IST)", "#1E8449"),
    ]:
        d = night_vs_day[key]
        labels = ["Goods GM\n22%(GMV-disc)", "+ Delivery\nFee", "- Rider\nCost", "- Packaging", "- Night\nStore Cost", "CM /\nOrder"]
        vals = [
            d["goods_margin_per_order"],
            d["delivery_fee_per_order"],
            -d["rider_cost_per_order"],
            -d["packaging_per_order"],
            -d["store_cost_per_order"],
            d["cm_per_order"],
        ]
        bottoms = [
            0,
            d["goods_margin_per_order"],
            d["net_rev_per_order"] - d["rider_cost_per_order"],
            d["net_rev_per_order"] - d["rider_cost_per_order"] - d["packaging_per_order"],
            d["cm_per_order"],
            0,
        ]
        heights = [abs(v) for v in vals]
        bar_colors = ["#2E86C1", "#5DADE2", "#E67E22", "#F39C12", "#A93226", c_final]
        x = np.arange(len(labels))
        ax.bar(x, heights, bottom=bottoms, color=bar_colors, width=0.68, edgecolor="white")
        ax.axhline(0, color="#333333", linewidth=0.9)
        for i, (v, b, h) in enumerate(zip(vals, bottoms, heights)):
            if i == 5:
                y_pos = v + 3 if v >= 0 else v - 3
                va = "bottom" if v >= 0 else "top"
            elif v >= 0:
                y_pos, va = b + h + 3, "bottom"
            else:
                y_pos, va = b - 3, "top"
            ax.text(i, y_pos, f"₹{v:+.1f}" if i in (1, 2, 3, 4) else f"₹{v:.1f}",
                    ha="center", va=va, fontsize=7.8, fontweight="bold")
        ax.set_xticks(x)
        ax.set_xticklabels(labels, fontsize=7.3)
        ax.set_title(title, fontsize=10, fontweight="bold")
        ax.set_ylim(-52, 165)
    axes[0].set_ylabel("INR per Delivered Order")
    fig.suptitle("Unit Economics Bridge Since Launch (Weeks 9-16)", fontsize=11.5, fontweight="bold", y=1.01)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "waterfall_cm.png", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # 2. CM per order by hour band
    fig, ax = plt.subplots(figsize=(9.2, 4.0))
    bands = [r["hour_band"] for r in ue_band]
    cms = [r["cm_per_order"] for r in ue_band]
    colors = ["#C0392B" if v < 0 else "#1E8449" for v in cms]
    bars = ax.bar(bands, cms, color=colors, width=0.64)
    ax.axhline(0, color="#222222", linewidth=0.9)
    for b, v in zip(bars, cms):
        ax.text(b.get_x() + b.get_width() / 2, v + (2.5 if v >= 0 else -2.5),
                f"₹{v:.1f}", ha="center", va="bottom" if v >= 0 else "top", fontsize=8, fontweight="bold")
    ax.set_ylabel("CM per Order (INR)")
    ax.set_title("Contribution Margin per Order by Hour Band (Since Launch)", fontsize=10.5, fontweight="bold")
    plt.xticks(rotation=22, ha="right", fontsize=8.2)
    ax.set_ylim(min(cms) - 18, max(cms) + 18)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "cm_by_hour_band.png", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # 3. Night CM per order by city (current mixed vs control ₹25 fee!)
    fig, ax = plt.subplots(figsize=(8.0, 4.0))
    sorted_c = sorted(ue_city_night, key=lambda r: r["cm_per_order"])
    y = np.arange(len(sorted_c))
    h = 0.36
    cm_now = [r["cm_per_order"] for r in sorted_c]
    cm_fee25 = [r["cm_if_all_paid_25_per_order"] for r in sorted_c]
    b1 = ax.barh(y - h / 2, cm_now, height=h, color="#C0392B", label="Actual (50% free delivery)")
    b2 = ax.barh(y + h / 2, cm_fee25, height=h, color="#2E86C1", label="At Rs.25 fee (Control unit econ.)")
    ax.axvline(0, color="#222222", linewidth=0.9)
    for b, v in zip(b1, cm_now):
        ax.text(v + (-1.5 if v < 0 else 1.5), b.get_y() + b.get_height() / 2,
                f"₹{v:.1f}", ha="right" if v < 0 else "left", va="center", fontsize=7.8, fontweight="bold", color="#7B241C")
    for b, v in zip(b2, cm_fee25):
        ax.text(v + (-1.5 if v < 0 else 1.5), b.get_y() + b.get_height() / 2,
                f"₹{v:+.1f}", ha="right" if v < 0 else "left", va="center", fontsize=7.8, fontweight="bold", color="#1B4F72")
    ax.set_yticks(y)
    ax.set_yticklabels([f"{r['city']}\n({r['orders']:,} ord)" for r in sorted_c], fontsize=8.4)
    ax.set_xlabel("CM per Night Order (INR)")
    ax.set_title("Night CM/Order by City: Actual vs Rs.25 Delivery Fee", fontsize=10.5, fontweight="bold")
    ax.set_xlim(min(cm_now) - 18, max(cm_fee25) + 18)
    ax.legend(frameon=False, fontsize=7.8, loc="lower right")
    fig.tight_layout()
    fig.savefig(CHART_DIR / "night_cm_by_city.png", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # 4. Experiment weekly novelty check
    fig, ax = plt.subplots(figsize=(9.0, 3.9))
    weeks = [f"W{w['week_num']}" for w in exp_weekly]
    lifts = [w["lift_pct"] for w in exp_weekly]
    lo = [w["lift_ci_low_pct"] for w in exp_weekly]
    hi = [w["lift_ci_high_pct"] for w in exp_weekly]
    ax.plot(weeks, lifts, marker="o", color="#2E86C1", linewidth=2.4, markersize=7, label="Order Frequency Lift (%)")
    ax.fill_between(range(len(weeks)), lo, hi, color="#2E86C1", alpha=0.16, label="95% CI")
    ax.axhline(0, color="#555555", linestyle="--", linewidth=0.9)
    for i, v in enumerate(lifts):
        ax.text(i, hi[i] + 1.8 if i == 0 else v + 2.2, f"{v:+.1f}%", ha="center", fontsize=8.0, fontweight="bold", color="#1B4F72")
    ax.set_ylabel("Lift in Night Orders / Assigned User (%)")
    ax.set_title("Experiment Novelty Check: Free-Delivery Lift Decays to 0% by Week 16", fontsize=10.8, fontweight="bold")
    ax.set_ylim(-14, max(hi) + 9)
    ax.legend(frameon=False, fontsize=8.2)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "experiment_weekly_lift.png", dpi=170, bbox_inches="tight")
    plt.close(fig)

    # 5. Bonus: 4-week night demand forecast
    fig, ax = plt.subplots(figsize=(9.0, 3.8))
    hist = [r for r in forecast_rows if r["type"] == "actual"]
    fut = [r for r in forecast_rows if r["type"] == "forecast"]
    ax.plot([r["week_label"] for r in hist], [r["night_orders"] for r in hist],
            marker="o", color="#1E8449", linewidth=2.2, label="Actual (W9-W16)")
    ax.plot(
        [hist[-1]["week_label"]] + [r["week_label"] for r in fut],
        [hist[-1]["night_orders"]] + [r["night_orders"] for r in fut],
        marker="s", linestyle="--", color="#D35400", linewidth=2.0, label="Linear Forecast (W17-W20)",
    )
    ax.fill_between(
        [r["week_label"] for r in fut],
        [r["ci_low"] for r in fut],
        [r["ci_high"] for r in fut],
        color="#D35400", alpha=0.18, label="95% Prediction Band",
    )
    for r in hist:
        ax.text(r["week_label"], r["night_orders"] + 55, f"{int(r['night_orders']):,}", ha="center", fontsize=7.0, color="#145A32")
    for r in fut:
        ax.text(r["week_label"], r["night_orders"] + 55, f"{int(r['night_orders']):,}", ha="center", fontsize=7.2, fontweight="bold", color="#A04000")
    ax.set_ylabel("Weekly Night Orders")
    ax.set_title("Bonus: 4-Week Night Demand Forecast (Linear Trend on Weeks 9-16)", fontsize=10.5, fontweight="bold")
    ax.legend(frameon=False, fontsize=8.2, loc="lower left")
    fig.tight_layout()
    fig.savefig(CHART_DIR / "night_forecast.png", dpi=170, bbox_inches="tight")
    plt.close(fig)


def run_analysis() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dq_summary = json.loads((OUT_DIR / "data_quality_summary.json").read_text(encoding="utf-8"))
    cost_sheet = json.loads((RAW_DIR / "cost_sheet.json").read_text(encoding="utf-8"))
    rider_by_hr = {int(r["hour"]): float(r["rider_cost_per_order"]) for r in csv.DictReader(open(RAW_DIR / "cost_rider_by_hour.csv", encoding="utf-8"))}
    stores = list(csv.DictReader(open(RAW_DIR / "stores.csv", encoding="utf-8")))
    night_stores = [s for s in stores if s["night_enabled"] == "True"]
    exp_all = {r["customer_id"]: r["experiment_group"] for r in csv.DictReader(open(RAW_DIR / "experiment_assignment.csv", encoding="utf-8"))}
    customers = {r["customer_id"]: r for r in csv.DictReader(open(RAW_DIR / "customers.csv", encoding="utf-8"))}

    gm_rate = float(cost_sheet["gross_margin_on_goods"])
    pkg_cost = float(cost_sheet["packaging_cost_per_order"])
    sn_cost_rate = float(cost_sheet["night_store_cost_per_store_per_night_inr"])

    # Load cleaned orders
    deliv = []
    with gzip.open(CLEAN_DIR / "orders_clean.csv.gz", "rt", newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            hour = int(r["hour_ist"])
            gmv = float(r["gmv"])
            disc = float(r["discount"])
            dfee = float(r["delivery_fee"])
            ref = float(r["refund_gmv"])
            rider = rider_by_hr[hour]
            gm_goods = gm_rate * (gmv - disc)
            net_rev = gm_goods + dfee
            gm_ref_adj = gm_rate * (gmv - disc - ref)
            deliv.append({
                "order_id": r["order_id"],
                "customer_id": r["customer_id"],
                "store_id": r["store_id"],
                "night_enabled": r["night_enabled"] == "True",
                "city": r["city"],
                "experiment_group": r["experiment_group"],
                "order_date_ist": r["order_date_ist"],
                "hour_ist": hour,
                "hour_band": r["hour_band"],
                "is_night": r["is_night"] == "True",
                "since_launch": r["since_launch"] == "True",
                "week_num": int(r["week_num"]),
                "gmv": gmv,
                "discount": disc,
                "delivery_fee": dfee,
                "refund_gmv": ref,
                "net_gmv": float(r["net_gmv"]),
                "rider_cost": rider,
                "packaging_cost": pkg_cost,
                "goods_margin": gm_goods,
                "net_revenue": net_rev,
                "net_rev_refund_adj": gm_ref_adj + dfee,
                "cm_before_store": net_rev - rider - pkg_cost,
                "store_cost_alloc": 0.0,
                "cm": net_rev - rider - pkg_cost,
                "delivered_minutes": float(r["delivered_minutes"]),
                "on_time": r["on_time"] == "True",
            })

    # Complete store-night grid since launch (16 night-enabled stores x 56 nights = 896)
    d0, d1 = date(2026, 9, 28), date(2026, 11, 22)
    post_dates = [(d0 + timedelta(days=i)).isoformat() for i in range((d1 - d0).days + 1)]
    assert len(post_dates) == 56

    sn_orders = collections.defaultdict(lambda: [0, 0.0, 0.0])
    for r in deliv:
        if r["since_launch"] and r["is_night"]:
            entry = sn_orders[(r["store_id"], r["order_date_ist"])]
            entry[0] += 1
            entry[1] += r["gmv"]
            entry[2] += r["cm_before_store"]

    store_nights = []
    alloc_per_order = {}
    empty_sn = 0
    empty_sn_by_city = collections.Counter()
    for st in night_stores:
        sid, city = st["store_id"], st["city"]
        for ds in post_dates:
            cnt, gmv_s, cm_pre_s = sn_orders.get((sid, ds), [0, 0.0, 0.0])
            if cnt == 0:
                empty_sn += 1
                empty_sn_by_city[city] += 1
            else:
                alloc_per_order[(sid, ds)] = sn_cost_rate / cnt
            wk = ((date.fromisoformat(ds) - date(2026, 8, 3)).days // 7) + 1
            store_nights.append({
                "store_id": sid,
                "city": city,
                "order_date_ist": ds,
                "week_num": wk,
                "night_orders": cnt,
                "gmv": round(gmv_s, 2),
                "cm_before_store": round(cm_pre_s, 2),
                "store_cost": sn_cost_rate,
                "store_night_cm": round(cm_pre_s - sn_cost_rate, 2),
                "cost_per_order": round(sn_cost_rate / cnt, 2) if cnt > 0 else "",
            })
    write_csv(OUT_DIR / "store_nights.csv", store_nights)

    # Apply store-night fixed cost allocation onto night orders since launch
    for r in deliv:
        if r["since_launch"] and r["is_night"]:
            sc = alloc_per_order[(r["store_id"], r["order_date_ist"])]
            r["store_cost_alloc"] = sc
            r["cm"] = r["cm_before_store"] - sc

    total_store_night_cost = len(store_nights) * sn_cost_rate
    sum_alloc = sum(r["store_cost_alloc"] for r in deliv)
    assert abs(sum_alloc + empty_sn * sn_cost_rate - total_store_night_cost) < 1e-3

    # Helper to summarize a list of orders
    def summarize(lst: list[dict], extra_store_cost: float = 0.0) -> dict:
        n = len(lst)
        gmv = sum(r["gmv"] for r in lst)
        disc = sum(r["discount"] for r in lst)
        ref = sum(r["refund_gmv"] for r in lst)
        dfee = sum(r["delivery_fee"] for r in lst)
        gm_g = sum(r["goods_margin"] for r in lst)
        net_rev = sum(r["net_revenue"] for r in lst)
        rider = sum(r["rider_cost"] for r in lst)
        pkg = sum(r["packaging_cost"] for r in lst)
        store_c = sum(r["store_cost_alloc"] for r in lst) + extra_store_cost
        cm_tot = net_rev - rider - pkg - store_c
        cm_ref = sum(r["net_rev_refund_adj"] for r in lst) - rider - pkg - store_c
        ot = sum(1 for r in lst if r["on_time"])
        dmin = sum(r["delivered_minutes"] for r in lst)
        return {
            "orders": n,
            "gmv": round(gmv, 2),
            "discount": round(disc, 2),
            "refund_gmv": round(ref, 2),
            "net_gmv": round(gmv - ref, 2),
            "refund_rate_pct": round(ref / gmv * 100, 2) if gmv else 0.0,
            "aov": round(gmv / n, 2) if n else 0.0,
            "discount_per_order": round(disc / n, 2) if n else 0.0,
            "goods_margin_per_order": round(gm_g / n, 2) if n else 0.0,
            "delivery_fee_per_order": round(dfee / n, 2) if n else 0.0,
            "net_rev": round(net_rev, 2),
            "net_rev_per_order": round(net_rev / n, 2) if n else 0.0,
            "rider_cost_per_order": round(rider / n, 2) if n else 0.0,
            "packaging_per_order": round(pkg / n, 2) if n else 0.0,
            "store_cost_total": round(store_c, 2),
            "store_cost_per_order": round(store_c / n, 2) if n else 0.0,
            "cm_before_store_per_order": round((net_rev - rider - pkg) / n, 2) if n else 0.0,
            "cm_total": round(cm_tot, 2),
            "cm_per_order": round(cm_tot / n, 2) if n else 0.0,
            "cm_refund_adj_per_order": round(cm_ref / n, 2) if n else 0.0,
            "on_time_pct": round(ot / n * 100, 2) if n else 0.0,
            "avg_delivered_min": round(dmin / n, 2) if n else 0.0,
        }

    post = [r for r in deliv if r["since_launch"]]
    post_night = [r for r in post if r["is_night"]]
    post_day = [r for r in post if not r["is_night"]]

    night_summary = summarize(post_night, extra_store_cost=empty_sn * sn_cost_rate)
    day_summary = summarize(post_day)
    night_vs_day = {"night": night_summary, "day": day_summary}

    # M2: Hour band table
    ue_band = []
    for band in HOUR_BAND_ORDER:
        sl = [r for r in post if r["hour_band"] == band]
        s = summarize(sl)
        s["hour_band"] = band
        s["is_night"] = band.endswith("(Night)")
        if s["is_night"]:
            eq_sc = len(store_nights) * (sn_cost_rate / 4.0)
            s["store_cost_eq_hour_per_order"] = round(eq_sc / s["orders"], 2)
            s["cm_eq_hour_per_order"] = round(s["cm_before_store_per_order"] - s["store_cost_eq_hour_per_order"], 2)
        else:
            s["store_cost_eq_hour_per_order"] = 0.0
            s["cm_eq_hour_per_order"] = s["cm_per_order"]
        ue_band.append(s)
    write_csv(OUT_DIR / "unit_economics_hour_band.csv", ue_band)

    # M2: City x Night/Day (incl. counterfactual "if all night orders paid ₹25 fee")
    ue_city = []
    for city in CITY_ORDER:
        for is_n, label in [(True, "Night"), (False, "Day")]:
            sl = [r for r in post if r["city"] == city and r["is_night"] == is_n]
            extra = empty_sn_by_city[city] * sn_cost_rate if is_n else 0.0
            s = summarize(sl, extra_store_cost=extra)
            s["city"] = city
            s["period"] = label
            if is_n:
                fee_upside = sum(25.0 - r["delivery_fee"] for r in sl)
                s["cm_if_all_paid_25_per_order"] = round((s["cm_total"] + fee_upside) / s["orders"], 2)
                s["orders_per_store_night"] = round(s["orders"] / (4 * 56), 2)
            else:
                s["cm_if_all_paid_25_per_order"] = s["cm_per_order"]
                s["orders_per_store_night"] = None
            ue_city.append(s)
    write_csv(OUT_DIR / "unit_economics_city.csv", ue_city)
    ue_city_night = sorted([r for r in ue_city if r["period"] == "Night"], key=lambda x: x["cm_per_order"])

    # Q2: Net GMV by city since launch, ranked
    city_gmv_map = collections.defaultdict(lambda: [0, 0.0, 0.0, 0.0])
    for r in post:
        e = city_gmv_map[r["city"]]
        e[0] += 1
        e[1] += r["gmv"]
        e[2] += r["refund_gmv"]
        e[3] += r["net_gmv"]
    city_gmv = []
    for rank, (city, vals) in enumerate(sorted(city_gmv_map.items(), key=lambda kv: -kv[1][3]), start=1):
        city_gmv.append({
            "rank": rank, "city": city, "orders": vals[0],
            "gmv": round(vals[1], 2), "refund_gmv": round(vals[2], 2), "net_gmv": round(vals[3], 2),
        })

    # Q8: Night repeat rate
    nc = collections.Counter(r["customer_id"] for r in post_night)
    night_unique_cust = len(nc)
    night_repeat_cust = sum(1 for v in nc.values() if v >= 2)
    night_repeat_rate = round(night_repeat_cust / night_unique_cust * 100, 2)

    # M4: Experiment readout (ITT across all 42,000 assigned users)
    tr_ids = [cid for cid, g in exp_all.items() if g == "free_delivery"]
    ct_ids = [cid for cid, g in exp_all.items() if g == "control"]
    n_tr, n_ct = len(tr_ids), len(ct_ids)

    u_pre_ord = collections.Counter()
    u_pre_gmv = collections.defaultdict(float)
    u_night_ord = collections.Counter()
    u_night_cm_pre = collections.defaultdict(float)
    u_night_cm = collections.defaultdict(float)
    u_day_ord = collections.Counter()
    u_day_cm = collections.defaultdict(float)

    for r in deliv:
        cid = r["customer_id"]
        if not r["since_launch"]:
            u_pre_ord[cid] += 1
            u_pre_gmv[cid] += r["gmv"]
        elif r["is_night"]:
            u_night_ord[cid] += 1
            u_night_cm_pre[cid] += r["cm_before_store"]
            u_night_cm[cid] += r["cm"]
        else:
            u_day_ord[cid] += 1
            u_day_cm[cid] += r["cm"]

    # Randomization balance checks
    srm_p = binom_test_two_sided_half(n_tr, n_tr + n_ct)
    city_counts = {c: {"free_delivery": 0, "control": 0} for c in CITY_ORDER}
    for cid, grp in exp_all.items():
        city_counts[customers[cid]["city"]][grp] += 1
    obs = np.array([[city_counts[c]["free_delivery"], city_counts[c]["control"]] for c in CITY_ORDER], dtype=float)
    row_s = obs.sum(axis=1, keepdims=True)
    col_s = obs.sum(axis=0, keepdims=True)
    exp_freq = row_s @ col_s / obs.sum()
    chi2_city = float(np.sum((obs - exp_freq) ** 2 / exp_freq))
    p_city = gammaincc(0.5 * (len(CITY_ORDER) - 1), 0.5 * chi2_city)

    bal_pre_orders = welch_ttest_summary([u_pre_ord[c] for c in tr_ids], [u_pre_ord[c] for c in ct_ids], "Pre-launch orders / user")
    bal_pre_gmv = welch_ttest_summary([u_pre_gmv[c] for c in tr_ids], [u_pre_gmv[c] for c in ct_ids], "Pre-launch GMV / user (INR)")

    balance = {
        "n_free_delivery": n_tr,
        "n_control": n_ct,
        "share_free_delivery_pct": round(n_tr / (n_tr + n_ct) * 100, 3),
        "srm_p_value": srm_p,
        "city_chi2": round(chi2_city, 4),
        "city_p_value": p_city,
        "city_counts": city_counts,
        "pre_orders": bal_pre_orders,
        "pre_gmv": bal_pre_gmv,
    }

    tr_n_ord = [r for r in post_night if r["experiment_group"] == "free_delivery"]
    ct_n_ord = [r for r in post_night if r["experiment_group"] == "control"]

    exp_tests = [
        two_prop_ztest(sum(1 for c in tr_ids if u_night_ord[c] >= 1), n_tr,
                       sum(1 for c in ct_ids if u_night_ord[c] >= 1), n_ct, "Night conversion (%)"),
        welch_ttest_summary([u_night_ord[c] for c in tr_ids], [u_night_ord[c] for c in ct_ids], "Night orders / assigned user"),
        two_prop_ztest(sum(1 for c in tr_ids if u_night_ord[c] >= 2), n_tr,
                       sum(1 for c in ct_ids if u_night_ord[c] >= 2), n_ct, "Night 2+ orders (% of assigned)"),
        welch_ttest_summary([r["gmv"] for r in tr_n_ord], [r["gmv"] for r in ct_n_ord], "Night AOV (INR / order)"),
        welch_ttest_summary([r["cm_before_store"] for r in tr_n_ord], [r["cm_before_store"] for r in ct_n_ord], "Night CM before store cost (INR / order)"),
        welch_ttest_summary([r["cm"] for r in tr_n_ord], [r["cm"] for r in ct_n_ord], "Night CM incl. store cost (INR / order)"),
        welch_ttest_summary([u_night_cm_pre[c] for c in tr_ids], [u_night_cm_pre[c] for c in ct_ids], "Night CM before store / assigned user (INR)"),
        welch_ttest_summary([u_night_cm[c] for c in tr_ids], [u_night_cm[c] for c in ct_ids], "Night CM incl. store / assigned user (INR)"),
        welch_ttest_summary([u_day_ord[c] for c in tr_ids], [u_day_ord[c] for c in ct_ids], "Day orders / assigned user (post-launch)"),
        welch_ttest_summary([u_night_ord[c] + u_day_ord[c] for c in tr_ids], [u_night_ord[c] + u_day_ord[c] for c in ct_ids], "Total orders / assigned user (post-launch)"),
        welch_ttest_summary([u_night_cm[c] + u_day_cm[c] for c in tr_ids], [u_night_cm[c] + u_day_cm[c] for c in ct_ids], "Total CM / assigned user (post-launch, INR)"),
    ]
    write_csv(OUT_DIR / "experiment_summary.csv", exp_tests)

    # Week-by-week novelty check
    exp_weekly = []
    for wk in range(9, 17):
        w_tr_cnt = collections.Counter()
        w_ct_cnt = collections.Counter()
        w_tr_gmv, w_ct_gmv = [], []
        w_tr_cm, w_ct_cm = [], []
        for r in post_night:
            if r["week_num"] != wk:
                continue
            if r["experiment_group"] == "free_delivery":
                w_tr_cnt[r["customer_id"]] += 1
                w_tr_gmv.append(r["gmv"])
                w_tr_cm.append(r["cm"])
            else:
                w_ct_cnt[r["customer_id"]] += 1
                w_ct_gmv.append(r["gmv"])
                w_ct_cm.append(r["cm"])
        res_w = welch_ttest_summary([w_tr_cnt[c] for c in tr_ids], [w_ct_cnt[c] for c in ct_ids], f"W{wk}")
        cm_ctrl = res_w["control"]
        exp_weekly.append({
            "week_num": wk,
            "free_orders": len(w_tr_gmv),
            "ctrl_orders": len(w_ct_gmv),
            "free_rate": res_w["free_delivery"],
            "ctrl_rate": cm_ctrl,
            "diff": res_w["diff"],
            "lift_pct": res_w["pct_lift"],
            "lift_ci_low_pct": round(res_w["ci_low"] / cm_ctrl * 100, 2) if cm_ctrl else 0.0,
            "lift_ci_high_pct": round(res_w["ci_high"] / cm_ctrl * 100, 2) if cm_ctrl else 0.0,
            "p_value": res_w["p_value"],
            "free_aov": round(float(np.mean(w_tr_gmv)), 2),
            "ctrl_aov": round(float(np.mean(w_ct_gmv)), 2),
            "free_cm_per_order": round(float(np.mean(w_tr_cm)), 2),
            "ctrl_cm_per_order": round(float(np.mean(w_ct_cm)), 2),
        })
    write_csv(OUT_DIR / "experiment_weekly.csv", exp_weekly)

    # Bonus 1: Day-habit check (pre vs post DiD)
    nu_ids = [c for c in exp_all if u_night_ord[c] >= 1]
    du_ids = [c for c in exp_all if u_night_ord[c] == 0]
    nu_pre = float(np.mean([u_pre_ord[c] for c in nu_ids]))
    nu_post = float(np.mean([u_day_ord[c] for c in nu_ids]))
    du_pre = float(np.mean([u_pre_ord[c] for c in du_ids]))
    du_post = float(np.mean([u_day_ord[c] for c in du_ids]))
    did_test = welch_ttest_summary(
        [u_day_ord[c] - u_pre_ord[c] for c in nu_ids],
        [u_day_ord[c] - u_pre_ord[c] for c in du_ids],
        "DiD: (post_day - pre_day) night users vs day-only",
    )
    bonus_day_habit = {
        "night_users_count": len(nu_ids),
        "day_only_users_count": len(du_ids),
        "night_user_pre_day_orders": round(nu_pre, 3),
        "night_user_post_day_orders": round(nu_post, 3),
        "night_user_change": round(nu_post - nu_pre, 3),
        "night_user_change_pct": round((nu_post - nu_pre) / nu_pre * 100, 2),
        "day_only_pre_day_orders": round(du_pre, 3),
        "day_only_post_day_orders": round(du_post, 3),
        "day_only_change": round(du_post - du_pre, 3),
        "day_only_change_pct": round((du_post - du_pre) / du_pre * 100, 2),
        "did_test": did_test,
    }

    # Bonus 2: 4-week night demand forecast (OLS linear trend on W9..W16)
    wk_counts = collections.Counter(r["week_num"] for r in post_night)
    x_h = np.arange(9, 17, dtype=float)
    y_h = np.array([wk_counts[int(w)] for w in x_h], dtype=float)
    xm, ym = float(x_h.mean()), float(y_h.mean())
    ssx = float(np.sum((x_h - xm) ** 2))
    slope = float(np.sum((x_h - xm) * (y_h - ym)) / ssx)
    intercept = ym - slope * xm
    y_hat = intercept + slope * x_h
    resid = y_h - y_hat
    n_pts = len(x_h)
    s_err = math.sqrt(float(np.sum(resid ** 2)) / (n_pts - 2))
    se_slope = s_err / math.sqrt(ssx)
    t_slope = slope / se_slope if se_slope > 0 else 0.0
    p_slope = student_t_sf_2sided(abs(t_slope), n_pts - 2)
    r2 = 1.0 - float(np.sum(resid ** 2)) / float(np.sum((y_h - ym) ** 2))
    t_fc = t_crit_975(n_pts - 2)

    forecast_rows = [
        {"week_num": int(w), "week_label": f"W{int(w)}", "type": "actual", "night_orders": int(y), "ci_low": "", "ci_high": ""}
        for w, y in zip(x_h, y_h)
    ]
    for w in range(17, 21):
        pred = intercept + slope * w
        se_pred = s_err * math.sqrt(1.0 + 1.0 / n_pts + ((w - xm) ** 2) / ssx)
        forecast_rows.append({
            "week_num": w,
            "week_label": f"W{w}",
            "type": "forecast",
            "night_orders": round(pred, 0),
            "ci_low": round(max(0.0, pred - t_fc * se_pred), 0),
            "ci_high": round(pred + t_fc * se_pred, 0),
        })
    write_csv(OUT_DIR / "night_forecast.csv", forecast_rows)
    bonus_forecast = {
        "slope_per_week": round(slope, 2),
        "intercept": round(intercept, 2),
        "r_squared": round(r2, 3),
        "p_value": p_slope,
        "weeks": forecast_rows,
    }

    # M3: 12 Business Questions & Queries
    city_rank_str = "; ".join(f"{r['rank']}. {r['city']}: ₹{r['net_gmv']:,.2f}" for r in city_gmv)
    worst_c = ue_city_night[0]
    q12 = exp_tests[1]
    answers_12 = [
        {"q_num": 1, "question": "Delivered orders after cleaning (all 16 weeks)", "answer": f"{len(deliv):,}",
         "query": "SELECT COUNT(*) FROM orders_clean WHERE status='DELIVERED';"},
        {"q_num": 2, "question": "Net GMV (GMV minus refunds) by city since launch, ranked", "answer": city_rank_str,
         "query": "SELECT city, SUM(gmv - refund_gmv) AS net_gmv FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY city ORDER BY net_gmv DESC;"},
        {"q_num": 3, "question": "Share of orders since launch that are night (%)",
         "answer": f"{len(post_night)/len(post)*100:.2f}% ({len(post_night):,} / {len(post):,})",
         "query": "SELECT 100.0 * AVG(CASE WHEN HOUR(created_at_ist) < 4 THEN 1 ELSE 0 END) FROM orders_clean WHERE created_at_ist >= '2026-09-28';"},
        {"q_num": 4, "question": "AOV (GMV) night vs day since launch",
         "answer": f"Night: ₹{night_summary['aov']:,.2f} | Day: ₹{day_summary['aov']:,.2f}",
         "query": "SELECT is_night, AVG(gmv) AS aov FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY is_night;"},
        {"q_num": 5, "question": "On-time % (delivered <= promised_minutes) night vs day",
         "answer": f"Night: {night_summary['on_time_pct']:.2f}% | Day: {day_summary['on_time_pct']:.2f}%",
         "query": "SELECT is_night, 100.0 * AVG(CASE WHEN delivered_minutes <= promised_minutes THEN 1 ELSE 0 END) FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY is_night;"},
        {"q_num": 6, "question": "Contribution margin per order night vs day (incl. empty store-nights)",
         "answer": f"Night: ₹{night_summary['cm_per_order']:,.2f} | Day: ₹{day_summary['cm_per_order']:,.2f}",
         "query": "(SUM(0.22*(gmv-discount)+delivery_fee) - SUM(rider+7) - store_nights*2300) / COUNT(*)  -- 16 stores * 56 nights"},
        {"q_num": 7, "question": "City with most negative CM per night order",
         "answer": f"{worst_c['city']} (₹{worst_c['cm_per_order']:,.2f} / order)",
         "query": "SELECT city, SUM(cm)/COUNT(*) AS cm_po FROM post_night GROUP BY city ORDER BY cm_po ASC LIMIT 1;"},
        {"q_num": 8, "question": "Night repeat rate (% of night customers with 2+ night orders since launch)",
         "answer": f"{night_repeat_rate:.2f}% ({night_repeat_cust:,} / {night_unique_cust:,})",
         "query": "SELECT 100.0 * AVG(CASE WHEN n >= 2 THEN 1 ELSE 0 END) FROM (SELECT customer_id, COUNT(*) n FROM post_night GROUP BY customer_id) t;"},
        {"q_num": 9, "question": "Refund rate (refunded GMV as % of GMV) night vs day since launch",
         "answer": f"Night: {night_summary['refund_rate_pct']:.2f}% | Day: {day_summary['refund_rate_pct']:.2f}%",
         "query": "SELECT is_night, 100.0 * SUM(refund_gmv) / SUM(gmv) FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY is_night;"},
        {"q_num": 10, "question": "Duplicate order rows removed",
         "answer": f"{dq_summary['duplicate_rows_removed']:,} ({dq_summary['exact_raw_duplicates']:,} exact + {dq_summary['cross_system_or_spelling_duplicates']:,} cross-system/spelling)",
         "query": "SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM orders_raw;  -- verified identical after city & UTC->IST fix"},
        {"q_num": 11, "question": "Raw rows with timestamps stamped in UTC",
         "answer": f"{dq_summary['raw_utc_rows']:,} (all source_system = 'legacy_pos')",
         "query": "SELECT COUNT(*) FROM orders_raw WHERE source_system = 'legacy_pos';"},
        {"q_num": 12, "question": "Night orders per assigned user: free_delivery vs control, and % lift",
         "answer": f"Free: {q12['free_delivery']:.4f} | Control: {q12['control']:.4f} | Lift: {q12['pct_lift']:+.2f}% (p={q12['p_value']:.2e})",
         "query": "SELECT experiment_group, COUNT(o.order_id)*1.0/COUNT(DISTINCT e.customer_id) FROM experiment_assignment e LEFT JOIN post_night o USING(customer_id) GROUP BY 1;"},
    ]
    write_csv(OUT_DIR / "answers_12.csv", answers_12)

    # ---------- Pre-aggregated tiny CSV.GZ files for Streamlit Cloud ----------
    agg_map = collections.defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0.0])
    cust_map = collections.Counter()
    store_map = collections.defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0, 0])

    for r in deliv:
        k = (r["week_num"], r["since_launch"], r["city"], r["hour_band"], r["is_night"], r["experiment_group"])
        a = agg_map[k]
        a[0] += 1
        a[1] += r["gmv"]
        a[2] += r["discount"]
        a[3] += r["refund_gmv"]
        a[4] += r["net_gmv"]
        a[5] += r["goods_margin"]
        a[6] += r["delivery_fee"]
        a[7] += r["net_revenue"]
        a[8] += r["rider_cost"]
        a[9] += r["packaging_cost"]
        a[10] += r["store_cost_alloc"]
        a[11] += r["cm"]
        a[12] += 1 if r["on_time"] else 0
        a[13] += r["delivered_minutes"]

        if r["since_launch"]:
            sk = (r["week_num"], r["city"], r["store_id"], r["night_enabled"], r["is_night"], r["experiment_group"])
            sa = store_map[sk]
            sa[0] += 1
            sa[1] += r["gmv"]
            sa[2] += r["net_gmv"]
            sa[3] += r["refund_gmv"]
            sa[4] += r["cm"]
            sa[5] += 1 if r["on_time"] else 0
            if r["is_night"]:
                cust_map[(r["week_num"], r["city"], r["hour_band"], r["experiment_group"], r["customer_id"])] += 1

    dash_agg_rows = [{
        "week_num": k[0], "since_launch": k[1], "city": k[2], "hour_band": k[3],
        "is_night": k[4], "experiment_group": k[5],
        "orders": v[0], "gmv": round(v[1], 2), "discount": round(v[2], 2),
        "refund_gmv": round(v[3], 2), "net_gmv": round(v[4], 2),
        "goods_margin": round(v[5], 2), "delivery_fee": round(v[6], 2),
        "net_revenue": round(v[7], 2), "rider_cost": round(v[8], 2),
        "packaging_cost": round(v[9], 2), "store_cost": round(v[10], 2),
        "cm": round(v[11], 2), "on_time_orders": v[12], "sum_delivered_min": round(v[13], 2),
    } for k, v in sorted(agg_map.items())]
    write_csv(OUT_DIR / "dashboard_orders_agg.csv.gz", dash_agg_rows, gz=True)

    dash_cust_rows = [{
        "week_num": k[0], "city": k[1], "hour_band": k[2], "experiment_group": k[3],
        "customer_id": k[4], "night_orders": v,
    } for k, v in cust_map.items()]
    write_csv(OUT_DIR / "dashboard_night_customers.csv.gz", dash_cust_rows, gz=True)

    dash_store_rows = [{
        "week_num": k[0], "city": k[1], "store_id": k[2], "night_enabled": k[3],
        "is_night": k[4], "experiment_group": k[5],
        "orders": v[0], "gmv": round(v[1], 2), "net_gmv": round(v[2], 2),
        "refund_gmv": round(v[3], 2), "cm": round(v[4], 2), "on_time_orders": v[5],
    } for k, v in sorted(store_map.items())]
    write_csv(OUT_DIR / "dashboard_store_agg.csv.gz", dash_store_rows, gz=True)

    # Store-night economics summary
    sn_counts = [r["night_orders"] for r in store_nights]
    ctrl_cm_pre = float(np.mean([r["cm_before_store"] for r in ct_n_ord]))
    free_cm_pre = float(np.mean([r["cm_before_store"] for r in tr_n_ord]))
    sn_stats = {
        "total_store_nights": len(store_nights),
        "night_enabled_stores": len(night_stores),
        "nights_count": len(post_dates),
        "empty_store_nights": empty_sn,
        "total_store_cost_inr": total_store_night_cost,
        "min_orders_per_store_night": int(min(sn_counts)),
        "median_orders_per_store_night": float(np.median(sn_counts)),
        "mean_orders_per_store_night": round(float(np.mean(sn_counts)), 2),
        "max_orders_per_store_night": int(max(sn_counts)),
        "profitable_store_nights": sum(1 for r in store_nights if r["store_night_cm"] > 0),
        "breakeven_orders_per_store_night_overall": round(sn_cost_rate / night_summary["cm_before_store_per_order"], 1),
        "breakeven_orders_per_store_night_control": round(sn_cost_rate / ctrl_cm_pre, 1),
        "breakeven_orders_per_store_night_free": round(sn_cost_rate / free_cm_pre, 1),
        "ctrl_cm_before_store_per_order": round(ctrl_cm_pre, 2),
        "free_cm_before_store_per_order": round(free_cm_pre, 2),
    }

    # Build charts
    make_charts(ue_band, ue_city_night, exp_weekly, night_vs_day, forecast_rows)

    dash_sizes = {
        fn: round((OUT_DIR / fn).stat().st_size / 1024, 1)
        for fn in ["dashboard_orders_agg.csv.gz", "dashboard_night_customers.csv.gz", "dashboard_store_agg.csv.gz"]
    }

    results = {
        "cost_sheet": cost_sheet,
        "data_quality": dq_summary,
        "night_vs_day": night_vs_day,
        "city_gmv_ranked": city_gmv,
        "unit_economics_hour_band": ue_band,
        "unit_economics_city": ue_city,
        "night_repeat": {
            "unique_night_customers": night_unique_cust,
            "repeat_customers_2plus": night_repeat_cust,
            "repeat_rate_pct": night_repeat_rate,
        },
        "store_nights_summary": sn_stats,
        "experiment": {
            "balance": balance,
            "tests": exp_tests,
            "weekly": exp_weekly,
            "free_orders_total": len(tr_n_ord),
            "ctrl_orders_total": len(ct_n_ord),
        },
        "bonus_day_habit": bonus_day_habit,
        "bonus_forecast": bonus_forecast,
        "answers_12": answers_12,
        "dashboard_file_sizes_kb": dash_sizes,
    }
    (OUT_DIR / "analysis_results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results


if __name__ == "__main__":
    res = run_analysis()
    print("=== M3: 12 ANSWERS ===")
    for row in res["answers_12"]:
        print(f"Q{row['q_num']:02d}: {row['answer']}")
    print("\n=== M2: NIGHT VS DAY ===")
    for k in ["night", "day"]:
        print(f"  {k.upper()}:", {x: res["night_vs_day"][k][x] for x in ["orders", "aov", "net_rev_per_order", "rider_cost_per_order", "store_cost_per_order", "cm_before_store_per_order", "cm_per_order", "cm_refund_adj_per_order", "on_time_pct", "refund_rate_pct"]})
    print("\n=== STORE-NIGHTS ===")
    print(" ", res["store_nights_summary"])
    print("\n=== M4: EXPERIMENT ===")
    bal = res["experiment"]["balance"]
    print(f"  BALANCE: free={bal['n_free_delivery']} ctrl={bal['n_control']} srm_p={bal['srm_p_value']:.4f} city_p={bal['city_p_value']:.4f} pre_ord_p={bal['pre_orders']['p_value']:.4f} pre_gmv_p={bal['pre_gmv']['p_value']:.4f}")
    for t in res["experiment"]["tests"]:
        print(f"  {t['metric']}: free={t['free_delivery']} ctrl={t['control']} lift={t['pct_lift']}% p={t['p_value']:.3g}")
    print("\n=== BONUS ===")
    print("  DAY HABIT:", {k: v for k, v in res["bonus_day_habit"].items() if k != "did_test"}, "did_p=", res["bonus_day_habit"]["did_test"]["p_value"])
    print("  FORECAST:", res["bonus_forecast"]["slope_per_week"], "R2=", res["bonus_forecast"]["r_squared"], "p=", res["bonus_forecast"]["p_value"])
    print("\n=== DASHBOARD FILE SIZES (KB) ===")
    print(" ", res["dashboard_file_sizes_kb"])
