import json, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
r = json.load(open(sys.argv[1])); out = sys.argv[2]
BLUE, ORANGE, GRAY, INK, MUTED = "#257de0", "#f47230", "#7a7a7a", "#222222", "#666666"
plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
    "font.size": 7.5, "axes.labelsize": 7.5, "xtick.labelsize": 7, "ytick.labelsize": 7, "legend.fontsize": 6.8,
    "axes.edgecolor": MUTED, "axes.linewidth": 0.6, "xtick.color": MUTED, "ytick.color": MUTED,
    "axes.labelcolor": INK, "axes.spines.top": False, "axes.spines.right": False, "lines.linewidth": 1.4})
def grid(ax): ax.grid(True, color="#e5e5e5", linewidth=0.5); ax.set_axisbelow(True)

# Fig. 1: cost/carbon trade-off from the weight sweep, both normalisations
fig, ax = plt.subplots(figsize=(3.45, 2.15)); grid(ax)
for key, col, mk, ls, lab in (("weight_sweep", BLUE, "o", "-", "Reference normalisation (proposed)"),
                              ("weight_sweep_minmax", ORANGE, "s", "--", "Min-max normalisation (first version)")):
    pts = r[key]
    ax.plot([p["cost"][0] for p in pts], [p["carbon_kg"][0] for p in pts], ls, color=col, marker=mk, ms=3.6,
            mec="white", mew=0.6, label=lab)
for p in r["weight_sweep"]:
    off = {0.1: (-13, -7), 0.15: (-15, -7), 0.2: (-13, -7), 0.3: (-13, -7), 1: (-2, 5)}
    if p["carbon_share"] in off:
        ax.annotate(f"{p['carbon_share']:g}", (p["cost"][0], p["carbon_kg"][0]), textcoords="offset points",
                    xytext=off[p["carbon_share"]], fontsize=6.3, color=INK)
ax.set_xlabel("Electricity cost (INR, mean of 20 windows)"); ax.set_ylabel("Emissions (kg CO$_2$)")
ax.legend(frameon=False, loc="upper right")
fig.tight_layout(pad=0.3); fig.savefig(f"{out}/fig1_tradeoff.png", dpi=400, bbox_inches="tight", pad_inches=0.02); plt.close(fig)

# Fig. 2: (a) flexible share, (b) load
fig, (a, b) = plt.subplots(1, 2, figsize=(3.45, 1.75)); grid(a); grid(b)
fl = sorted(r["flex_sweep"], key=float); x = [100 * float(f) for f in fl]
y = [r["flex_sweep"][f]["weighted"]["carbon_red_vs_first_fit"][0] for f in fl]
e = [r["flex_sweep"][f]["weighted"]["carbon_red_vs_first_fit"][1] for f in fl]
a.errorbar(x, y, yerr=e, color=BLUE, marker="o", ms=3.4, mec="white", mew=0.5, capsize=1.5, elinewidth=0.6, label="Weighted")
a.plot([0, 100], [0, 100 * (1 - 35 / 670)], ls=":", color=GRAY, lw=1.1, label=r"Estimate $\varphi(1-I_S/I_H)$")
a.set_xlabel("Flexible jobs φ (%)"); a.set_ylabel("CO$_2$ reduction vs. first fit (%)")
a.set_xticks([0, 25, 50, 75, 100]); a.legend(frameon=False, loc="upper left", handlelength=1.6); a.set_title("(a)", fontsize=7.5)
ld = sorted(r["load_sweep"], key=int); xn = [int(n) for n in ld]
for k, col, mk, ls, lab in (("weighted", BLUE, "o", "-", "Weighted"), ("carbon_only", ORANGE, "s", "--", "Carbon-only")):
    b.errorbar(xn, [r["load_sweep"][n][k]["carbon_red_vs_first_fit"][0] for n in ld],
               yerr=[r["load_sweep"][n][k]["carbon_red_vs_first_fit"][1] for n in ld], color=col, marker=mk, ls=ls,
               ms=3.4, mec="white", mew=0.5, capsize=1.5, elinewidth=0.6, label=lab)
for n in ld:
    u = r["load_sweep"][n]["first_fit"]["utilization_pct"][0]
    b.annotate(f"{u:.0f}%", (int(n), 6), ha="center", fontsize=6, color=MUTED)
b.set_ylim(0, 60); b.set_xlim(200, 1300); b.set_xticks(xn); b.set_xlabel("Jobs per 48 h window"); b.set_title("(b)", fontsize=7.5)
b.legend(frameon=False, loc="upper right", handlelength=1.6)
fig.tight_layout(pad=0.3, w_pad=0.8); fig.savefig(f"{out}/fig2_flex_load.png", dpi=400, bbox_inches="tight", pad_inches=0.02); plt.close(fig)
print("ok")
