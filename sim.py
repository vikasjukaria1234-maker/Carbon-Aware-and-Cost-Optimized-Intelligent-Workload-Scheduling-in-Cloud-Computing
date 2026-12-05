"""Online discrete-event cloud simulation (SimPy) + schedulers.

Jobs come from the REAL LCG grid log (arrival time, runtime); their CPU behaviour comes from REAL PlanetLab
utilisation traces; grid carbon intensity per country is REAL (OWID/Ember). The scheduler decides each job
*at its arrival time* knowing only jobs that arrived earlier (online). SimPy then executes every job on its
VM (cores are a simpy.Container) and measures the actual energy, cost and carbon slot by slot.
"""
import math
from dataclasses import dataclass
import numpy as np
import simpy
from numpy.lib.stride_tricks import sliding_window_view

import data as D

SCHEDULERS = ["perf_first", "first_fit", "cost_only", "carbon_only", "weighted"]
# Variants used to separate the two sources of saving (same job set, same capacity). Any scheduler name may carry a suffix:
#   <kind>_home : every job stays in the home region (no region shifting)      e.g. first_fit_home, weighted_home
#   <kind>_now  : a job starts at the earliest feasible slot of the chosen VM   e.g. weighted_now (region shifting only)
VARIANTS = ["first_fit_home", "carbon_only_home", "carbon_only_now", "weighted_home", "weighted_now"]
LABELS = {"perf_first": "Earliest start, largest VM (baseline)", "first_fit": "Earliest start, first fit (baseline)",
          "cost_only": "Cost-only", "carbon_only": "Carbon-only", "weighted": "Proposed weighted (α,β,γ)",
          "first_fit_home": "Earliest start, home region only", "carbon_only_home": "Carbon-only, time shifting only",
          "carbon_only_now": "Carbon-only, region shifting only", "weighted_home": "Weighted, time shifting only",
          "weighted_now": "Weighted, region shifting only"}


def _split(kind):
    for suf in ("_home", "_now"):
        if kind.endswith(suf): return kind[: -len(suf)], suf
    return kind, ""
WEIGHTS_DEFAULT = (0.4, 0.4, 0.2)
# Normalisation of the score terms.
#   "ref"    : cost and carbon divided by the job's reference value (run at arrival in the home region), waiting time divided
#              by the job's slack. The weights then trade relative changes against each other.  (default)
#   "minmax" : min-max over the feasible options of one decision (first version; kept for comparison).
NORM = "ref"


@dataclass
class Job:
    id: int
    name: str
    arrival: int       # slot
    L: int             # runtime in slots
    deadline: int      # slot by which the job must be finished
    cores: int
    util: np.ndarray   # REAL PlanetLab utilisation per slot (cycled)
    flexible: bool     # may run outside the home region (data-residency assumption)
    util_mean: float   # expected utilisation the scheduler knows (mean of the whole trace); actual slots vary


def make_jobs(seed=0, n=300, window_h=48, slack_k=2.0, flex=0.5, min_run_s=600, max_run_s=43200):
    """Sample n real LCG jobs from a random 48h window. Deadline = arrival + runtime + ceil(slack_k*runtime)  (ASSUMED:
    the trace has no deadlines). Jobs shorter than 10 min or longer than 12 h are dropped."""
    rng = np.random.default_rng(seed)
    J = D.lcg()
    day = int(rng.integers(0, int(J[:, 0].max() // 86400) - 1))
    t0 = day * 86400
    m = (J[:, 0] >= t0) & (J[:, 0] < t0 + window_h * 3600) & (J[:, 1] >= min_run_s) & (J[:, 1] <= max_run_s)
    W = J[m]
    idx = np.sort(rng.choice(len(W), size=min(n, len(W)), replace=False))
    pl = D.planetlab()
    jobs = []
    for i, k in enumerate(idx):
        sub, run, procs, _ = W[k]
        arrival = int((sub - t0) // D.SLOT_S)
        L = max(1, math.ceil(run / D.SLOT_S))
        u_full = pl[int(rng.integers(len(pl)))]
        u = np.resize(np.roll(u_full, int(rng.integers(len(u_full)))), L)
        jobs.append(Job(i, f"job-{i+1:03d}", arrival, L, arrival + L + math.ceil(slack_k * L), int(procs), u,
                        bool(rng.random() < flex), float(u_full.mean())))
    jobs.sort(key=lambda j: (j.arrival, j.id))
    return jobs


class World:
    def __init__(self, jobs):
        self.T = max(j.deadline for j in jobs) + 2
        self.price, self.carbon = D.grid_series(self.T)
        z = np.zeros(1)
        self.cp = {r: np.concatenate([z, np.cumsum(v)]) for r, v in self.price.items()}
        self.cc = {r: np.concatenate([z, np.cumsum(v)]) for r, v in self.carbon.items()}


def _kwh_slot(cores, u):
    return cores * D.W_CORE_KW * (D.IDLE_FRAC + (1 - D.IDLE_FRAC) * u) * (D.SLOT_S / 3600)


def _options(job, vi, U, world):
    """All feasible start slots on VM vi, with estimated cost / carbon / turnaround. None if none fit."""
    _, region, cap = D.VMS[vi]
    if job.cores > cap or job.deadline - job.L < job.arrival: return None
    seg = U[vi, job.arrival:job.deadline]
    ok = sliding_window_view(seg, job.L).max(axis=1) + job.cores <= cap
    st = job.arrival + np.nonzero(ok)[0]
    if st.size == 0: return None
    e = _kwh_slot(job.cores, job.util_mean)
    cost = e * (world.cp[region][st + job.L] - world.cp[region][st])
    carb = e * (world.cc[region][st + job.L] - world.cc[region][st])
    wait = (st - job.arrival).astype(float)                 # slots of waiting before the start
    return st, cost, carb, wait


def _reference(job, world):
    """Estimated cost and carbon of the job started at its arrival in the home region (capacity ignored)."""
    e = _kwh_slot(job.cores, job.util_mean); a, b = job.arrival, job.arrival + job.L
    return e * (world.cp[D.HOME][b] - world.cp[D.HOME][a]), e * (world.cc[D.HOME][b] - world.cc[D.HOME][a])


def _allowed(job, suffix=""):
    home_only = suffix == "_home" or not job.flexible
    return [i for i, v in enumerate(D.VMS) if not home_only or v[1] == D.HOME]


def decide(kind, job, U, world, weights):
    """-> (vm_index, start_slot, score|None) or None when the deadline cannot be met."""
    kind, suffix = _split(kind)
    allowed = _allowed(job, suffix)
    if kind in ("perf_first", "first_fit"):
        # carbon- and cost-agnostic baselines: the earliest feasible start over all allowed VMs;
        # ties go to the largest VM (perf_first) or to the first VM in list order (first_fit)
        best = None
        for vi in allowed:
            o = _options(job, vi, U, world)
            if o is None: continue
            key = (int(o[0][0]), -D.VMS[vi][2] if kind == "perf_first" else vi)
            if best is None or key < best[0]: best = (key, vi)
        return None if best is None else (best[1], best[0][0], None)
    w = {"cost_only": (1, 0, 0), "carbon_only": (0, 1, 0)}.get(kind, weights)
    vis, sts, cs, cb, wt = [], [], [], [], []
    for vi in allowed:
        o = _options(job, vi, U, world)
        if o is None: continue
        if suffix == "_now": o = tuple(x[:1] for x in o)             # no waiting by choice: earliest slot on this VM only
        vis.append(np.full(o[0].size, vi)); sts.append(o[0]); cs.append(o[1]); cb.append(o[2]); wt.append(o[3])
    if not vis: return None
    vis, sts, cs, cb, wt = map(np.concatenate, (vis, sts, cs, cb, wt))
    if NORM == "minmax":
        nz = lambda a: np.zeros_like(a) if a.max() == a.min() else (a - a.min()) / (a.max() - a.min())
        sc = w[0] * nz(cs) + w[1] * nz(cb) + w[2] * nz(wt)
    else:
        c_ref, k_ref = _reference(job, world)
        slack = max(1, job.deadline - job.L - job.arrival)
        sc = w[0] * cs / c_ref + w[1] * cb / k_ref + w[2] * wt / slack
    i = int(np.argmin(sc))
    return int(vis[i]), int(sts[i]), float(sc[i])


def run(kind, jobs, weights=WEIGHTS_DEFAULT):
    """Run one scheduler over the job list in a SimPy environment. Returns (per-job records, summary)."""
    world = World(jobs)
    env = simpy.Environment()
    caps = [simpy.Container(env, init=v[2], capacity=v[2]) for v in D.VMS]
    U = np.zeros((len(D.VMS), world.T), dtype=int)           # reservation ledger (cores per VM per slot)
    rec = {}

    def execute(env, job, vi, start, est):
        yield env.timeout(start - env.now)
        t_req = env.now
        yield caps[vi].get(job.cores)
        wait = env.now - t_req
        region = D.VMS[vi][1]
        cost = carb = kwh = 0.0
        for k in range(job.L):
            e = _kwh_slot(job.cores, job.util[k])           # actual (not average) utilisation this slot
            kwh += e; cost += e * world.price[region][start + k]; carb += e * world.carbon[region][start + k]
            yield env.timeout(1)
        yield caps[vi].put(job.cores)
        rec[job.id].update(status="done", cost=cost, carbon=carb, kwh=kwh, end=env.now, cap_wait=wait,
                           deadline_met=env.now <= job.deadline)

    def arrivals(env):
        for job in jobs:
            yield env.timeout(job.arrival - env.now)
            res = decide(kind, job, U, world, weights)       # online: only earlier jobs are in U
            base = dict(job=job.name, arrival=job.arrival, runtime_h=job.L / 4, deadline=job.deadline, flexible=job.flexible)
            if res is None:
                rec[job.id] = dict(base, status="unschedulable"); continue
            vi, start, score = res
            U[vi, start:start + job.L] += job.cores
            e = _kwh_slot(job.cores, job.util_mean); region = D.VMS[vi][1]
            rec[job.id] = dict(base, status="scheduled", vm=D.VMS[vi][0], region=region, start=start, score=score,
                               wait_h=(start - job.arrival) / 4,
                               est_cost=e * (world.cp[region][start + job.L] - world.cp[region][start]),
                               est_carbon=e * (world.cc[region][start + job.L] - world.cc[region][start]))
            env.process(execute(env, job, vi, start, None))

    env.process(arrivals(env))
    env.run()
    return list(rec.values()), summarise(list(rec.values()), jobs)


def summarise(recs, jobs):
    done = [r for r in recs if r["status"] == "done"]
    n = len(recs)
    if not done: return dict(jobs=n, done=0, unschedulable=n)
    cost = sum(r["cost"] for r in done); carb = sum(r["carbon"] for r in done) / 1000  # kg
    est = sum(r["est_cost"] for r in done)
    cores = {j.name: j.cores for j in jobs}
    ch = {}
    for r in done: ch[r["region"]] = ch.get(r["region"], 0) + r["runtime_h"] * cores[r["job"]]
    tot = sum(ch.values())
    span = max(r["end"] for r in done)
    cap_slots = sum(v[2] for v in D.VMS) * span
    used_slots = sum(r["runtime_h"] * 4 * cores[r["job"]] for r in done)
    return dict(jobs=n, done=len(done), unschedulable=n - len(done),
                cost=round(float(cost), 2), carbon_kg=round(float(carb), 3), kwh=round(float(sum(r["kwh"] for r in done)), 2),
                avg_wait_h=round(float(np.mean([r["wait_h"] for r in done])), 3),
                avg_turnaround_h=round(float(np.mean([r["wait_h"] + r["runtime_h"] for r in done])), 3),
                deadline_misses=sum(not r["deadline_met"] for r in done),
                capacity_conflicts=sum(r["cap_wait"] > 0 for r in done),
                utilization_pct=round(100 * used_slots / cap_slots, 1),
                est_cost_error_pct=round(float(100 * (est - cost) / cost), 2) if cost else 0,
                region_share_pct={k: round(100 * v / tot, 1) for k, v in ch.items()})


def compare(results, jobs):
    """results: {scheduler: (records, summary)}. Totals over the jobs that EVERY scheduler completed, so the
    comparison is like-for-like (schedulers may fail different jobs). Also returns each one's own failures."""
    common = set.intersection(*[{r["job"] for r in recs if r["status"] == "done"} for recs, _ in results.values()])
    out = {}
    for k, (recs, summ) in results.items():
        d = [r for r in recs if r["status"] == "done" and r["job"] in common]
        out[k] = dict(common_jobs=len(d), unschedulable=summ["unschedulable"],
                      cost=round(float(sum(r["cost"] for r in d)), 2),
                      carbon_kg=round(float(sum(r["carbon"] for r in d)) / 1000, 3),
                      avg_wait_h=round(float(np.mean([r["wait_h"] for r in d])), 3) if d else 0,
                      avg_turnaround_h=round(float(np.mean([r["wait_h"] + r["runtime_h"] for r in d])), 3) if d else 0,
                      deadline_misses=summ["deadline_misses"], utilization_pct=summ["utilization_pct"],
                      region_share_pct=summ["region_share_pct"], est_cost_error_pct=summ["est_cost_error_pct"])
    return out


def run_all(jobs, weights=WEIGHTS_DEFAULT, kinds=SCHEDULERS):
    results = {k: run(k, jobs, weights) for k in kinds}
    return results, compare(results, jobs)
