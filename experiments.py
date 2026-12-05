"""Batch experiments -> data/results.json (shown on the dashboard). Run:  python experiments.py [n_seeds]
Every number is mean +/- std over seeds; each seed = a different real 48 h window of the LCG log + a different job sample.
Totals are taken over the jobs that every compared scheduler completed (like-for-like), and reductions are paired per seed.

Experiments
  main           5 schedulers, 300 jobs, 50 % flexible, slack k = 2
  decomposition  where the saving comes from: home-region earliest start vs time shifting only, region shifting only, both
  weight_sweep   cost/carbon trade-off as the carbon share of the weights grows (delay weight fixed), both normalisations
  flex_sweep     share of jobs allowed to leave the home region
  load_sweep     number of jobs per 48 h window (raises utilisation, so the clean region can fill up)
  slack_sweep    deadline slack k
  coupled        main comparison with the first-version grid model (price and carbon share one daily shape)
  time_only      main schedulers with no flexible jobs (kept for the dashboard)
"""
import json, os, sys
import numpy as np
from scipy.stats import wilcoxon
import sim
import data as D

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "results.json")
SEEDS = int(sys.argv[1]) if len(sys.argv) > 1 else 20
W = sim.WEIGHTS_DEFAULT


def ms(a): return [round(float(np.mean(a)), 3), round(float(np.std(a)), 3)]


def batch(kinds, weights=W, bases=("first_fit", "perf_first"), **kw):
    """Run `kinds` over SEEDS job sets; per-scheduler mean/std of metrics and paired % reduction vs each base in `bases`."""
    rows = {k: [] for k in kinds}
    for s in range(SEEDS):
        jobs = sim.make_jobs(seed=s, **kw)
        _, c = sim.run_all(jobs, weights, kinds)
        for k in kinds: rows[k].append(c[k])
    out = {}
    for k in kinds:
        g = lambda f: [r[f] for r in rows[k]]
        out[k] = dict(cost=ms(g("cost")), carbon_kg=ms(g("carbon_kg")), avg_wait_h=ms(g("avg_wait_h")),
                      avg_turnaround_h=ms(g("avg_turnaround_h")), unschedulable=ms(g("unschedulable")),
                      utilization_pct=ms(g("utilization_pct")), common_jobs=ms(g("common_jobs")),
                      region_share_pct={r: round(float(np.mean([x["region_share_pct"].get(r, 0) for x in rows[k]])), 1)
                                        for r in D.REGIONS})
        for base in bases:
            if base in rows and base != k:
                red = lambda f: [100 * (b[f] - r[f]) / b[f] for r, b in zip(rows[k], rows[base]) if b[f]]
                out[k][f"cost_red_vs_{base}"] = ms(red("cost")); out[k][f"carbon_red_vs_{base}"] = ms(red("carbon_kg"))
                a, b = np.array(g("carbon_kg")), np.array([r["carbon_kg"] for r in rows[base]])
                out[k][f"carbon_lower_seeds_vs_{base}"] = int((a < b).sum())
                out[k][f"carbon_wilcoxon_p_vs_{base}"] = float(wilcoxon(a, b).pvalue) if np.any(a != b) else 1.0
    return out


def sweep_weights(w_delay=0.1, ratios=(0, .025, .05, .075, .1, .125, .15, .2, .3, .5, .7, 1)):
    out = []
    for r in ratios:
        w = ((1 - w_delay) * (1 - r), (1 - w_delay) * r, w_delay)
        m = batch(["first_fit", "weighted"], weights=w, bases=("first_fit",))["weighted"]
        out.append(dict(w=[round(x, 4) for x in w], carbon_share=r,
                        **{k: m[k] for k in ("cost", "carbon_kg", "avg_wait_h", "unschedulable",
                                             "cost_red_vs_first_fit", "carbon_red_vs_first_fit")}))
    return out


def main():
    res = dict(seeds=SEEDS, default_weights=W, norm=sim.NORM,
               config=dict(n_jobs=300, window_h=48, slack_k=2.0, flex=0.5),
               carbon_profile_regions=sorted(D.profile_info()))
    print("main comparison ...")
    res["main"] = batch(sim.SCHEDULERS)
    print("decomposition (time vs region shifting) ...")
    res["decomposition"] = batch(["first_fit_home", "carbon_only_home", "carbon_only_now", "carbon_only",
                                  "weighted_home", "weighted_now", "weighted"], bases=("first_fit_home",))
    print("weight sweep ...")
    res["weight_sweep"] = sweep_weights()
    sim.NORM = "minmax"; res["weight_sweep_minmax"] = sweep_weights(); sim.NORM = "ref"
    print("flexibility sweep ...")
    res["flex_sweep"] = {str(f): batch(["first_fit", "weighted"], bases=("first_fit",), flex=f) for f in (0, .25, .5, .75, 1)}
    print("load sweep ...")
    res["load_sweep"] = {str(n): batch(["first_fit", "carbon_only", "weighted"], bases=("first_fit",), n=n)
                         for n in (300, 600, 900, 1200)}
    print("deadline slack sweep ...")
    res["slack_sweep"] = {str(k): batch(["first_fit", "weighted"], bases=("first_fit",), slack_k=k)
                          for k in (0.25, 0.5, 1, 2, 4, 8)}
    print("coupled grid model (robustness) ...")
    D.COUPLED = True; res["coupled"] = batch(sim.SCHEDULERS); D.COUPLED = False
    print("no flexible jobs (dashboard table) ...")
    res["time_only"] = batch(sim.SCHEDULERS, flex=0.0)
    json.dump(res, open(OUT, "w"), indent=1)
    print("saved", OUT)
    p = lambda m, k: f"{m[k][0]:.1f} ± {m[k][1]:.1f}"
    print("\nMAIN (flex 50%, slack 2x runtime) | cost Rs | CO2 kg | cost red vs first-fit % | CO2 red vs first-fit %")
    for k, v in res["main"].items():
        print(f"{k:12s} {p(v,'cost'):>16} {p(v,'carbon_kg'):>14} {p(v,'cost_red_vs_first_fit') if 'cost_red_vs_first_fit' in v else '-':>16} "
              f"{p(v,'carbon_red_vs_first_fit') if 'carbon_red_vs_first_fit' in v else '-':>16}")


if __name__ == "__main__":
    main()
