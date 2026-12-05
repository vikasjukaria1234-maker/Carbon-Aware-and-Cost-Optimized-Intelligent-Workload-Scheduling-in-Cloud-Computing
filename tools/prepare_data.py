"""Rebuild data/ from the public sources (needs git + internet). Already done once; kept for reproducibility.
  git clone --depth 1 https://github.com/cloudsimplus/cloudsimplus   -> src/test/resources/LCG.swf
  git clone --depth 1 https://github.com/Cloudslab/cloudsim          -> planetlab/20110303/*
  curl https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv
Usage: python tools/prepare_data.py LCG.swf PLANETLAB_DAY_DIR owid-energy-data.csv
"""
import csv, glob, gzip, os, sys
swf, pl_dir, owid = sys.argv[1:4]
out = os.path.join(os.path.dirname(__file__), "..", "data")
rows = []
for l in open(swf):
    if l.startswith(";"): continue
    f = l.split(); sub, run, procs, req = float(f[1]), float(f[3]), int(f[4]), float(f[8])
    if run > 0 and procs > 0: rows.append((int(sub), int(run), procs, int(req)))
with gzip.open(f"{out}/lcg_jobs.csv.gz", "wt") as o:
    w = csv.writer(o); w.writerow(["submit_s", "runtime_s", "procs", "requested_s"]); w.writerows(rows)
with gzip.open(f"{out}/planetlab_util.csv.gz", "wt") as o:
    for f in sorted(glob.glob(pl_dir + "/*")):
        v = open(f).read().split()
        if v: o.write(os.path.basename(f) + "," + ",".join(v) + "\n")
keep = {"India", "Ireland", "Sweden", "Singapore", "United States", "Germany"}
with open(f"{out}/carbon_intensity_owid.csv", "w") as o:
    w = csv.writer(o); w.writerow(["country", "year", "gco2_per_kwh"])
    for x in csv.DictReader(open(owid)):
        if x["country"] in keep and x["carbon_intensity_elec"] and int(x["year"]) >= 2015:
            w.writerow([x["country"], x["year"], x["carbon_intensity_elec"]])
