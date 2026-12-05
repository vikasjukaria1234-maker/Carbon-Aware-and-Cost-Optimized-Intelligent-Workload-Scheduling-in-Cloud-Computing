"""GreenSched v2 - carbon-aware & cost-optimised scheduler on REAL traces with a SimPy simulator.
Run:  pip install -r requirements.txt && python app.py   ->  http://127.0.0.1:5000
Batch experiments:  python experiments.py   (writes data/results.json, shown on the Experiments tab)
"""
import json, math, os, sqlite3
import numpy as np
from flask import Flask, jsonify, render_template, request

import data as D
import sim
from datalab import lab

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024   # uploads up to 300 MB
app.register_blueprint(lab)
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "scheduler.db")
CUSTOM = []          # jobs added from the Submit tab (included in the next run)
LAST = {}            # last run: records per scheduler


def db():
    con = sqlite3.connect(DB); con.row_factory = sqlite3.Row; return con


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS decisions(scheduler TEXT, job TEXT, vm TEXT, region TEXT, arrival INT,
                     start INT, runtime_h REAL, deadline INT, flexible INT, est_cost REAL, cost REAL, carbon_g REAL,
                     wait_h REAL, status TEXT)""")


def save(results):
    with db() as c:
        c.execute("DELETE FROM decisions")
        for k, (recs, _) in results.items():
            c.executemany("INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
                (k, r["job"], r.get("vm"), r.get("region"), r["arrival"], r.get("start"), r["runtime_h"], r["deadline"],
                 int(r["flexible"]), r.get("est_cost"), r.get("cost"), r.get("carbon"), r.get("wait_h"), r["status"])
                for r in recs])


@app.route("/")
def index(): return render_template("index.html", labels=sim.LABELS)


@app.post("/api/run")
def api_run():
    j = request.get_json(silent=True) or {}
    a, b, g = (float(j.get(k, v)) for k, v in (("alpha", .4), ("beta", .4), ("gamma", .2)))
    s = (a + b + g) or 1
    w = (a / s, b / s, g / s)
    jobs = sim.make_jobs(seed=int(j.get("seed", 1)), n=int(j.get("n", 300)), slack_k=float(j.get("slack_k", 2.0)),
                         flex=float(j.get("flex", 0.5)))
    for c in CUSTOM:   # user-submitted jobs (arrival/deadline in hours since window start)
        L = max(1, math.ceil(c["runtime"] * 4)); arr = int(c["arrival"] * 4)
        jobs.append(sim.Job(10_000 + len(jobs), c["name"], arr, L, max(int(c["deadline"] * 4), arr + L), int(c["cores"]),
                            np.full(L, c["util"]), bool(c["flexible"]), float(c["util"])))
    jobs.sort(key=lambda x: (x.arrival, x.id))
    results, cmp = sim.run_all(jobs, w)
    LAST.clear(); LAST.update({k: v[0] for k, v in results.items()}); save(results)
    return jsonify(compare=cmp, summary={k: v[1] for k, v in results.items()}, weights=w, n_jobs=len(jobs))


@app.get("/api/decisions")
def api_decisions():
    k = request.args.get("scheduler", "weighted")
    with db() as c: return jsonify([dict(r) for r in c.execute("SELECT * FROM decisions WHERE scheduler=? ORDER BY arrival", (k,))])


@app.post("/api/submit")
def api_submit():
    j = request.get_json()
    arr, rt, dl = float(j["arrival"]), float(j["runtime"]), float(j["deadline"])
    if dl < arr + rt: return jsonify(error="Deadline must be at least arrival + runtime."), 400
    CUSTOM.append(dict(name=j.get("name") or "custom-job", cores=int(j["cores"]), runtime=rt, arrival=arr, deadline=dl,
                       util=float(j.get("util", 0.3)), flexible=bool(j.get("flexible", True))))
    return jsonify(ok=True, queued=len(CUSTOM))


@app.post("/api/clear_custom")
def api_clear(): CUSTOM.clear(); return jsonify(ok=True)


@app.get("/api/grid")
def api_grid():
    T = 48 * 4; price, carbon = D.grid_series(T)
    means, years = D.carbon_means()
    h = lambda a: [round(float(x), 1) for x in a[::4]]
    return jsonify(price={r: h(v) for r, v in price.items()}, carbon={r: h(v) for r, v in carbon.items()},
                   regions={r: dict(country=c["country"], annual_gco2=means[c["country"]], year=years[c["country"]], price=c["price"])
                            for r, c in D.REGIONS.items()},
                   vms=[dict(id=v[0], region=v[1], cores=v[2]) for v in D.VMS],
                   profiles={r: dict(source=p["source"], rows=p["rows"]) for r, p in D.profile_info().items()})


@app.get("/api/experiments")
def api_exp():
    p = os.path.join(HERE, "data", "results.json")
    if not os.path.exists(p): return jsonify(error="Run: python experiments.py"), 404
    r = json.load(open(p))
    r["stale"] = sorted(D.profile_info()) != sorted(r.get("carbon_profile_regions", []))   # results made with a different carbon shape
    return jsonify(r)


if __name__ == "__main__":
    init_db()
    app.run(debug=False)
