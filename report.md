# Zippto Night Owl: Are Late-Night Orders Making or Losing Money?

**Author:** Rudra Pratap | **Track:** AccioJob India AI Open Round 2 — Data Analyst (Gen AI)  
**Window:** 3 Aug – 22 Nov 2026 (16 weeks; Launch = 28 Sep 2026 / Week 9) | **Night:** 00:00–04:00 IST | Cleaned delivered orders only

---

## M6: One-Page CFO Memo

**Decision:** KEEP NIGHT DELIVERY SELECTIVELY — END FREE DELIVERY IMMEDIATELY & PAUSE/CONSOLIDATE GURUGRAM, HYDERABAD

Night Owl is currently losing ₹631,513.43 over 8 weeks (₹-21.52/order vs +₹97.17/order by day), driven by two fixable causes: (1) a ₹25 free-delivery waiver whose lift decayed from +36.6% in Week 9 to -0.03% by Week 16, and (2) fixed store-night costs in low-volume cities (Gurugram, Hyderabad, generating 83.8% of total night losses).

### Three Pieces of Evidence
1. **Unit economics fail on fixed-cost absorption, not variable cost:** Night orders earn **+₹48.71/order** before fixed store cost (₹61.99 in control paying ₹25 fee vs ₹37.26 with free delivery). After allocating **₹2,060,800.00** across 896 store-nights (16 stores × 56 nights), night CM drops to **₹-21.52/order** (refund-adjusted: **₹-24.36/order**) vs **+₹97.17/order** by day. Average store-night volume is **32.8** orders vs break-even of **37.1** (₹25 fee) or **61.7** (₹0 fee).
2. **Two cities drag 84% of losses — the other two turn profitable at ₹25 fee:** **Hyderabad** (₹-52.14/order, 22.6 orders/store-night) and **Gurugram** account for **83.8%** of total night losses. By contrast, **Bengaluru & Mumbai** achieve ~40–45 orders/store-night and turn **margin-positive** once the ₹25 delivery fee is restored.
3. **Free-delivery lift is a vanishing novelty effect & hurts total profit:** Across all 42,000 assigned users (ITT, clean randomization: SRM p = 0.3413, city χ² p = 0.4925), free delivery lifted cumulative night orders/user by **+14.85%** (0.6501 → 0.7467, p = 1.66e-10), while conversion barely moved (+0.35 pp, p = 0.3773) and AOV was flat (₹+0.99, p = 0.7072). Week-by-week lift **decayed from +36.6% (W9) to -0.03% (W16)**, cutting total CM/assigned user (night + day) by **₹-14.16 (-4.34%, p = 8.43e-06)**.

### Recommended Actions & Risks
- **Immediate (Week 17):** End blanket ₹0 night delivery fee; reinstate ₹25 fee (or test a high minimum-order waiver threshold) so **Bengaluru & Mumbai** turn profitable immediately.
- **Footprint (Week 17–18):** Pause or consolidate night-enabled stores in **Gurugram & Hyderabad** (only ~23 orders/store-night vs 37.1 break-even) and trim hours to peak **00:00–02:00 IST**.
- **Risks & Mitigations:** (a) *Retention dip:* Night repeat rate is **85.72%** — replace blanket waivers with targeted promos for high-LTV cohorts. (b) *SLA & refund distortion:* Night on-time % (80.3%) beats day (66.6%) only because night promises **15 min vs 10 min**; night refund rate is higher (**2.72% vs 1.81%**). (c) *Short horizon:* Only 8 weeks post-launch are observed; re-audit after 4–8 weeks at the ₹25 fee.

---

## M1: Data Quality Log

Raw `orders.csv`: **340,249** rows → Cleaned delivered orders: **316,981** rows (`2026-08-03 06:00:31` to `2026-11-22 23:59:33` IST).

| ID | Issue | Column | Rows Affected | Fix | Before | After | Notes |
|---|---|---|---:|---|---:|---:|---|
| DQ-01 | Mixed UTC and IST timestamps | `created_at / source_system` | 102,224 | Convert legacy_pos ('Z' UTC) timestamps by +05:30 to IST; keep app timestamps as IST | 340,249 | 340,249 | All 102,224 legacy_pos rows end in 'Z'. On delivered non-test legacy_pos rows, orders in 00:00-04:00 shift from 6,841 (wrong UTC) to 8,938 (true IST). |
| DQ-02 | Inconsistent city spellings & whitespace | `city` | 102,359 | Trim whitespace, lowercase, map 13 variants (BLR, Bangalore, Bombay, Gurgaon, Hyd, etc.) to 4 canonical names | 340,249 | 340,249 | 13 unique raw spellings collapsed to 4 canonical cities (102,359 non-canonical rows fixed). |
| DQ-03 | Duplicate order rows (exact + cross-system/spelling) | `order_id` | 3,702 | Deduplicate on order_id AFTER city & UTC->IST normalization (preferring source_system='app') | 340,249 | 336,547 | 1,133 exact raw duplicates + 2,569 cross-system/city-variant duplicates = 3,702 removed (0 content conflicts after normalization; DELIVERED: 3,477, REFUNDED: 123, CANCELLED: 102; incl. 17 test rows). |
| DQ-04 | QA / test orders | `is_test / customer_id` | 900 | Exclude rows where is_test == True or customer_id == 'C_TEST_QA' | 336,547 | 335,647 | 917 raw test rows (17 were duplicates). After dedup, removed 900 rows (DELIVERED: 870, CANCELLED: 30; all had gmv=Rs.1.00). |
| DQ-05 | Refunds logged as separate negative GMV rows | `order_id / status / gmv` | 10,005 | Strip '-R' suffix, sum positive refund_gmv, left-join onto parent DELIVERED order | 335,647 | 325,642 | 10,005 unique REFUNDED rows (100% linked to DELIVERED orders; total refunded GMV Rs.3,374,553.45). Logged +360 min after parent order, so refund GMV is attributed to the parent order's IST hour/week. |
| DQ-06 | Cancelled orders excluded per metric scope | `status` | 8,661 | Filter to status == 'DELIVERED' for all business KPIs | 325,642 | 316,981 | 8,661 unique non-test CANCELLED orders (no delivered_minutes, no refunds attached). |

> **Key traps avoided:** Naive `drop_duplicates()` removes only **1,133** exact rows, leaving **2,569** cross-system / spelling twins. Leaving `legacy_pos` in UTC shifts delivered night orders from **6,841** to **8,938**. Refunds always log +360 min after the parent order, so refund GMV is attributed to the parent order's IST hour/week.

## M2: Unit Economics (Since Launch, Weeks 9–16)

`Net Revenue = 0.22 × (GMV − Discount) + Delivery Fee` | `CM = Net Revenue − Rider − Packaging (₹7) − Night Store Cost (₹2,300 / store-night)`

| Hour Band (IST) | Orders | AOV | Net Rev/Ord | Rider | Pkg | Store Cost/Ord | CM/Ord | CM (eq-hr split*) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 00-01 (Night) | 12,281 | ₹475.64 | ₹113.85 | ₹58.00 | ₹7.00 | ₹70.09 | ₹-21.24 | ₹6.90 |
| 01-02 (Night) | 8,796 | ₹473.46 | ₹113.20 | ₹58.00 | ₹7.00 | ₹70.04 | ₹-21.84 | ₹-10.37 |
| 02-03 (Night) | 5,303 | ₹475.11 | ₹113.93 | ₹58.00 | ₹7.00 | ₹70.49 | ₹-21.55 | ₹-48.22 |
| 03-04 (Night) | 2,963 | ₹477.45 | ₹114.24 | ₹58.00 | ₹7.00 | ₹70.92 | ₹-21.68 | ₹-124.64 |
| 06-11 (Morning) | 21,782 | ₹573.79 | ₹138.66 | ₹34.00 | ₹7.00 | ₹0.00 | ₹97.66 | ₹97.66 |
| 11-16 (Afternoon) | 39,267 | ₹578.00 | ₹139.57 | ₹34.00 | ₹7.00 | ₹0.00 | ₹98.57 | ₹98.57 |
| 16-21 (Evening) | 56,965 | ₹573.55 | ₹138.61 | ₹34.00 | ₹7.00 | ₹0.00 | ₹97.61 | ₹97.61 |
| 21-24 (Late Eve) | 26,369 | ₹576.32 | ₹139.21 | ₹38.45 | ₹7.00 | ₹0.00 | ₹93.76 | ₹93.76 |

*Equal-hour split divides ₹2,300 equally across the 4 night hours (₹575/store-night-hour) to show low-volume 02:00–04:00 fixed-cost drag.

| City | Period | Orders | Ord/Store-Night | AOV | Net Rev/Ord | Store/Ord | CM/Ord | CM @ ₹25 Fee | On-Time % | Refund % |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Bengaluru | Night | 10,070 | 45.0 | ₹477.32 | ₹114.39 | ₹51.16 | ₹-1.77 | ₹11.49 | 80.26% | 2.78% |
| Bengaluru | Day | 48,679 | — | ₹574.42 | ₹138.80 | ₹0.00 | ₹96.98 | ₹96.98 | 66.46% | 1.83% |
| Mumbai | Night | 8,973 | 40.1 | ₹472.94 | ₹113.01 | ₹57.42 | ₹-9.41 | ₹4.26 | 80.73% | 2.82% |
| Mumbai | Day | 44,353 | — | ₹575.08 | ₹138.96 | ₹0.00 | ₹97.14 | ₹97.14 | 66.81% | 1.83% |
| Gurugram | Night | 5,239 | 23.4 | ₹471.39 | ₹112.68 | ₹98.34 | ₹-50.65 | ₹-37.04 | 79.92% | 2.73% |
| Gurugram | Day | 25,770 | — | ₹577.50 | ₹139.44 | ₹0.00 | ₹97.63 | ₹97.63 | 66.20% | 1.79% |
| Hyderabad | Night | 5,061 | 22.6 | ₹478.21 | ₹114.65 | ₹101.80 | ₹-52.14 | ₹-39.03 | 80.08% | 2.40% |
| Hyderabad | Day | 25,581 | — | ₹575.15 | ₹138.94 | ₹0.00 | ₹97.14 | ₹97.14 | 66.81% | 1.76% |

![Unit Economics Waterfall](outputs/charts/waterfall_cm.png)
![CM by Hour Band](outputs/charts/cm_by_hour_band.png)
![Night CM by City](outputs/charts/night_cm_by_city.png)

## M3: The 12 Business Questions & Queries

| # | Question | Answer | Query (SQL) |
|---:|---|---|---|
| 1 | Delivered orders after cleaning (all 16 weeks) | 316,981 | `SELECT COUNT(*) FROM orders_clean WHERE status='DELIVERED';` |
| 2 | Net GMV (GMV minus refunds) by city since launch, ranked | 1. Bengaluru: ₹32,123,771.74; 2. Mumbai: ₹29,164,027.49; 3. Gurugram: ₹17,017,372.66; 4. Hyderabad: ₹16,815,852.52 | `SELECT city, SUM(gmv - refund_gmv) AS net_gmv FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY city ORDER BY net_gmv DESC;` |
| 3 | Share of orders since launch that are night (%) | 16.89% (29,343 / 173,726) | `SELECT 100.0 * AVG(CASE WHEN HOUR(created_at_ist) < 4 THEN 1 ELSE 0 END) FROM orders_clean WHERE created_at_ist >= '2026-09-28';` |
| 4 | AOV (GMV) night vs day since launch | Night: ₹475.08 | Day: ₹575.30 | `SELECT is_night, AVG(gmv) AS aov FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY is_night;` |
| 5 | On-time % (delivered <= promised_minutes) night vs day | Night: 80.31% | Day: 66.58% | `SELECT is_night, 100.0 * AVG(CASE WHEN delivered_minutes <= promised_minutes THEN 1 ELSE 0 END) FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY is_night;` |
| 6 | Contribution margin per order night vs day (incl. empty store-nights) | Night: ₹-21.52 | Day: ₹97.17 | `(SUM(0.22*(gmv-discount)+delivery_fee) - SUM(rider+7) - store_nights*2300) / COUNT(*)  -- 16 stores * 56 nights` |
| 7 | City with most negative CM per night order | Hyderabad (₹-52.14 / order) | `SELECT city, SUM(cm)/COUNT(*) AS cm_po FROM post_night GROUP BY city ORDER BY cm_po ASC LIMIT 1;` |
| 8 | Night repeat rate (% of night customers with 2+ night orders since launch) | 85.72% (7,687 / 8,968) | `SELECT 100.0 * AVG(CASE WHEN n >= 2 THEN 1 ELSE 0 END) FROM (SELECT customer_id, COUNT(*) n FROM post_night GROUP BY customer_id) t;` |
| 9 | Refund rate (refunded GMV as % of GMV) night vs day since launch | Night: 2.72% | Day: 1.81% | `SELECT is_night, 100.0 * SUM(refund_gmv) / SUM(gmv) FROM orders_clean WHERE created_at_ist >= '2026-09-28' GROUP BY is_night;` |
| 10 | Duplicate order rows removed | 3,702 (1,133 exact + 2,569 cross-system/spelling) | `SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM orders_raw;  -- verified identical after city & UTC->IST fix` |
| 11 | Raw rows with timestamps stamped in UTC | 102,224 (all source_system = 'legacy_pos') | `SELECT COUNT(*) FROM orders_raw WHERE source_system = 'legacy_pos';` |
| 12 | Night orders per assigned user: free_delivery vs control, and % lift | Free: 0.7467 | Control: 0.6501 | Lift: +14.85% (p=1.66e-10) | `SELECT experiment_group, COUNT(o.order_id)*1.0/COUNT(DISTINCT e.customer_id) FROM experiment_assignment e LEFT JOIN post_night o USING(customer_id) GROUP BY 1;` |

## M4: Free-Delivery Experiment Readout (ITT, n = 42,000)

- **Balance:** 21,098 free_delivery (50.23%) vs 20,902 control | SRM χ² = **0.9147** (**p = 0.3389**; binomial p = 0.3413) | City χ² **p = 0.4925** | Pre-launch orders/user **p = 0.8257** | Pre-launch GMV/user **p = 0.5337**.
- **Selection-bias flag:** `Night AOV`, `Night CM before store cost / order`, and `Night CM incl. store cost / order` are **conditional on users who ordered** (subject to selection bias). Always judge causal profitability on **per-assigned-user** metrics (denominator = all 42,000 users).

| Metric | Free Delivery | Control | Diff | % Lift | 95% CI | p-value | Sig (5%) |
|---|---:|---:|---:|---:|---|---:|---|
| Night conversion (%) | 21.5281 | 21.1750 | +0.3531 | +1.67% | [-0.4307, +1.1369] | 0.3773 | No |
| Night orders / assigned user | 0.7467 | 0.6501 | +0.0966 | +14.85% | [+0.0670, +0.1262] | 1.66e-10 | Yes |
| Night 2+ orders (% of assigned) | 18.9686 | 17.6299 | +1.3387 | +7.59% | [+0.5993, +2.0782] | 3.89e-04 | Yes |
| Night AOV (INR / order) | 475.5359 | 474.5427 | +0.9932 | +0.21% | [-4.1892, +6.1756] | 0.7072 | No |
| Night CM before store cost (INR / order) | 37.2584 | 61.9853 | -24.7269 | -39.89% | [-25.8627, -23.5911] | 0.00e+00 | Yes |
| Night CM incl. store cost (INR / order) | -32.9137 | -8.3149 | -24.5987 | — | [-25.8884, -23.3091] | 9.31e-299 | Yes |
| Night CM before store / assigned user (INR) | 27.8211 | 40.2984 | -12.4774 | -30.96% | [-14.1554, -10.7993] | 5.50e-48 | Yes |
| Night CM incl. store / assigned user (INR) | -24.5768 | -5.4058 | -19.1711 | — | [-20.5000, -17.8421] | 4.88e-174 | Yes |
| Day orders / assigned user (post-launch) | 3.4539 | 3.4213 | +0.0326 | +0.95% | [-0.0260, +0.0912] | 0.2752 | No |
| Total orders / assigned user (post-launch) | 4.2006 | 4.0714 | +0.1292 | +3.17% | [+0.0635, +0.1949] | 1.15e-04 | Yes |
| Total CM / assigned user (post-launch, INR) | 311.9727 | 326.1314 | -14.1587 | -4.34% | [-20.3886, -7.9288] | 8.43e-06 | Yes |

### Week-by-Week Novelty Check
| Week | Free Ord | Ctrl Ord | Free/User | Ctrl/User | Lift % | 95% CI (%) | p-value | Free AOV | Ctrl AOV |
|---|---:|---:|---:|---:|---:|---|---:|---:|---:|
| W9 | 2,287 | 1,659 | 0.1084 | 0.0794 | +36.57% | [+28.0, +45.1] | 5.61e-17 | ₹472.90 | ₹463.49 |
| W10 | 2,117 | 1,649 | 0.1003 | 0.0789 | +27.19% | [+18.9, +35.5] | 1.31e-10 | ₹479.88 | ₹481.89 |
| W11 | 2,012 | 1,779 | 0.0954 | 0.0851 | +12.05% | [+4.3, +19.9] | 0.0023 | ₹472.81 | ₹475.05 |
| W12 | 1,908 | 1,652 | 0.0904 | 0.0790 | +14.42% | [+6.5, +22.4] | 3.79e-04 | ₹475.26 | ₹472.08 |
| W13 | 1,863 | 1,675 | 0.0883 | 0.0801 | +10.19% | [+2.4, +18.1] | 0.0112 | ₹476.59 | ₹474.59 |
| W14 | 1,934 | 1,703 | 0.0917 | 0.0815 | +12.51% | [+4.7, +20.4] | 0.0017 | ₹478.64 | ₹476.86 |
| W15 | 1,856 | 1,711 | 0.0880 | 0.0819 | +7.47% | [-0.4, +15.3] | 0.0620 | ₹472.20 | ₹473.59 |
| W16 | 1,777 | 1,761 | 0.0842 | 0.0843 | -0.03% | [-7.5, +7.5] | 0.9940 | ₹476.13 | ₹478.51 |

![Experiment Weekly Lift](outputs/charts/experiment_weekly_lift.png)

## Bonus Analyses

1. **Day-Habit Check (Pre vs Post DiD):** Night adopters (8,968) moved from 3.45 → 3.44 day orders (-0.43%) vs day-only users (33,032): 3.40 → 3.44 (+1.12%). DiD = **-0.053** orders/user (p = 0.0889). *Self-selection caveat; randomized experiment day orders/user p = 0.2752.*
2. **4-Week Night Demand Forecast (W17–W20, OLS on W9–W16):** Slope = **-51.6 orders/week** (R² = 0.705, p = 0.0091).

![Night Forecast](outputs/charts/night_forecast.png)

## M7: AI Judgment & Verification

- **Where AI helped:** AI saved a lot of time on the heavy lifting — profiling the 340k-row dataset, writing the cleaning (`clean.py`), metrics (`metrics.py`), SQL check (`verify_sql.py`), and analysis (`analyze.py`) scripts without needing slow package installs, and putting together the charts, Streamlit dashboard (`app.py`), and PDF report.
- **How I checked AI's work:** We didn't just trust the first numbers. All 12 answers were run a second time in SQLite SQL (`verify_sql.py`) and matched `metrics.py` 12/12 (`outputs/verification_match_table.csv`). I also kept row-count checks reconciling `340,249 → 316,981`, checked the rendered PDF pages visually, and tested the dashboard filters including empty selections.
- **One place AI was wrong (and what we fixed):** In the experiment table, dividing a negative CM change by a negative control baseline (`−₹8.31`) gave a misleading `+295.84%` lift even though free delivery actually hurt margin by `−₹24.60/order`. We fixed it to leave `% lift` blank whenever the control value is negative and show the actual rupee difference instead. Other real glitches we caught (like the ghosted 16 MB PDF and missing 2,569 duplicate rows before normalizing UTC/IST and city spellings) are noted in `ai_log.md`.
