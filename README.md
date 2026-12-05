
# GreenSched v2 – carbon-aware & cost-optimised scheduling on real traces

## To initialize and run this, follow the steps

    # make virtual environment for python to run properly and doesn't collide with the existing python libraries

    python -m venv venv
    venv\Scripts\activate          # Windows
    source venv/bin/activate       # Linux / macOS
    
    pip install -r requirements.txt
    python experiments.py      # ~2 min, writes data/results.json (20 seeds)
    python tools/make_figs.py data/results.json .   # paper figures (needs matplotlib)
    python app.py              # http://127.0.0.1:5000

Data Lab (navbar tab): upload a CSV / TSV / TXT / XLSX file, then sort, filter, search, filter by date range, view statistics,
chart with automatic time grouping (hour/day/week/month…), add date-part columns and export the filtered view. Files are parsed once on
the server and shown one page at a time, so files with 1,000,000 rows stay responsive. Task "Use grid data as the hourly carbon profile"
turns a demand / wind / solar / total-generation file (e.g. the India dataset on Mendeley) into a real hour-of-day carbon shape for the scheduler.
Uploaded files are kept in `uploads/` (the 10 most recent).

Files: `datalab.py` (Data Lab backend) · `static/lab.js`, `static/lab.css`, `templates/lab.html` (Data Lab page) · `data.py` (loaders, regions, power model) · `sim.py` (SimPy online simulator + 5 schedulers) ·
`experiments.py` (multi-seed, time-only, deadline-slack and weight sweeps) · `app.py` + `templates/` (Flask dashboard, SQLite log) ·
`DATA_SOURCES.md` (real data vs assumptions – read before writing the report) · `tools/prepare_data.py` (rebuild `data/`).

