# Zippto Night Owl Analytics

**Author:** Rudra Pratap  
**Track:** AccioJob India AI Open Round 2 — Data Analyst (Gen AI)  
**Question:** Are late-night orders (00:00–04:00 IST) making or losing money?

## Repo Structure
- `clean.py` — Data cleaning pipeline (UTC→IST, city standardization, cross-system dedup, QA test removal, `-R` refund linkage) + M1 data quality log.
- `analyze.py` — Single-source analytics engine generating M2 unit economics, M3 12 answers + queries, M4 experiment readout, bonus analyses, matplotlib charts, and compact pre-aggregated parquet files for the dashboard.
- `app.py` — Public, no-login Streamlit dashboard reading the small pre-aggregated files in `outputs/`.
- `build_report.py` — Generates `report.md` and `report.pdf` directly from `outputs/analysis_results.json` so every number matches the dashboard.
- `outputs/` — Pre-aggregated dashboard data, CSV tables, charts, and `analysis_results.json`.
- `report.md` / `report.pdf` — Final submission report (M1, M2, M3, M4, M6 CFO memo, M7 AI judgment).

## How to Run Locally
```bash
# Re-run analysis & report (clean.py uses stdlib only; analyze.py uses numpy+matplotlib; build_report.py uses pymupdf)
python clean.py
python analyze.py
python build_report.py

# Run Streamlit dashboard (only needs requirements.txt: streamlit, pandas, plotly)
pip install -r requirements.txt
streamlit run app.py
```

Note: Raw data (`data/raw/`) and intermediate cleaned data (`data/clean/`) are excluded via `.gitignore` to stay well under GitHub size limits. The Streamlit app runs directly off the committed compact parquet files in `outputs/`.
