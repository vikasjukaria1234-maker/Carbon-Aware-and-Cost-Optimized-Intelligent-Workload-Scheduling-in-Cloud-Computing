"""Data Lab: upload CSV / TSV / TXT / XLSX files and explore them (sort, filter, dates, resample, chart, export).

Large-file design: the file is parsed ONCE (types optimised, dates detected) and kept server-side as a DataFrame
(small LRU in memory + a pickle on disk). The browser never receives the whole table: every request returns one page,
a downsampled chart series or a streamed export, so tables with 100k-1M rows stay responsive.
"""
import csv, io, json, os, pickle, re, threading, time, uuid
from collections import OrderedDict

import numpy as np
import pandas as pd
from flask import Blueprint, Response, jsonify, request, stream_with_context

import data as D

lab = Blueprint("lab", __name__, url_prefix="/api/lab")
HERE = os.path.dirname(os.path.abspath(__file__))
UP = os.path.join(HERE, "uploads")
os.makedirs(UP, exist_ok=True)
ALLOWED = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm"}
MAX_PAGE = 500
MAX_POINTS = 2000
KEEP_FILES = 10
_lock = threading.RLock()
_cache = OrderedDict()          # id -> dict(df, meta)
_order_cache = OrderedDict()    # (id, query signature) -> row positions after filter+sort

DATE_FORMATS = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d/%m/%Y",
                "%m-%d-%Y %H:%M:%S", "%m-%d-%Y %H:%M", "%m-%d-%Y", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y",
                "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%d %b %Y",
                "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"]
# day-first formats come before month-first ones, so an ambiguous file (all days <= 12) is read day-first
FREQS = [("1min", 60), ("5min", 300), ("15min", 900), ("30min", 1800), ("1h", 3600), ("3h", 10800), ("6h", 21600),
         ("12h", 43200), ("1D", 86400), ("7D", 604800), ("MS", 2592000), ("QS", 7776000), ("YS", 31536000)]
FREQ_NAMES = {"auto": None, "none": "none", "hour": "1h", "day": "1D", "week": "7D", "month": "MS", "quarter": "QS", "year": "YS"}


# ----------------------------------------------------------------------------- parsing
def _is_text(s):
    return pd.api.types.is_string_dtype(s.dtype) or s.dtype == object or isinstance(s.dtype, pd.CategoricalDtype)


def _read_table(path, ext, sheet=None):
    if ext in (".xlsx", ".xlsm"):
        xl = pd.ExcelFile(path, engine="openpyxl")
        return xl.parse(sheet or xl.sheet_names[0]), xl.sheet_names
    with open(path, "rb") as f:
        head = f.read(65536)
    try:
        head.decode("utf-8"); enc = "utf-8-sig"
    except UnicodeDecodeError:
        enc = "latin-1"
    sample = "\n".join(head.decode(enc, errors="ignore").splitlines()[:30])
    try:
        sep = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        sep = r"\s+" if ext == ".txt" else ","
    return pd.read_csv(path, sep=sep, encoding=enc, low_memory=False), None


def _swap(f):
    return f.replace("%d", "@").replace("%m", "%d").replace("@", "%m")


def _detect_dates(df, month_first=False):
    """Convert text columns that hold dates. Returns {column: format or 'native'} and ambiguous column names.
    Day-first is preferred unless month_first is set (only matters when every day in the file is <= 12)."""
    found, ambiguous = {}, []
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_datetime64_any_dtype(s):
            found[c] = "native"; continue
        if not _is_text(s): continue
        nn = s.dropna().astype(str)
        if nn.empty: continue
        sample = nn.iloc[np.linspace(0, len(nn) - 1, min(len(nn), 3000)).astype(int)]
        if not sample.str.contains(r"\d").all() or not sample.str.contains(r"[-/.: ]").all(): continue
        ok = []
        for f in DATE_FORMATS:
            if pd.to_datetime(sample, format=f, errors="coerce").notna().mean() >= 0.98: ok.append(f)
        if not ok: continue
        if month_first:
            ok.sort(key=lambda f: 0 if f.find("%m") != -1 and f.find("%m") < f.find("%d") else 1)
        parsed = pd.to_datetime(s.astype("string"), format=ok[0], errors="coerce")
        if parsed.notna().sum() >= 0.98 * s.notna().sum():
            df[c] = parsed; found[c] = ok[0]
            if _swap(ok[0]) in ok and _swap(ok[0]) != ok[0]: ambiguous.append(c)
    return found, ambiguous


def _optimise(df, month_first=False):
    df.columns = [str(c).strip() for c in df.columns]
    df = df.loc[:, [c for c in df.columns if not (c.startswith("Unnamed") and df[c].isna().all())]]
    df = df.dropna(how="all").reset_index(drop=True)
    for c in df.columns:
        s = df[c]
        if _is_text(s) and not isinstance(s.dtype, pd.CategoricalDtype):   # numbers saved as text -> numbers
            num = pd.to_numeric(s.astype("string").str.replace(",", "", regex=False), errors="coerce")
            if s.notna().any() and num.notna().sum() >= 0.98 * s.notna().sum(): df[c] = num
    found, ambiguous = _detect_dates(df, month_first)
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_integer_dtype(s) and not s.isna().any(): df[c] = pd.to_numeric(s, downcast="integer")
        elif _is_text(s) and c not in found and len(s) > 1000 and s.nunique(dropna=True) < 0.05 * len(s):
            df[c] = s.astype("category")
    return df, found, ambiguous


def _kind(s):
    if pd.api.types.is_datetime64_any_dtype(s): return "datetime"
    if pd.api.types.is_bool_dtype(s): return "text"
    if pd.api.types.is_numeric_dtype(s): return "number"
    return "text"


def _num(v):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else (float(v) if not isinstance(v, int) else v)


def _describe(df, meta):
    cols = []
    for c in df.columns:
        s = df[c]; k = _kind(s)
        e = dict(name=c, kind=k, dtype=str(s.dtype), nulls=int(s.isna().sum()))
        if k == "number":
            d = s.describe()
            e.update(min=_num(d["min"]), max=_num(d["max"]), mean=_num(d["mean"]), std=_num(d["std"]), median=_num(s.median()))
        elif k == "datetime":
            e.update(min=str(s.min()), max=str(s.max()))
        else:
            e["unique"] = int(s.nunique(dropna=True))
        cols.append(e)
    info = dict(id=meta["id"], name=meta["name"], rows=int(len(df)), columns=cols, sheets=meta.get("sheets"),
                sheet=meta.get("sheet"), month_first=meta.get("month_first", False), date_columns=list(meta["dates"]), ambiguous_dates=meta.get("ambiguous", []),
                memory_mb=round(float(df.memory_usage(deep=True).sum()) / 1e6, 1), load_seconds=meta.get("load_s"))
    if meta["dates"]:
        c = list(meta["dates"])[0]; s = df[c].dropna()
        if len(s) > 1:
            step = s.diff().median()
            info["time"] = dict(column=c, start=str(s.min()), end=str(s.max()), sorted=bool(s.is_monotonic_increasing),
                                step=str(step), duplicates=int(s.duplicated().sum()),
                                gaps=int((s.diff() > step * 1.5).sum()) if pd.notna(step) and step > pd.Timedelta(0) else 0)
    return info


# ----------------------------------------------------------------------------- storage
def _paths(i): return os.path.join(UP, i + ".pkl"), os.path.join(UP, i + ".json")


def _store(i, df, meta):
    with _lock:
        _cache[i] = dict(df=df, meta=meta); _cache.move_to_end(i)
        while len(_cache) > 3: _cache.popitem(last=False)
        for k in [k for k in _order_cache if k[0] == i]: _order_cache.pop(k)
    p, m = _paths(i)
    with open(p, "wb") as f: pickle.dump(df, f, protocol=4)
    json.dump(meta, open(m, "w"))


def _get(i):
    if not re.fullmatch(r"[0-9a-f]{32}", str(i)): raise KeyError("bad id")
    with _lock:
        if i in _cache:
            _cache.move_to_end(i); return _cache[i]["df"], _cache[i]["meta"]
    p, m = _paths(i)
    if not os.path.exists(p): raise KeyError("Dataset not found - upload it again.")
    df = pickle.load(open(p, "rb")); meta = json.load(open(m))
    with _lock:
        _cache[i] = dict(df=df, meta=meta)
        while len(_cache) > 3: _cache.popitem(last=False)
    return df, meta


def _prune():
    metas = sorted((os.path.getmtime(os.path.join(UP, f)), f[:-5]) for f in os.listdir(UP) if f.endswith(".json"))
    for _, i in metas[:-KEEP_FILES]:
        for ext in (".pkl", ".json", ".xlsx", ".xlsm", ".csv", ".tsv", ".txt"):
            try: os.remove(os.path.join(UP, i + ext))
            except OSError: pass


@lab.errorhandler(KeyError)
def _nf(e): return jsonify(error=str(e.args[0] if e.args else "not found")), 404


@lab.errorhandler(ValueError)
def _bad(e): return jsonify(error=str(e)), 400


# ----------------------------------------------------------------------------- upload
def _ingest(i, path, ext, name, sheet=None, month_first=False):
    t = time.time()
    raw, sheets = _read_table(path, ext, sheet)
    df, found, ambiguous = _optimise(raw, month_first)
    meta = dict(id=i, name=name, ext=ext, sheets=sheets, sheet=(sheet or (sheets[0] if sheets else None)),
                dates=found, ambiguous=ambiguous, month_first=month_first, load_s=round(time.time() - t, 2), uploaded=time.time())
    _store(i, df, meta)
    return df, meta


@lab.post("/upload")
def upload():
    f = request.files.get("file")
    if not f or not f.filename: raise ValueError("Choose a file.")
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in ALLOWED: raise ValueError("Unsupported type. Use: " + ", ".join(sorted(ALLOWED)) + " (save .xls as .xlsx).")
    i = uuid.uuid4().hex
    path = os.path.join(UP, i + ext)
    f.save(path)
    try:
        df, meta = _ingest(i, path, ext, os.path.basename(f.filename))
    except Exception as e:
        os.remove(path)
        raise ValueError(f"Could not read the file: {e}")
    if df.empty: raise ValueError("The file has no data rows.")
    _prune()
    return jsonify(_describe(df, meta))


@lab.post("/sheet")
def sheet():
    j = request.get_json(); df, meta = _get(j["id"])
    path = os.path.join(UP, meta["id"] + meta["ext"])
    df, meta = _ingest(meta["id"], path, meta["ext"], meta["name"], j["sheet"], meta.get("month_first", False))
    return jsonify(_describe(df, meta))


@lab.post("/dateorder")
def dateorder():
    """Re-read the file with dates as month/day (or day/month) when the file is ambiguous."""
    j = request.get_json(); df, meta = _get(j["id"])
    path = os.path.join(UP, meta["id"] + meta["ext"])
    df, meta = _ingest(meta["id"], path, meta["ext"], meta["name"], meta.get("sheet"), bool(j.get("month_first")))
    return jsonify(_describe(df, meta))


@lab.get("/datasets")
def datasets():
    out = []
    for fn in os.listdir(UP):
        if fn.endswith(".json"):
            try:
                m = json.load(open(os.path.join(UP, fn)))
                if os.path.exists(os.path.join(UP, m["id"] + ".pkl")): out.append(dict(id=m["id"], name=m["name"], uploaded=m["uploaded"]))
            except Exception: pass
    return jsonify(sorted(out, key=lambda x: -x["uploaded"]))


@lab.get("/info/<i>")
def info(i):
    df, meta = _get(i); return jsonify(_describe(df, meta))


@lab.delete("/<i>")
def delete(i):
    _get(i)
    with _lock: _cache.pop(i, None)
    for fn in os.listdir(UP):
        if fn.startswith(i): os.remove(os.path.join(UP, fn))
    return jsonify(ok=True)


# ----------------------------------------------------------------------------- query: filter + sort + page
def _filter_positions(df, q):
    """Row positions that pass the date range, column filters and text search (None = all rows)."""
    mask = None
    def both(m):
        nonlocal mask
        mask = m if mask is None else (mask & m)
    dc = q.get("date_col")
    if dc and (q.get("date_from") or q.get("date_to")):
        s = df[dc]
        if q.get("date_from"): both((s >= pd.to_datetime(q["date_from"])).to_numpy())
        if q.get("date_to"): both((s <= pd.to_datetime(q["date_to"])).to_numpy())
    for fl in q.get("filters") or []:
        c, op, v = fl["col"], fl["op"], fl.get("value", "")
        if c not in df.columns: raise ValueError(f"Unknown column {c}")
        s = df[c]; k = _kind(s)
        if op == "isnull": both(s.isna().to_numpy()); continue
        if op == "notnull": both(s.notna().to_numpy()); continue
        if v == "" or v is None: continue
        if op == "contains":
            both(s.astype("string").str.contains(str(v), case=False, regex=False, na=False).to_numpy()); continue
        if k == "number": val = float(v)
        elif k == "datetime": val = pd.to_datetime(v)
        else: val = str(v); s = s.astype("string")
        cmp = {"eq": s == val, "ne": s != val, "gt": s > val, "ge": s >= val, "lt": s < val, "le": s <= val}.get(op)
        if cmp is None: raise ValueError(f"Unknown operator {op}")
        both(cmp.fillna(False).to_numpy(dtype=bool))
    term = (q.get("search") or "").strip()
    if term:
        m = np.zeros(len(df), dtype=bool)
        for c in df.columns:
            if _kind(df[c]) == "text" or len(df) <= 200000:
                m |= df[c].astype("string").str.contains(term, case=False, regex=False, na=False).to_numpy()
        both(m)
    return None if mask is None else np.nonzero(mask)[0]


def _positions(i, df, q):
    """Filtered + sorted row positions, cached per query so paging is instant."""
    sig = (i, json.dumps({k: v for k, v in q.items() if k not in ("page", "page_size", "columns")}, sort_keys=True, default=str))
    with _lock:
        if sig in _order_cache: _order_cache.move_to_end(sig); return _order_cache[sig]
    pos = _filter_positions(df, q)
    sort = [s for s in (q.get("sort") or []) if s["col"] in df.columns]
    if sort:
        sub = df if pos is None else df.iloc[pos]
        pos = sub.sort_values(by=[s["col"] for s in sort], ascending=[bool(s.get("asc", True)) for s in sort],
                              kind="stable", na_position="last").index.to_numpy()
    with _lock:
        _order_cache[sig] = pos
        while len(_order_cache) > 6: _order_cache.popitem(last=False)
    return pos


def _fmt_dates(page):
    for c in page.columns:
        if pd.api.types.is_datetime64_any_dtype(page[c]): page[c] = page[c].dt.strftime("%Y-%m-%d %H:%M:%S")
    return page


@lab.post("/query")
def query():
    q = request.get_json(); df, meta = _get(q["id"])
    pos = _positions(q["id"], df, q)
    total = len(df) if pos is None else len(pos)
    size = max(1, min(int(q.get("page_size", 50)), MAX_PAGE)); pages = max(1, -(-total // size))
    page_no = min(max(1, int(q.get("page", 1))), pages)
    a, b = (page_no - 1) * size, page_no * size
    cols = [c for c in (q.get("columns") or df.columns) if c in df.columns]
    part = df[cols].iloc[a:b] if pos is None else df[cols].iloc[pos[a:b]]
    rows = _fmt_dates(part.copy()).to_json(orient="values")
    head = json.dumps(dict(total=total, page=page_no, pages=pages, columns=cols, kinds=[_kind(df[c]) for c in cols]))
    return Response(head[:-1] + ', "rows": ' + rows + "}", mimetype="application/json")


# ----------------------------------------------------------------------------- series (chart) + export
_OLD = {"YS": "AS", "1h": "1H", "3h": "3H", "6h": "6H", "12h": "12H", "1min": "1T", "5min": "5T", "15min": "15T", "30min": "30T"}


def _resample(frame, rule, agg):
    """resample() with fallback to the older pandas frequency aliases."""
    for r in (rule, _OLD.get(rule, rule)):
        try: return getattr(frame.resample(r), agg)()
        except ValueError: continue
    raise ValueError(f"Cannot group by {rule}")


def _series(df, q):
    x, ys = q["x"], [y for y in q["y"] if y in df.columns and _kind(df[y]) == "number"]
    if not ys: raise ValueError("Pick at least one numeric column to plot.")
    pos = _filter_positions(df, q)
    sub = df[[x] + ys] if pos is None else df.iloc[pos][[x] + ys]
    n_src = len(sub)
    agg = q.get("agg", "mean") if q.get("agg", "mean") in ("mean", "sum", "min", "max", "median") else "mean"
    mx = int(q.get("max_points") or MAX_POINTS)
    if _kind(df[x]) == "datetime":
        sub = sub.dropna(subset=[x]).sort_values(x)
        if sub.empty: raise ValueError("No rows in this range.")
        want = FREQ_NAMES.get(q.get("resample", "auto"), q.get("resample"))
        span = (sub[x].iloc[-1] - sub[x].iloc[0]).total_seconds()
        if want is None:   # auto: smallest standard step that keeps <= max_points
            want = "none" if len(sub) <= mx else next((f for f, sec in FREQS if span / sec <= mx), "YS")
        if want != "none":
            out = _resample(sub.set_index(x)[ys], want, agg).dropna(how="all")
        else:
            out = sub.set_index(x)[ys]
        label = f"{want} {agg}" if want != "none" else "raw"
        out = out.reset_index().rename(columns={out.index.name or x: x})
    else:
        step = max(1, -(-len(sub) // mx)); out = sub.iloc[::step]; label = f"every {step}th row" if step > 1 else "raw"
    return out, n_src, label


@lab.post("/series")
def series():
    q = request.get_json(); df, _ = _get(q["id"])
    out, n_src, label = _series(df, q)
    ys = [c for c in out.columns if c != q["x"]]
    labels = (out[q["x"]].dt.strftime("%Y-%m-%d %H:%M") if _kind(out[q["x"]]) == "datetime" else out[q["x"]].astype(str)).tolist()
    return jsonify(labels=labels, series={y: [None if pd.isna(v) else round(float(v), 6) for v in out[y]] for y in ys},
                   n_source=int(n_src), n_points=int(len(out)), method=label)


@lab.post("/export")
def export():
    q = request.get_json(); df, meta = _get(q["id"]); fmt = q.get("format", "csv")
    stem = os.path.splitext(meta["name"])[0]
    if q.get("mode") == "series":
        out, _, label = _series(df, q); out = _fmt_dates(out.copy()); stem += "_" + label.replace(" ", "_")
        parts = [out]
    else:
        pos = _positions(q["id"], df, q)
        cols = [c for c in (q.get("columns") or df.columns) if c in df.columns]
        base = df[cols] if pos is None else df[cols].iloc[pos]
        if fmt == "xlsx" and len(base) > 1_000_000: raise ValueError("Excel supports about 1,048,000 rows. Use CSV or add a filter.")
        parts = None
    if fmt == "xlsx":
        buf = io.BytesIO()
        _fmt_dates((parts[0] if parts else base).copy()).to_excel(buf, index=False, engine="openpyxl")
        return Response(buf.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'})
    def gen():
        src = parts[0] if parts else base
        for a in range(0, max(len(src), 1), 50000):
            yield _fmt_dates(src.iloc[a:a + 50000].copy()).to_csv(index=False, header=(a == 0))
    return Response(stream_with_context(gen()), mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'})


# ----------------------------------------------------------------------------- tasks
@lab.post("/dateparts")
def dateparts():
    j = request.get_json(); df, meta = _get(j["id"]); c = j["col"]
    if c not in meta["dates"]: raise ValueError("Pick a date/time column.")
    s = df[c]
    for name, v in (("year", s.dt.year), ("month", s.dt.month), ("day", s.dt.day), ("hour", s.dt.hour),
                    ("weekday", s.dt.day_name()), ("week", s.dt.isocalendar().week.astype("float").astype("Int64"))):
        df[f"{c}_{name}"] = v
    _store(meta["id"], df, meta)
    return jsonify(_describe(df, meta))


def _carbon_profile(df, meta, j):
    dc, wc, sc, tc = j["date_col"], j["wind"], j["solar"], j["total"]
    if dc not in meta["dates"]: raise ValueError("Pick a date/time column.")
    t = pd.DataFrame({"t": df[dc], "w": pd.to_numeric(df[wc], errors="coerce"), "s": pd.to_numeric(df[sc], errors="coerce"),
                      "tot": pd.to_numeric(df[tc], errors="coerce")}).dropna()
    t = t[t.tot > 0]
    if len(t) < 24 * 7: raise ValueError("Need at least a week of hourly rows.")
    share = ((t.w + t.s) / t.tot).clip(0, 1)
    h = t.t.dt.hour
    by_hour = (1 - share).groupby(h).mean().reindex(range(24))
    if by_hour.isna().any(): raise ValueError("The data must cover all 24 hours of the day.")
    factors = by_hour / by_hour.mean()
    return dict(factors=[round(float(v), 4) for v in factors], renewable_share_pct=[round(float(100 * v), 2) for v in share.groupby(h).mean().reindex(range(24))],
                rows_used=int(len(t)), from_=str(t.t.min()), to=str(t.t.max()),
                mean_renewable_share_pct=round(float(100 * share.mean()), 2),
                swing_pct=round(float(100 * (factors.max() - factors.min())), 1))


@lab.post("/carbon_profile")
def carbon_profile():
    j = request.get_json(); df, meta = _get(j["id"])
    res = _carbon_profile(df, meta, j)
    region = j.get("region", D.HOME)
    if region not in D.REGIONS: raise ValueError("Unknown region")
    if j.get("apply"):
        D.save_profile(region, dict(factors=res["factors"], source=meta["name"], rows=res["rows_used"], from_=res["from_"], to=res["to"],
                                    method="1 - (wind+solar)/total generation, mean by hour of day, normalised to mean 1"))
    return jsonify(dict(res, region=region, applied=bool(j.get("apply")), regions=list(D.REGIONS)))


@lab.get("/profiles")
def profiles(): return jsonify(profiles=D.profile_info(), regions=list(D.REGIONS), home=D.HOME)


@lab.post("/profiles/reset")
def profiles_reset():
    D.save_profile((request.get_json(silent=True) or {}).get("region", D.HOME), None)
    return jsonify(profiles=D.profile_info())
