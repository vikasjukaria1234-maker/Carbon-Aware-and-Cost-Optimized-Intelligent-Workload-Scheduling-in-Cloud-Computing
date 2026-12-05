# Data sources and assumptions (for the report)

## Real data (free, public)
| Item | Source | How it is used |
|---|---|---|
| Job log (188,041 jobs, 20 Nov – 5 Dec 2005) | LCG grid log in the Parallel Workloads Archive (Standard Workload Format; log provided by Hui Li, converted by D. Feitelson). File obtained from the CloudSim Plus repository (`src/test/resources/LCG.swf`). | Real submit times and runtimes. Each experiment samples a random 48 h window; jobs of 10 min – 12 h are kept (61 % of valid jobs are shorter than 10 min and are dropped; 35 % of all jobs are kept). All LCG jobs are single-core. |
| CPU utilisation traces | PlanetLab / CoMon traces, 5-minute samples, day 2011-03-03, 1,052 VMs (files from the CloudSim repository, `workload/planetlab`). | Each job gets one trace; actual energy per 15-min slot uses the real utilisation, while the scheduler only knows the trace mean. |
| Grid carbon intensity (gCO2/kWh) | Our World in Data energy dataset (Ember and Energy Institute data), `carbon_intensity_elec`, latest year (2025): India 670, Ireland 257, Sweden 35. | Annual mean per region. |
| Simulator | SimPy 4 (discrete-event). | Online arrivals; every VM's cores are a `simpy.Container`; each job is executed and measured. |

Rebuild: `tools/prepare_data.py`.

## Optional: real hourly carbon shape from uploaded grid data (Data Lab)
Upload a file with timestamp, wind, solar and total generation (for example the India hourly dataset on Mendeley, CC BY 4.0, source Grid-India) and press Apply.
Method: for each hour of the day, mean of 1 - (wind + solar) / total generation; divided by the mean over the 24 hours so the average factor is 1.
The scheduler then uses annual mean (OWID/Ember) x factor[local hour]. Limits to state in the report: only wind and solar count as clean (hydro and nuclear are
not credited), so this is a proxy for the daily shape, not measured carbon intensity; timestamps are treated as local time of the region; the file's date range
is not used (only the hour-of-day pattern). The profile is stored in `data/profile_carbon.json`; run `python experiments.py` afterwards to refresh results.

## Assumptions (state these in the report)
- Hourly shape of price: time-of-day tariff, cosine ±25 %, peak 19:00 local time in every region.
- Hourly shape of carbon intensity: region-specific cosine on top of the annual mean, so price and carbon do not move together inside a region: India ±15 % with peak 01:00 (trough 13:00, solar), Ireland ±20 % with peak 18:00, Sweden ±10 % with peak 08:00. The carbon shape can be replaced by the Data Lab profile above. The first version (one shared cosine, peak 20:00) is kept as `data.COUPLED = True` and reported as a robustness check.
- Electricity price per region: ₹8 (Mumbai), ₹22 (Dublin), ₹9 (Stockholm) per kWh are placeholders. Replace with tariffs you can cite.
- Deadlines do not exist in public traces: deadline = arrival + runtime + k × runtime (k = 2 by default, swept in experiments).
- Power: 37.5 W per core at peak, idle = 50 % of peak, linear in utilisation; no cooling overhead (PUE).
- 50 % of jobs may run outside the home region (Mumbai) to represent data-residency limits; no transfer cost or latency.
- Operator view of cost: cost = energy × electricity price. VM rental price is not included.
- VM pool: 7 VMs, 4–16 cores. Memory is not modelled (the log has no memory data).
- Scheduler is online and greedy: each job is placed on arrival using only earlier jobs.
- Score normalisation (`sim.NORM = "ref"`): cost and carbon of each option are divided by the job's reference value (started at arrival in the home region); waiting time is divided by the job's slack. The first version's per-decision min-max normalisation is kept as `sim.NORM = "minmax"`.
- Baselines `first_fit` and `perf_first` take the earliest feasible start over all allowed VMs (ties: list order or largest VM).

## Citations to include
- Parallel Workloads Archive: https://www.cs.huji.ac.il/labs/parallel/workload/
- Beloglazov & Buyya (2012), "Optimal online deterministic algorithms and adaptive heuristics for energy and performance efficient dynamic consolidation of virtual machines in Cloud data centers" – use of PlanetLab traces.
- Our World in Data energy dataset: https://github.com/owid/energy-data (Ember, Energy Institute)
- SimPy: https://simpy.readthedocs.io
