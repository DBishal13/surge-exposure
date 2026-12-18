"""Journal figures for paper/manuscript (SI units, white background, no titles).

Builds every figure from the committed analysis outputs (no network access):

  figure1_study_area     block-group map of mean Category 1 MOM depth and Ian claim rate,
                         with the USGS high-water marks
  figure2_units          mean MOM depth vs claim rate / damage ratio at three unit sizes,
                         with depth-class means
  figure3_categories     MOM categories vs high-water marks, and block-group correlations
  figure4_dose_response  pooled claim rate by depth class, and the binomial model
  figure5_flood_zone     Pearson and Spearman by flood zone and take-up, all three units
  figure6_hwm_by_area    high-water marks (above MHHW and above ground) by area, against NHC's
                         reported inundation ranges for Ian
  figure7_error_maps     where Category 1 MOM and interpolated water miss the marks
  figure8_robustness     inclusion thresholds and normalised vs raw outcomes

Each figure is written as PNG (300 dpi, used by manuscript.tex) and PDF (vector, for
the journal). Run scripts/review_robustness.py first; figures 4, 5 and 8 read its output.

Depths are converted from feet (the native unit of SLOSH MOM classes and USGS marks) to
metres. Correlations are unit-free and are read from the results files unchanged.

The house font is Fira Sans; matplotlib falls back to DejaVu Sans where it is missing.
The Lee County outline in figures 1 and 7 needs the 2020 TIGER/Line block-group file
that validate_units.py reads; without it the maps are drawn without the outline.

    python scripts/review_robustness.py
    python scripts/plot_journal_figures.py
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "paper" / "data"
OUT = ROOT / "paper" / "manuscript" / "figures"
TIGER_2020_BG = ROOT / "data" / "raw" / "tiger" / "tl_2020_12_bg.zip"

FT_TO_M = 0.3048
MIN_POLICIES, MIN_BUILDINGS, MIN_DAMAGE_CLAIMS = 20, 50, 5
SEED = 42

# ---------------------------------------------------------------- house style
# Three categorical slots, checked for colour-vision deficiency over all pairs on
# white: worst deutan dE 11.0, worst normal-vision dE 18.3, all >= 3:1 contrast.
SEA, EMBER, KELP = "#0b6fb0", "#e4572e", "#2a9d7a"
INK, MUTED, RULE, LAND, PANEL = "#1c2430", "#5b6573", "#dfe3e8", "#c9ced6", "#f3f5f7"
WIDTH = 7.2  # inches; Copernicus full text width is about 17 cm

DEPTH_CMAP = LinearSegmentedColormap.from_list(
    "depth", ["#eef4f1", "#bfe0dc", "#5fb3c4", "#1f7bb0", "#163f7a", "#0d1f45"])
RATE_CMAP = LinearSegmentedColormap.from_list(
    "rate", ["#fbf4ea", "#f7d3a6", "#f0995e", "#d9572f", "#9e2a1e", "#5c1410"])
ERROR_CMAP = LinearSegmentedColormap.from_list(  # sea = too low, grey = right, ember = too high
    "error", ["#08457a", "#4f93c9", "#e9ecef", "#ee8a63", "#a8321a"])

plt.rcParams.update({
    "font.family": ["Fira Sans", "DejaVu Sans"],
    "font.size": 8,
    "axes.labelsize": 7.5,
    "axes.edgecolor": MUTED,
    "axes.linewidth": 0.6,
    "axes.labelcolor": INK,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "xtick.labelcolor": INK,
    "ytick.labelcolor": INK,
    "xtick.labelsize": 6.8,
    "ytick.labelsize": 6.8,
    "xtick.major.size": 2.5,
    "ytick.major.size": 2.5,
    "xtick.major.width": 0.6,
    "ytick.major.width": 0.6,
    "legend.fontsize": 6.6,
    "legend.frameon": False,
    "text.color": INK,
    "savefig.facecolor": "white",
    "pdf.fonttype": 42,
})


def _style(ax, grid: str | None = "y") -> None:
    """Detached spines and a hairline grid."""
    for side in ("left", "bottom"):
        ax.spines[side].set_position(("outward", 3))
    if grid:
        ax.grid(axis=grid, color=RULE, linewidth=0.6)
    ax.set_axisbelow(True)


def _panel(ax, tag: str, title: str, sub: str | None = None) -> None:
    """Bold panel letter, regular title, optional muted second line, all above the axes."""
    rise = 11 if sub else 3
    kw = dict(xy=(0, 1), xycoords="axes fraction", textcoords="offset points",
              va="bottom", ha="left", annotation_clip=False)
    if tag:
        t = ax.annotate(f"({tag})", xytext=(0, rise), fontweight="bold", fontsize=8, **kw)
        ax.annotate(f" {title}", xy=(1, 0), xycoords=t, va="bottom", ha="left", fontsize=8,
                    annotation_clip=False)
    else:
        ax.annotate(title, xytext=(0, rise), fontsize=8, **kw)
    if sub:
        ax.annotate(sub, xytext=(0, 2), fontsize=6.5, color=MUTED, **kw)


def _save(fig, name: str) -> None:
    for ext, kw in (("png", {"dpi": 300}), ("pdf", {})):
        fig.savefig(OUT / f"{name}.{ext}", bbox_inches="tight", pad_inches=0.04, **kw)
    plt.close(fig)


def _included(df: pd.DataFrame, col: str) -> pd.DataFrame:
    keep = (df["policies"] >= MIN_POLICIES) & (df["buildings"] >= MIN_BUILDINGS) & df[col].notna()
    if col == "mean_damage_ratio":
        keep &= df["damage_claims"] >= MIN_DAMAGE_CLAIMS
    return df[keep]


def _load_unit(unit: str) -> pd.DataFrame:
    return pd.read_csv(DATA / "units" / f"{unit}.csv")


def _review(name: str) -> pd.DataFrame:
    path = DATA / "review" / f"{name}.csv"
    if not path.exists():
        raise SystemExit(f"{path} missing: run scripts/review_robustness.py first")
    return pd.read_csv(path)


def _ci_line(ax, x0, x1, y, color, horizontal=True, lw=1.2):
    if horizontal:
        ax.hlines(y, x0, x1, color=color, lw=lw, zorder=2)
    else:
        ax.vlines(y, x0, x1, color=color, lw=lw, zorder=2)


# ---------------------------------------------------------------- map helpers

def _county_outline():
    """Lee County outline from 2020 TIGER/Line block groups, or None if absent."""
    if not TIGER_2020_BG.exists():
        print(f"note: {TIGER_2020_BG} not found; maps drawn without the county outline")
        return None
    import geopandas as gpd

    bg = gpd.read_file(TIGER_2020_BG)
    lee = bg[(bg["STATEFP"] == "12") & (bg["COUNTYFP"] == "071") & (bg["ALAND"] > 0)]
    return lee.to_crs(4326).dissolve()


def _map_frame(ax, outline, show_y: bool = True) -> None:
    if outline is not None:
        outline.plot(ax=ax, color=PANEL, edgecolor="#aab2bd", linewidth=0.4, zorder=0)
    ax.set_xlim(-82.30, -81.54)
    ax.set_ylim(26.30, 26.79)
    ax.set_aspect(1 / np.cos(np.radians(26.55)))
    ax.set_xticks([-82.2, -82.0, -81.8, -81.6])
    ax.set_yticks([26.4, 26.5, 26.6, 26.7])
    ax.xaxis.set_major_formatter(lambda v, _: f"{abs(v):.1f}°W")
    ax.yaxis.set_major_formatter(lambda v, _: f"{v:.1f}°N")
    if not show_y:
        ax.tick_params(labelleft=False)
    for side in ("top", "right"):
        ax.spines[side].set_visible(True)
    for s in ax.spines.values():
        s.set_color("#aab2bd")
        s.set_linewidth(0.5)
    _scale_bar(ax)
    _north(ax)


def _scale_bar(ax, x0=-81.715, y0=26.322, km=10) -> None:
    dlon = km / (111.32 * np.cos(np.radians(y0)))
    half = dlon / 2
    ax.add_patch(Rectangle((x0, y0), half, 0.0055, color=INK, lw=0, zorder=5))
    ax.add_patch(Rectangle((x0 + half, y0), half, 0.0055, facecolor="white", edgecolor=INK,
                           lw=0.5, zorder=5))
    for x, lab in ((x0, "0"), (x0 + dlon, "10 km")):
        ax.text(x, y0 + 0.011, lab, ha="center", va="bottom", fontsize=6, color=INK, zorder=5)


def _north(ax, x=-81.575, y=26.735) -> None:
    ax.annotate("", xy=(x, y + 0.03), xytext=(x, y), zorder=5,
                arrowprops=dict(arrowstyle="-|>", color=INK, lw=0.8, mutation_scale=7))
    ax.text(x, y + 0.033, "N", ha="center", va="bottom", fontsize=6.5, fontweight="bold", zorder=5)


def _crs_note(fig, y=0.0) -> None:
    fig.text(0.995, y, "Geographic coordinates, WGS 84 (EPSG:4326)", ha="right", va="top",
             fontsize=5.8, color=MUTED)


def _hcolorbar(fig, ax, mappable, label, box=(0.04, 0.09, 0.36, 0.026), **kw):
    cax = ax.inset_axes(list(box))
    cb = fig.colorbar(mappable, cax=cax, orientation="horizontal", **kw)
    cb.outline.set_visible(False)
    cb.ax.tick_params(labelsize=6, length=2, color=MUTED)
    cax.set_title(label, fontsize=6.3, color=INK, loc="left", pad=2)
    return cb


# ---------------------------------------------------------------- figure 1

def study_area() -> None:
    bg = _load_unit("block_group")
    hwm = pd.read_csv(DATA / "categories" / "hwm_points.csv")
    used = _included(bg, "claim_rate").sort_values("policies", ascending=False)
    outline = _county_outline()
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 3.45), gridspec_kw={"wspace": 0.05})
    panels = [
        ("a", "Mean Category 1 MOM depth", used["mean_surge_ft"] * FT_TO_M, DEPTH_CMAP, 0, 2,
         "Depth (m)"),
        ("b", "Hurricane Ian claim rate", used["claim_rate"], RATE_CMAP, 0, 1,
         "Claims per policy in force"),
    ]
    for ax, (tag, title, values, cmap, vmin, vmax, label) in zip(axes, panels):
        _map_frame(ax, outline, show_y=(tag == "a"))
        ax.scatter(bg["lon"], bg["lat"], s=2.5, color=LAND, lw=0, zorder=1)
        sc = ax.scatter(used["lon"], used["lat"], c=values, cmap=cmap, vmin=vmin, vmax=vmax,
                        s=np.clip(used["policies"] / 14, 4, 70), lw=0.35, edgecolor="white",
                        zorder=2)
        _hcolorbar(fig, ax, sc, label)
        _panel(ax, tag, title)
    axes[1].scatter(hwm["longitude_dd"], hwm["latitude_dd"], marker="^", s=6, color=INK,
                    lw=0, zorder=3)
    axes[1].legend(handles=[Line2D([], [], marker="^", ls="", color=INK, markersize=3.5,
                                   label=f"USGS high-water mark (n = {len(hwm)})")],
                   loc="upper left", handletextpad=0.2, borderaxespad=0.3)
    axes[0].legend(handles=[Line2D([], [], marker="o", ls="", color=LAND, markersize=3,
                                   label="Below inclusion threshold")],
                   loc="upper right", bbox_to_anchor=(0.93, 1.0), handletextpad=0.2,
                   borderaxespad=0.3)
    fig.text(0.005, 0.1, "Marker area is proportional to policies in force.", fontsize=5.8,
             color=MUTED, va="top")
    _crs_note(fig, y=0.1)
    _save(fig, "figure1_study_area")


# ---------------------------------------------------------------- figure 2

def _binned(x, y, w, edges):
    idx = np.digitize(x, edges[1:-1])
    out = []
    for k in range(len(edges) - 1):
        m = idx == k
        if m.sum() >= 3:
            out.append((np.average(x[m], weights=w[m]), np.average(y[m], weights=w[m])))
    return np.array(out)


def units() -> None:
    results = json.loads((DATA / "units" / "results.json").read_text(encoding="utf-8"))
    unit_list = [("block_group", "Block groups"), ("tract", "Tracts"), ("grid", "0.1° grid cells")]
    rows = [("claim_rate", "claim_rate", "Claim rate", "policies", SEA),
            ("mean_damage_ratio", "damage_ratio", "Mean damage ratio", "damage_claims", EMBER)]
    fig, axes = plt.subplots(2, 3, figsize=(WIDTH, 5.0), sharex="col",
                             gridspec_kw={"hspace": 0.55, "wspace": 0.3})
    edges = np.array([-0.01, 0.05, 0.25, 0.5, 0.75, 1.0, 1.5, 3.0])
    rng = np.random.default_rng(SEED)
    for j, (unit, unit_label) in enumerate(unit_list):
        df = _load_unit(unit)
        for i, (col, key, ylabel, weight, color) in enumerate(rows):
            ax = axes[i, j]
            d = _included(df, col)
            x = d["mean_surge_ft"].to_numpy() * FT_TO_M
            y = d[col].to_numpy()
            jitter = np.where(x == 0, rng.uniform(0, 0.03, len(x)), 0)
            size = {"block_group": 7, "tract": 13, "grid": 30}[unit]
            ax.scatter(x + jitter, y, s=size, color=color, alpha=0.3 if unit != "grid" else 0.65,
                       lw=0, zorder=2)
            if unit != "grid":
                b = _binned(x, y, d[weight].to_numpy(float), edges)
                ax.plot(b[:, 0], b[:, 1], color=INK, lw=1.0, zorder=3)
                ax.scatter(b[:, 0], b[:, 1], s=14, color="white", edgecolor=INK, lw=0.9, zorder=4)
            else:
                slope, intercept = np.polyfit(x, y, 1)
                xl = np.linspace(x.min(), x.max(), 2)
                ax.plot(xl, slope * xl + intercept, color=INK, lw=1.0, ls=(0, (3, 2)), zorder=3)
            r = results["units"][unit][key]
            _panel(ax, "abcdef"[i * 3 + j], f"{unit_label}, n = {r['n']}",
                   f"r {r['pearson']:.2f} [{r['pearson_ci95'][0]:.2f}, {r['pearson_ci95'][1]:.2f}]"
                   f"   ρ {r['spearman']:.2f} [{r['spearman_ci95'][0]:.2f}, "
                   f"{r['spearman_ci95'][1]:.2f}]")
            if j == 0:
                ax.set_ylabel(ylabel)
            if i == 1:
                ax.set_xlabel("Mean Category 1 MOM depth (m)")
            ax.set_ylim(-0.03, 1.12 if i == 0 else 0.9)
            ax.set_yticks(np.arange(0, 1.01 if i == 0 else 0.81, 0.2))
            _style(ax)
    axes[0, 0].legend(handles=[
        Line2D([], [], marker="o", ls="-", color=INK, mfc="white", markersize=3.5, lw=1.0,
               label="Weighted mean by depth class")], loc="upper left", borderaxespad=0.2,
        bbox_to_anchor=(0.0, 1.0), fontsize=6.2)
    axes[0, 2].legend(handles=[Line2D([], [], ls=(0, (3, 2)), color=INK, lw=1.0,
                                      label="Least-squares line")], loc="upper left",
                      borderaxespad=0.2, fontsize=6.2)
    _save(fig, "figure2_units")


# ---------------------------------------------------------------- figure 3

def categories() -> None:
    points = pd.read_csv(DATA / "categories" / "hwm_points.csv")
    results = json.loads((DATA / "categories" / "results.json").read_text(encoding="utf-8"))
    fig = plt.figure(figsize=(WIDTH, 2.7))
    gs = fig.add_gridspec(1, 3, width_ratios=[1, 0.95, 1.1], wspace=0.62)
    ax1, ax2, ax3 = (fig.add_subplot(gs[0, k]) for k in range(3))
    cats = np.array([1, 2, 3, 4, 5])

    obs = points["height_above_gnd"] * FT_TO_M
    top = 6.6
    ax1.plot([0, top], [0, top], color=MUTED, lw=0.7, zorder=1)
    ax1.text(top * 0.89, top * 0.93, "1:1", color=MUTED, fontsize=6.3, ha="right")
    for cat, color in ((4, EMBER), (1, SEA)):
        ax1.scatter(obs, points[f"mom_cat{cat}_ft"] * FT_TO_M, s=8, color=color, alpha=0.6,
                    lw=0, zorder=2)
    for cat, color, xy, va in ((1, SEA, (4.05, 0.1), "bottom"), (4, EMBER, (4.05, 2.7), "top")):
        h = results["hwm"][str(cat)]
        ax1.text(*xy, f"Category {cat}{' (Ian)' if cat == 4 else ''}\nbias {h['bias_ft'] * FT_TO_M:+.2f} m\n"
                 f"RMSE {h['rmse_ft'] * FT_TO_M:.2f} m", color=color, fontsize=6.2, va=va,
                 fontweight="bold", linespacing=1.25)
    ax1.set_xlim(-0.1, top)
    ax1.set_ylim(-0.1, top)
    ax1.set_xticks([0, 2, 4, 6])
    ax1.set_xlabel("Observed height above ground (m)")
    ax1.set_ylabel("MOM depth at the mark (m)")
    _panel(ax1, "a", f"High-water marks, n = {len(points)}")
    _style(ax1, grid="both")

    bias = np.array([results["hwm"][str(c)]["bias_ft"] for c in cats]) * FT_TO_M
    rmse = np.array([results["hwm"][str(c)]["rmse_ft"] for c in cats]) * FT_TO_M
    ax2.barh(cats, rmse, height=0.56, color="#e6eaee", zorder=1)
    colors = [SEA if c != 4 else EMBER for c in cats]
    ax2.scatter(bias, cats, s=24, c=colors, zorder=3, edgecolor="white", lw=0.6)
    ax2.axvline(0, color=MUTED, lw=0.7)
    for c, r in zip(cats, rmse):
        ax2.text(r + 0.08, c, f"{r:.1f}", va="center", fontsize=6.2, color=MUTED)
    ax2.set_yticks(cats, [f"Cat. {c}" + (" (Ian)" if c == 4 else "") for c in cats])
    ax2.invert_yaxis()
    ax2.set_xlim(-0.2, 5.4)
    ax2.set_xlabel("Error at the marks (m)")
    ax2.tick_params(axis="y", length=0)
    ax2.spines["left"].set_visible(False)
    ax2.legend(handles=[Rectangle((0, 0), 1, 1, color="#e6eaee", label="RMSE"),
                        Line2D([], [], marker="o", ls="", color=SEA, markersize=4, label="Mean bias")],
               loc="upper right", borderaxespad=0.1)
    _panel(ax2, "b", "Depth error by category")
    _style(ax2, grid="x")

    for key, label, offset, color, marker in (("claim_rate", "Claim rate", -0.13, SEA, "o"),
                                              ("damage_ratio", "Damage ratio", 0.13, EMBER, "D")):
        r = [results["units"][str(c)]["block_group"][key] for c in cats]
        est = np.array([x["pearson"] for x in r])
        lo = np.array([x["pearson_ci95"][0] for x in r])
        hi = np.array([x["pearson_ci95"][1] for x in r])
        ax3.vlines(cats + offset, lo, hi, color=color, lw=1.2, zorder=2)
        ax3.scatter(cats + offset, est, s=18, color=color, marker=marker, zorder=3,
                    edgecolor="white", lw=0.6, label=label)
    ax3.axvspan(3.55, 4.45, color="#fbe9e1", zorder=0, lw=0)
    ax3.axhline(0, color=MUTED, lw=0.7)
    ax3.set_xticks(cats, [f"Cat. {c}" for c in cats])
    ax3.text(4, 0.93, "Ian's\ncategory", ha="center", va="top", fontsize=6, color=EMBER,
             linespacing=1.1)
    ax3.set_ylim(-0.3, 0.95)
    ax3.set_yticks(np.arange(0, 0.81, 0.2))
    ax3.set_ylabel("Pearson r with MOM depth")
    ax3.legend(loc="lower left", ncol=2, handletextpad=0.1, columnspacing=0.8,
               borderaxespad=0.1)
    _panel(ax3, "c", "Block-group outcomes")
    _style(ax3)
    _save(fig, "figure3_categories")


# ---------------------------------------------------------------- figure 4

def _logit_fit(x, k, n):
    X = np.column_stack([np.ones_like(x), x])
    beta = np.zeros(2)
    for _ in range(60):
        mu = 1 / (1 + np.exp(-(X @ beta)))
        w = n * mu * (1 - mu)
        z = X @ beta + (k - n * mu) / np.maximum(w, 1e-12)
        new = np.linalg.solve(X.T @ (w[:, None] * X), X.T @ (w * z))
        if np.max(np.abs(new - beta)) < 1e-10:
            return new
        beta = new
    return beta


def dose_response() -> None:
    d = _included(_load_unit("block_group"), "claim_rate").copy()
    d["depth_m"] = d["mean_surge_ft"] * FT_TO_M
    d["claims_c"] = d["claims"].clip(upper=d["policies"])
    edges = [-0.01, 0.01, 0.25, 0.5, 0.75, 1.0, 1.5, 3.0]
    labels = ["0", "0–\n0.25", "0.25–\n0.5", "0.5–\n0.75", "0.75–\n1", "1–\n1.5", "> 1.5"]
    d["cls"] = pd.cut(d["depth_m"], edges, labels=labels)
    groups = [np.flatnonzero(d["block"].to_numpy() == g) for g in d["block"].unique()]
    rng = np.random.default_rng(SEED)

    def pooled(sub):
        g = sub.groupby("cls", observed=False)
        return (g["claims_c"].sum() / g["policies"].sum()).reindex(labels).to_numpy(float)

    est = pooled(d)
    boots = [pooled(d.iloc[np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])])
             for _ in range(1000)]
    lo, hi = np.nanpercentile(np.array(boots), [2.5, 97.5], axis=0)
    n_units = d.groupby("cls", observed=False).size().reindex(labels).to_numpy()

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(WIDTH, 2.75),
                                   gridspec_kw={"wspace": 0.3, "width_ratios": [1.1, 1]})
    xpos = np.arange(len(labels))
    shade = [DEPTH_CMAP(0.25 + 0.7 * k / (len(labels) - 1)) for k in xpos]
    ax1.bar(xpos, est, width=0.64, color=shade, zorder=2)
    ax1.vlines(xpos, lo, hi, color=INK, lw=0.9, zorder=3)
    for xp, e, h, n in zip(xpos, est, hi, n_units):
        ax1.text(xp, h + 0.015, f"{e:.2f}", ha="center", va="bottom", fontsize=6.2, color=INK)
        ax1.text(xp, -0.035, f"n {n}", ha="center", va="top", fontsize=5.8, color=MUTED)
    ax1.set_xticks(xpos, labels)
    ax1.tick_params(axis="x", pad=12)
    ax1.set_xlabel("Mean Category 1 MOM depth class (m)")
    ax1.set_ylabel("Pooled claim rate")
    ax1.set_ylim(0, 1)
    ax1.spines["bottom"].set_position(("outward", 0))
    _panel(ax1, "a", "Block groups pooled by depth class",
           "Claims ÷ policies per class, 95 % block-bootstrap interval")
    _style(ax1)

    x = d["depth_m"].to_numpy()
    k = d["claims_c"].to_numpy(float)
    n = d["policies"].to_numpy(float)
    grid = np.linspace(0, x.max(), 120)

    def curve(b):
        return 1 / (1 + np.exp(-(b[0] + b[1] * grid)))

    fit = curve(_logit_fit(x, k, n))
    draws = []
    for _ in range(500):  # resample whole spatial blocks, as for the correlations
        i = np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))])
        draws.append(curve(_logit_fit(x[i], k[i], n[i])))
    flo, fhi = np.percentile(draws, [2.5, 97.5], axis=0)
    ax2.scatter(x, k / n, s=np.clip(n / 20, 2, 40), color=SEA, alpha=0.22, lw=0, zorder=2)
    ax2.fill_between(grid, flo, fhi, color=EMBER, alpha=0.22, lw=0, zorder=3)
    ax2.plot(grid, fit, color=EMBER, lw=1.6, zorder=4)
    b = _review("binomial").set_index("unit").loc["block_group"]
    ax2.text(0.98, 0.04, f"Logit model\nodds ratio {b['odds_ratio_per_m']:.1f} per metre\n"
             f"dispersion {b['pearson_dispersion']:.0f}", transform=ax2.transAxes,
             ha="right", va="bottom", fontsize=6.3, color=EMBER, linespacing=1.3,
             bbox=dict(facecolor="white", edgecolor="none", alpha=0.85, pad=1.5), zorder=5)
    ax2.set_xlabel("Mean Category 1 MOM depth (m)")
    ax2.set_ylabel("Claim rate")
    ax2.set_ylim(-0.02, 1.02)
    _panel(ax2, "b", f"Binomial fit, n = {len(d)} block groups",
           "Band: 95 % interval from spatial-block resampling")
    _style(ax2)
    _save(fig, "figure4_dose_response")


# ---------------------------------------------------------------- figure 5

def flood_zone() -> None:
    t = _review("sfha_take_up")
    groups = [("all", "All policies"), ("sfha", "Inside SFHA"), ("non_sfha", "Outside SFHA"),
              ("take_up_low", "Low take-up"), ("take_up_mid", "Middle take-up"),
              ("take_up_high", "High take-up")]
    units_ = [("block_group", "Block groups"), ("tract", "Tracts"), ("grid", "0.1° grid")]
    fig, axes = plt.subplots(1, 3, figsize=(WIDTH, 2.7), sharey=True, gridspec_kw={"wspace": 0.16})
    ypos = np.array([0, 1.3, 2.3, 3.6, 4.6, 5.6])
    for tag, ax, (unit, label) in zip("abc", axes, units_):
        sub = t[t["unit"] == unit].set_index("group")
        ax.axhspan(0.8, 2.8, color=PANEL, lw=0, zorder=0)
        for k, (g, _) in enumerate(groups):
            r = sub.loc[g]
            y = ypos[k]
            ax.hlines(y - 0.15, r["pearson_ci95_lo"], r["pearson_ci95_hi"], color=SEA, lw=1.1)
            ax.scatter(r["pearson"], y - 0.15, s=17, color=SEA, zorder=3, edgecolor="white", lw=0.5)
            ax.hlines(y + 0.15, r["spearman_ci95_lo"], r["spearman_ci95_hi"], color=EMBER, lw=1.1)
            ax.scatter(r["spearman"], y + 0.15, s=15, marker="D", color=EMBER, zorder=3,
                       edgecolor="white", lw=0.5)
            ax.text(1.05, y, f"{int(r['n'])}", va="center", ha="left", fontsize=6, color=MUTED)
        ax.text(1.05, -0.85, "n", ha="left", va="center", fontsize=6, color=MUTED, style="italic")
        ax.axvline(0, color=MUTED, lw=0.6)
        ax.set_xlim(-0.25, 1.02)
        ax.set_xticks([0, 0.5, 1.0])
        ax.set_xlabel("Correlation with MOM depth")
        _panel(ax, tag, label)
        _style(ax, grid="x")
        ax.tick_params(axis="y", length=0)
        ax.spines["left"].set_visible(False)
    axes[0].set_yticks(ypos, [g[1] for g in groups])
    axes[0].set_ylim(6.1, -1.1)
    fig.legend(handles=[Line2D([], [], marker="o", color=SEA, lw=1.1, markersize=3.8, label="Pearson r"),
                        Line2D([], [], marker="D", color=EMBER, lw=1.1, markersize=3.3,
                               label="Spearman ρ")],
               loc="upper center", bbox_to_anchor=(0.55, -0.07), ncol=2, borderaxespad=0.1,
               handlelength=1.6)
    _save(fig, "figure5_flood_zone")


# ---------------------------------------------------------------- figure 6

AREAS = {  # same boxes as review_robustness.py
    "Fort Myers Beach, Estero Is.": (-81.98, 26.38, -81.86, 26.47),
    "Sanibel and Captiva": (-82.26, 26.40, -82.00, 26.55),
    "Pine Island": (-82.20, 26.48, -82.04, 26.74),
    "Cape Coral": (-82.04, 26.53, -81.90, 26.74),
    "Fort Myers, Caloosahatchee": (-81.90, 26.55, -81.70, 26.74),
}
NHC_FT = {  # maximum inundation in NHC's Tropical Cyclone Report (Bucci et al., 2023)
    "Fort Myers Beach, Estero Is.": (10, 15),
    "Sanibel and Captiva": (9, 13),  # eastern Sanibel
    "Pine Island": (6, 9),
    "Cape Coral": (6, 9),
    "Fort Myers, Caloosahatchee": (5, 8),
}
# NHC reports inundation at the immediate coastline as water level above mean higher high
# water (MHHW), not depth above the ground at a mark. MHHW is 0.083 m (0.27 ft) above NAVD88
# at NOAA station 8725520, Fort Myers (datums 1983-2001 epoch); the open-coast offset may
# differ by a few tenths of a foot.
MHHW_NAVD88_FT = 0.27


def _area(lon, lat):
    for name, (x0, y0, x1, y1) in AREAS.items():
        if x0 <= lon <= x1 and y0 <= lat <= y1:
            return name
    return "Elsewhere in Lee County"


def hwm_by_area() -> None:
    h = pd.read_csv(DATA / "categories" / "hwm_points.csv")
    h["area"] = [_area(x, y) for x, y in zip(h["longitude_dd"], h["latitude_dd"])]
    h["above_mhhw_m"] = (h["elev_ft"] - MHHW_NAVD88_FT) * FT_TO_M
    h["above_gnd_m"] = h["height_above_gnd"] * FT_TO_M
    order = list(AREAS) + ["Elsewhere in Lee County"]
    order.sort(key=lambda a: -h.loc[h["area"] == a, "above_mhhw_m"].median())
    fig, ax = plt.subplots(figsize=(WIDTH, 3.4))
    rng = np.random.default_rng(SEED)
    xmax = 4.85
    for k, a in enumerate(order):
        g = h[h["area"] == a]
        inside = ""
        if a in NHC_FT:
            lo, hi = (v * FT_TO_M for v in NHC_FT[a])
            ax.add_patch(Rectangle((lo, k - 0.36), hi - lo, 0.72, color="#e9edf1", lw=0, zorder=0))
            share = ((g["above_mhhw_m"] >= lo) & (g["above_mhhw_m"] <= hi)).mean()
            inside = f"{share:.0%}"
        y = k + rng.uniform(-0.2, 0.2, len(g))
        ax.scatter(g["above_gnd_m"], y, s=7, facecolor="none", edgecolor=MUTED, lw=0.5,
                   alpha=0.55, zorder=1)
        ax.scatter(g["above_mhhw_m"], y, s=8, color=SEA, alpha=0.7, lw=0, zorder=2)
        ax.vlines(g["above_mhhw_m"].median(), k - 0.34, k + 0.34, color=SEA, lw=2.2, zorder=4)
        ax.vlines(g["above_gnd_m"].median(), k - 0.34, k + 0.34, color=MUTED, lw=1.4,
                  ls=(0, (2, 1.2)), zorder=3)
        ax.text(xmax + 0.12, k, f"{len(g)}", va="center", ha="right", fontsize=6, color=MUTED)
        ax.text(xmax + 0.62, k, inside or "\u2013", va="center", ha="right", fontsize=6,
                color=INK if inside else MUTED)
    ax.text(xmax + 0.12, -0.85, "n", va="center", ha="right", fontsize=6, color=MUTED,
            style="italic")
    ax.text(xmax + 0.62, -0.85, "in NHC\nrange", va="center", ha="right", fontsize=5.5,
            color=MUTED, style="italic", linespacing=0.9)
    ax.set_yticks(range(len(order)), order)
    ax.set_ylim(len(order) - 0.45, -1.15)
    ax.set_xlim(-0.1, xmax + 0.68)
    ax.set_xticks(np.arange(0, 5, 1))
    ax.spines["bottom"].set_bounds(0, 4.5)
    ax.set_xlabel("Water above reference (m)")
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.legend(handles=[
        Line2D([], [], marker="o", ls="", color=SEA, alpha=0.8, markersize=3.2,
               label="Water level above MHHW (NHC's reference)"),
        Line2D([], [], marker="o", ls="", markerfacecolor="none", markeredgecolor=MUTED,
               markersize=3.2, label="Depth above ground at the mark"),
        Line2D([], [], ls="-", color=SEA, lw=2.2, label="Median, above MHHW"),
        Line2D([], [], ls=(0, (2, 1.2)), color=MUTED, lw=1.4, label="Median, above ground"),
        Rectangle((0, 0), 1, 1, color="#e9edf1", label="NHC maximum inundation range")],
        loc="upper center", bbox_to_anchor=(0.45, -0.2), ncol=3, handlelength=1.4, fontsize=6,
        columnspacing=1.2)
    _panel(ax, "", "USGS high-water marks against the maximum inundation NHC reported for Ian",
           "The same marks measured two ways; NHC's ranges use MHHW. "
           "Area boxes are approximate; NHC's Sanibel range is for the island's eastern part")
    _style(ax, grid="x")
    _save(fig, "figure6_hwm_by_area")


# ---------------------------------------------------------------- figure 7

def error_maps() -> None:
    loo = pd.read_csv(DATA / "observed" / "hwm_loo.csv")
    bg = _load_unit("block_group")
    outline = _county_outline()
    errors = [("a", "Category 1 MOM minus observed", (loo["surge_ft"] - loo["height_above_gnd"]) * FT_TO_M),
              ("b", "Interpolated water minus observed",
               (loo["loo_depth_2000"] - loo["height_above_gnd"]) * FT_TO_M)]
    norm = TwoSlopeNorm(vmin=-2, vcenter=0, vmax=2)
    fig, axes = plt.subplots(1, 2, figsize=(WIDTH, 3.45), gridspec_kw={"wspace": 0.05})
    for ax, (tag, title, err) in zip(axes, errors):
        _map_frame(ax, outline, show_y=(tag == "a"))
        ax.scatter(bg["lon"], bg["lat"], s=2.5, color=LAND, lw=0, zorder=1)
        ok = err.notna().to_numpy()
        e = err.to_numpy()[ok]
        o = np.argsort(np.abs(e))
        sc = ax.scatter(loo["longitude_dd"].to_numpy()[ok][o], loo["latitude_dd"].to_numpy()[ok][o],
                        c=e[o], cmap=ERROR_CMAP, norm=norm, s=15, lw=0.35, edgecolor=INK, zorder=3)
        ax.text(0.03, 0.97, f"bias {e.mean():+.2f} m\nRMSE {np.sqrt((e ** 2).mean()):.2f} m\nn = {ok.sum()}",
                transform=ax.transAxes, va="top", fontsize=6.3, color=INK, linespacing=1.3, zorder=6,
                bbox=dict(facecolor="white", edgecolor="none", alpha=0.85, pad=1.5))
        _panel(ax, tag, title)
    _hcolorbar(fig, axes[0], sc, "Error (m), negative = too shallow", extend="both",
               ticks=[-2, -1, 0, 1, 2])
    fig.text(0.005, 0.1, "(b) Leave-one-out inverse-distance interpolation from marks within 2 km, "
             "minus 3DEP ground elevation.", fontsize=5.8, color=MUTED, va="top")
    _crs_note(fig, y=0.1)
    _save(fig, "figure7_error_maps")


# ---------------------------------------------------------------- figure 8

def robustness() -> None:
    th = _review("thresholds")
    cs = _review("coarse_steps")
    fig = plt.figure(figsize=(WIDTH, 2.7))
    gs = fig.add_gridspec(1, 3, wspace=0.42, width_ratios=[1, 1, 1.05])
    ax1, ax2, ax3 = (fig.add_subplot(gs[0, k]) for k in range(3))
    series = (("block_group", SEA, "o", "Block groups"), ("tract", KELP, "s", "Tracts"))

    for unit, color, mk, label in series:
        s = th[(th["unit"] == unit) & (th["outcome"] == "claim_rate") & (th["min_buildings"] == 50)]
        x = s["min_policies"].to_numpy()
        ax1.fill_between(x, s["pearson_ci95_lo"], s["pearson_ci95_hi"], color=color, alpha=0.13, lw=0)
        ax1.plot(x, s["pearson"], color=color, marker=mk, markersize=3.2, lw=1.2, label=label)
        s = th[(th["unit"] == unit) & (th["outcome"] == "damage_ratio")]
        x = s["min_damage_claims"].to_numpy()
        ax2.fill_between(x, s["pearson_ci95_lo"], s["pearson_ci95_hi"], color=color, alpha=0.13, lw=0)
        ax2.plot(x, s["pearson"], color=color, marker=mk, markersize=3.2, lw=1.2)
    for ax, used, ticks, xlabel, ylabel, tag, title in (
            (ax1, MIN_POLICIES, [10, 20, 50, 100], "Minimum policies per unit", "Pearson r, claim rate",
             "a", "Claim-rate threshold"),
            (ax2, MIN_DAMAGE_CLAIMS, [3, 5, 10, 20], "Minimum claims with a damage ratio",
             "Pearson r, damage ratio", "b", "Damage-ratio threshold")):
        ax.axvline(used, color=MUTED, lw=0.6, ls=(0, (2, 2)))
        ax.text(used * 1.06, 0.04, "used", fontsize=6, color=MUTED)
        ax.set_xscale("log")
        ax.set_xlim(ticks[0] / 1.15, ticks[-1] * 1.15)
        ax.set_xticks(ticks, [str(t) for t in ticks])
        ax.minorticks_off()
        ax.set_xlabel(xlabel)
        ax.set_ylabel(ylabel)
        ax.set_ylim(0, 1)
        _panel(ax, tag, title)
        _style(ax)
    ax1.legend(loc="upper right", borderaxespad=0.1)

    pairs = [("claim rate (claims / policies)", "raw claim count", "Frequency"),
             ("mean damage ratio", "mean payout (USD)", "Severity")]
    units_ = [("block_group", "Blk grp"), ("tract", "Tract"), ("grid", "Grid")]
    y, yt, yl = 0.0, [], []
    for normed, raw, kind in pairs:
        ax3.text(0.01, y - 0.75, kind, fontsize=6.6, fontweight="bold", color=INK,
                 transform=ax3.get_yaxis_transform(), ha="left")
        for unit, ulab in units_:
            r = cs[cs["unit"] == unit].set_index("outcome")
            a, b = r.loc[normed, "pearson"], r.loc[raw, "pearson"]
            ax3.plot([a, b], [y, y], color="#c9d0d8", lw=2.4, zorder=1, solid_capstyle="round")
            ax3.scatter(a, y, s=22, color=SEA, zorder=3, edgecolor="white", lw=0.5)
            ax3.scatter(b, y, s=19, color=EMBER, marker="D", zorder=3, edgecolor="white", lw=0.5)
            yt.append(y)
            yl.append(ulab)
            y += 1
        y += 1.0
    ax3.set_yticks(yt, yl)
    ax3.set_ylim(y - 0.5, -1.4)
    ax3.set_xlim(-0.02, 0.9)
    ax3.axvline(0, color=MUTED, lw=0.6)
    ax3.tick_params(axis="y", length=0)
    ax3.spines["left"].set_visible(False)
    ax3.set_xlabel("Pearson r with MOM depth")
    ax3.legend(handles=[Line2D([], [], marker="o", ls="", color=SEA, markersize=3.8,
                               label="Rate, damage ratio"),
                        Line2D([], [], marker="D", ls="", color=EMBER, markersize=3.3,
                               label="Count, dollar payout")],
               loc="lower right", borderaxespad=0.0, handletextpad=0.2)
    _panel(ax3, "c", "Normalised vs raw outcome")
    _style(ax3, grid="x")
    _save(fig, "figure8_robustness")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for make in (study_area, units, categories, dose_response, flood_zone, hwm_by_area,
                 error_maps, robustness):
        make()
    print(f"wrote 8 figures (PNG and PDF) to {OUT}")


if __name__ == "__main__":
    main()
