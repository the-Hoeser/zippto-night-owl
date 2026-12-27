# AI Log: Real Issues Caught & Fixed

| # | Issue | How It Was Caught | Fix |
|---|---|---|---|
| 1 | Misleading `+295.84%` lift when both CM values were negative (`-32.91` vs `-8.31`) | Checking M4 output table | Return `pct_lift = None` in `analyze.py` when control baseline is `<= 0` and report INR diff instead. |
| 2 | PyMuPDF single-`Story` page-break ghosting (6 pages, 16 MB) | Visually inspecting rendered PNGs of every PDF page | Render each of the 5 pages as its own `pymupdf.Story` and save with deflate compression (5 pages, ~560 KB). |
| 3 | Nested backslash f-string `SyntaxError` in `build_report.py` | Running `python build_report.py` | Replaced escaped quotes with `format(...)` calls and verified with `py_compile`. |
| 4 | Naive `drop_duplicates()` caught only `1,133` rows instead of `3,702` | Profiling raw `orders.csv` by `order_id` and `source_system` | Normalized city spellings and UTC→IST timestamps before deduplicating; linked `-R` refund rows separately. |
| 5 | Unquoted Windows path with spaces in PowerShell | PowerShell error screenshot (`C:\Users\RUDRA` split) | Documented `& "C:\Users\RUDRA PRATAP\...\python.exe"`. |
| 6 | Throttled PyPI (`files.pythonhosted.org` ~2–10 KB/s) | Timing wheel downloads with `curl.exe` | Used stdlib + pre-installed `numpy`/`matplotlib`/`pymupdf`/`sqlite3`, and `.csv.gz` (173 KB) for Streamlit Cloud. |
| 7 | `metrics.py`, `verify_sql.py`, and `ai_log.md` saved as 0-byte files in `0b88724` | Pre-push audit using `git ls-tree -r -l HEAD` | Restored all three files, re-ran `metrics.py` + `verify_sql.py` (12/12 match), and verified non-zero sizes before pushing. |
