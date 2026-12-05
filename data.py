"""Real-data loaders. REAL = from public datasets; ASSUMED = our modelling choice (see DATA_SOURCES.md)."""
import csv, gzip, json, os
from functools import lru_cache
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
D = lambda f: os.path.join(HERE, "data", f)
SLOT_S = 900            # 15-minute scheduling slot
SLOTS_PER_H = 4

# ---- REGIONS: country (for REAL carbon intensity), UTC offset (REAL), electricity price Rs/kWh (ASSUMED placeholder)
REGIONS = {
    "Mumbai (India)":     dict(country="India",   tz=5.5, price=8.0),
    "Dublin (Ireland)":   dict(country="Ireland", tz=0.0, price=22.0),
    "Stockholm (Sweden)": dict(country="Sweden",  tz=1.0, price=9.0),
}
HOME = "Mumbai (India)"
# (id, region, cores)   -- capacity is ASSUMED; AWS-like small/medium/large shapes
VMS = [("vm1", "Mumbai (India)", 4), ("vm2", "Mumbai (India)", 8), ("vm3", "Mumbai (India)", 16),
       ("vm4", "Dublin (Ireland)", 8), ("vm5", "Dublin (Ireland)", 16),
       ("vm6", "Stockholm (Sweden)", 8), ("vm7", "Stockholm (Sweden)", 16)]
# ---- power model (ASSUMED): ~37.5 W per core at peak, idle draws half of peak (linear utilisation model)
W_CORE_KW = 0.0375
IDLE_FRAC = 0.5
# ---- diurnal shapes on top of the real annual mean (ASSUMED, see DATA_SOURCES.md)
# Price: time-of-day tariff, +/-25 %, peak 19:00 local in every region.
# Carbon: region-specific shape, so price and carbon no longer move together inside a region:
#   India   +/-15 %, peak 01:00 (coal at night, solar trough around 13:00)
#   Ireland +/-20 %, peak 18:00 (gas covers the evening demand peak)
#   Sweden  +/-10 %, peak 08:00 (hydro/nuclear grid, small morning peak)
PRICE_AMP, PRICE_PEAK_H = 0.25, 19.0
CARBON_SHAPE = {"Mumbai (India)": (0.15, 1.0), "Dublin (Ireland)": (0.20, 18.0), "Stockholm (Sweden)": (0.10, 8.0)}
# COUPLED=True restores the first version of the model (price and carbon share one cosine, +/-25 % / +/-20 %, peak 20:00);
# kept as a robustness check in experiments.py.
COUPLED = False
CARBON_AMP, PEAK_LOCAL_H = 0.20, 20.0     # used only when COUPLED is True


@lru_cache(None)
def carbon_means(year=None):
    """REAL: annual grid carbon intensity (gCO2/kWh) per country, Our World in Data / Ember. Latest year if None."""
    best = {}
    for r in csv.DictReader(open(D("carbon_intensity_owid.csv"))):
        y = int(r["year"])
        if (year is None or y == year) and (r["country"] not in best or y > best[r["country"]][0]):
            best[r["country"]] = (y, float(r["gco2_per_kwh"]))
    return {c: v for c, (y, v) in best.items()}, {c: y for c, (y, v) in best.items()}


def diurnal(slots, tz, amp, peak_h=None):
    peak_h = PEAK_LOCAL_H if peak_h is None else peak_h
    h_local = (np.arange(slots) / SLOTS_PER_H + tz) % 24
    return 1 + amp * np.cos(2 * np.pi * (h_local - peak_h) / 24)


PROFILE_FILE = D("profile_carbon.json")   # written by the Data Lab: hour-of-day carbon factors derived from real grid data
_pcache = {"mtime": None, "data": {}}


def _profiles():
    try:
        m = os.path.getmtime(PROFILE_FILE)
    except OSError:
        _pcache.update(mtime=None, data={}); return {}
    if m != _pcache["mtime"]:
        _pcache.update(mtime=m, data=json.load(open(PROFILE_FILE)))
    return _pcache["data"]


def profile_info():
    """{region: {factors, source, rows, from_, to, method}} for regions whose carbon shape comes from uploaded real data."""
    return {r: p for r, p in _profiles().items() if r in REGIONS}


def save_profile(region, profile):
    cur = dict(_profiles())
    if profile is None: cur.pop(region, None)
    else: cur[region] = profile
    if cur: json.dump(cur, open(PROFILE_FILE, "w"))
    elif os.path.exists(PROFILE_FILE): os.remove(PROFILE_FILE)
    _pcache["mtime"] = None


def carbon_shape(region, T):
    """Per-slot multiplier on the annual mean: the real hour-of-day profile if one was applied, else the assumed cosine."""
    p = _profiles().get(region)
    tz = REGIONS[region]["tz"]
    if p:
        hour = np.floor((np.arange(T) / SLOTS_PER_H + tz) % 24).astype(int)
        return np.array(p["factors"])[hour]
    if COUPLED:
        return diurnal(T, tz, CARBON_AMP)
    amp, peak = CARBON_SHAPE[region]
    return diurnal(T, tz, amp, peak)


def grid_series(T):
    """price[region] (Rs/kWh) and carbon[region] (gCO2/kWh) per slot; slot 0 = 00:00 UTC."""
    means, _ = carbon_means()
    ppk = PEAK_LOCAL_H if COUPLED else PRICE_PEAK_H
    price = {r: c["price"] * diurnal(T, c["tz"], PRICE_AMP, ppk) for r, c in REGIONS.items()}
    carbon = {r: means[c["country"]] * carbon_shape(r, T) for r, c in REGIONS.items()}
    return price, carbon


@lru_cache(None)
def lcg():
    """REAL: LCG grid job log (188k jobs, Nov-Dec 2005). Columns: submit_s, runtime_s, procs, requested_s."""
    with gzip.open(D("lcg_jobs.csv.gz"), "rt") as f:
        next(f)
        return np.array([[float(x) for x in l.split(",")] for l in f])


@lru_cache(None)
def planetlab():
    """REAL: PlanetLab CPU utilisation (%) per VM, 5-min samples, 1 day (CoMon project, via CloudSim)."""
    out = []
    with gzip.open(D("planetlab_util.csv.gz"), "rt") as f:
        for l in f:
            v = l.strip().split(",")[1:]
            a = np.array(v, float)
            if len(a) >= 3: out.append(a[: len(a) // 3 * 3].reshape(-1, 3).mean(axis=1) / 100)  # -> 15-min means
    return out
