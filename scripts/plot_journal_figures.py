"""Journal figures for paper/manuscript (SI units, white background, no titles).

Builds three PNGs from the committed analysis outputs (no network access):

  figure1_study_area.png   block-group map of mean Category 1 MOM depth and Ian claim rate,
                           with the USGS high-water marks
  figure2_units.png        mean MOM depth vs claim rate / damage ratio at three unit sizes
  figure3_categories.png   MOM categories vs high-water marks, and block-group correlations

Depths are converted from feet (the native unit of SLOSH MOM classes and USGS marks) to
metres. Correlations are unit-free and are read from results.json unchanged.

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

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "paper" / "data"
OUT = ROOT / "paper" / "manuscript" / "figures"

FT_TO_M = 0.3048
# Optional county outline for Fig. 1: the same TIGER/Line file validate_units.py
# reads. Drawn only when the file is present locally (it is not committed).
TIGER_2020_BG = ROOT / "data" / "raw" / "tiger" / "tl_2020_12_bg.zip"
MIN_POLICIES, MIN_BUILDINGS, MIN_DAMAGE_CLAIMS = 20, 50, 5
INK, MUTED, GRID, ACCENT, GREY = "#222222", "#666666", "#e3e3e3", "#1f5fa8", "#8a8a8a"

plt.rcParams.update({
    "font.family": ["Fira Sans", "DejaVu Sans"],
    "font.size": 9,
    "axes.edgecolor": "#9a9a9a",
    "axes.linewidth": 0.6,
    "axes.labelcolor": INK,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "savefig.facecolor": "white",
})


def _included(df: pd.DataFrame, col: str) -> pd.DataFrame:
    keep = (df["policies"] >= MIN_POLICIES) & (df["buildings"] >= MIN_BUILDINGS) & df[col].notna()
    if col == "mean_damage_ratio":
        keep &= df["damage_claims"] >= MIN_DAMAGE_CLAIMS
    return df[keep]


def _clean(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.grid(axis="y", color=GRID, linewidth=0.8, zorder=0)
    ax.tick_params(labelsize=8)


def _county_outline():
    """Lee County outline from 2020 TIGER/Line block groups, or None if absent."""
    if not TIGER_2020_BG.exists():
        print(f"note: {TIGER_2020_BG} not found; Fig. 1 drawn without the county outline")
        return None
    import geopandas as gpd

    bg = gpd.read_file(TIGER_2020_BG)
    lee = bg[(bg["STATEFP"] == "12") & (bg["COUNTYFP"] == "071") & (bg["ALAND"] > 0)]
    return lee.to_crs(4326).dissolve()


def _scale_bar(ax, x0=-81.67, y0=26.33, km=10) -> None:
    dlon = km / (111.32 * np.cos(np.radians(y0)))
    ax.plot([x0, x0 + dlon], [y0, y0], color="black", lw=1.5, zorder=4)
    ax.text(x0 + dlon / 2, y0 + 0.012, f"{km} km", ha="center", fontsize=7.5, zorder=4)


def study_area(path: Path) -> None:
    bg = pd.read_csv(DATA / "units" / "block_group.csv")
    hwm = pd.read_csv(DATA / "categories" / "hwm_points.csv")
    used = _included(bg, "claim_rate").sort_values("policies", ascending=False)
    fig, axes = plt.subplots(1, 2, figsize=(10, 5.0), sharex=True, sharey=True,
                             gridspec_kw={"wspace": 0.04})
    panels = [
        (used["mean_surge_ft"] * FT_TO_M, "Mean Category 1 MOM depth (m)", "YlGnBu", 0, 2),
        (used["claim_rate"], "Ian claim rate (claims ÷ policies in force)", "OrRd", 0, 1),
    ]
    outline = _county_outline()
    for ax, (values, label, cmap, vmin, vmax) in zip(axes, panels):
        if outline is not None:
            outline.boundary.plot(ax=ax, color="#9a9a9a", linewidth=0.5, zorder=0)
        ax.scatter(bg["lon"], bg["lat"], s=4, color="#d0d0d0", lw=0, zorder=1)
        sc = ax.scatter(used["lon"], used["lat"], c=values, cmap=cmap, vmin=vmin, vmax=vmax,
                        s=np.clip(used["policies"] / 12, 6, 90), lw=0.3, edgecolor="#555555", zorder=2)
        cb = fig.colorbar(sc, ax=ax, orientation="horizontal", shrink=0.8, pad=0.17, aspect=35)
        cb.set_label(label)
        cb.outline.set_linewidth(0.4)
        ax.set_aspect(1 / np.cos(np.radians(26.55)))
        ax.set_xlabel("Longitude (°, WGS 84 / EPSG:4326)", fontsize=8)
        ax.tick_params(labelsize=8)
    axes[0].set_ylabel("Latitude (°, WGS 84 / EPSG:4326)", fontsize=8)
    axes[0].set_xlim(-82.30, -81.54)
    axes[0].set_ylim(26.30, 26.79)
    axes[1].scatter(hwm["longitude_dd"], hwm["latitude_dd"], marker="^", s=12, color="black", lw=0,
                    zorder=3, label=f"USGS high-water mark (n = {len(hwm)})")
    axes[1].legend(loc="upper right", frameon=True, framealpha=0.9, edgecolor="none", fontsize=8)
    for ax, tag in zip(axes, ("(a)", "(b)")):
        ax.text(0.02, 0.97, tag, transform=ax.transAxes, va="top", fontweight="bold")
    for ax in axes:
        _scale_bar(ax)
    fig.savefig(path, dpi=300, bbox_inches="tight", pad_inches=0.05)
    plt.close(fig)


def units(path: Path) -> None:
    results = json.loads((DATA / "units" / "results.json").read_text(encoding="utf-8"))
    unit_list = [("block_group", "Block group"), ("tract", "Tract"), ("grid", "0.1° grid")]
    rows = [("claim_rate", "claim_rate", "Claim rate (claims ÷ policies)"),
            ("mean_damage_ratio", "damage_ratio", "Mean damage ratio")]
    fig, axes = plt.subplots(2, 3, figsize=(10, 6.0), sharex="col")
    for j, (unit, unit_label) in enumerate(unit_list):
        df = pd.read_csv(DATA / "units" / f"{unit}.csv")
        for i, (col, key, ylabel) in enumerate(rows):
            ax = axes[i, j]
            d = _included(df, col)
            x = d["mean_surge_ft"].to_numpy() * FT_TO_M
            y = d[col].to_numpy()
            size = 60 if unit == "grid" else (20 if unit == "tract" else 9)
            ax.scatter(x, y, s=size, color=ACCENT, alpha=0.3 if unit != "grid" else 0.85,
                       edgecolors="white", linewidths=0.4, zorder=2)
            slope, intercept = np.polyfit(x, y, 1)
            xl = np.linspace(x.min(), x.max(), 2)
            ax.plot(xl, slope * xl + intercept, color=INK, linewidth=1.2, alpha=0.7, zorder=3)
            r = results["units"][unit][key]
            lo, hi = r["pearson_ci95"]
            slo, shi = r["spearman_ci95"]
            ax.set_title(f"{'(' + 'abcdef'[i * 3 + j] + ')'} {unit_label}, n = {r['n']}\n"
                         f"r = {r['pearson']:.2f} [{lo:.2f}, {hi:.2f}], "
                         f"ρ = {r['spearman']:.2f} [{slo:.2f}, {shi:.2f}]",
                         fontsize=8, loc="left", color=INK)
            if j == 0:
                ax.set_ylabel(ylabel)
            if i == 1:
                ax.set_xlabel("Mean MOM depth (m)")
            _clean(ax)
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def categories(path: Path) -> None:
    points = pd.read_csv(DATA / "categories" / "hwm_points.csv")
    results = json.loads((DATA / "categories" / "results.json").read_text(encoding="utf-8"))
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 4.2), gridspec_kw={"width_ratios": [1, 1.05]})
    obs = points["height_above_gnd"] * FT_TO_M
    for cat, color, marker in ((4, GREY, "s"), (1, ACCENT, "o")):
        h = results["hwm"][str(cat)]
        ax1.scatter(obs, points[f"mom_cat{cat}_ft"] * FT_TO_M, s=16, color=color, marker=marker,
                    alpha=0.75, edgecolors="white", linewidths=0.4, zorder=2,
                    label=f"Category {cat}: bias {h['bias_ft'] * FT_TO_M:+.2f} m, "
                          f"RMSE {h['rmse_ft'] * FT_TO_M:.2f} m")
    top = float(max(obs.max(), points["mom_cat4_ft"].max() * FT_TO_M)) + 0.3
    ax1.plot([0, top], [0, top], color=INK, linewidth=0.8, alpha=0.5, zorder=1)
    ax1.text(top * 0.97, top * 0.92, "1:1", color=MUTED, fontsize=8, ha="right")
    ax1.set_xlabel("Observed high-water mark, height above ground (m)")
    ax1.set_ylabel("MOM depth at the mark (m)")
    ax1.set_title(f"(a) USGS high-water marks (n = {len(points)})", fontsize=8.5, loc="left", color=INK)
    ax1.legend(loc="lower right", frameon=False, fontsize=7.5)
    _clean(ax1)
    ax1.grid(axis="x", color=GRID, linewidth=0.8, zorder=0)

    cats = np.array([1, 2, 3, 4, 5])
    for key, label, offset, color in (("claim_rate", "Claim rate", -0.12, ACCENT),
                                      ("damage_ratio", "Damage ratio", 0.12, GREY)):
        r = [results["units"][str(c)]["block_group"][key] for c in cats]
        est = np.array([x["pearson"] for x in r])
        lo = est - np.array([x["pearson_ci95"][0] for x in r])
        hi = np.array([x["pearson_ci95"][1] for x in r]) - est
        ax2.errorbar(cats + offset, est, yerr=[lo, hi], fmt="o", color=color, ecolor=color,
                     elinewidth=1.2, capsize=2.5, markersize=5, label=label, zorder=2)
    ax2.axhline(0, color="#9a9a9a", linewidth=0.8)
    ax2.set_xticks(cats, [f"Cat. {c}" + (" (Ian)" if c == 4 else "") for c in cats])
    ax2.set_ylabel("Pearson r with mean MOM depth")
    ax2.set_title("(b) Block-group outcomes by MOM category (n = 457 / 209)", fontsize=8.5,
                  loc="left", color=INK)
    ax2.legend(frameon=False, fontsize=8, loc="upper right")
    _clean(ax2)
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    study_area(OUT / "figure1_study_area.png")
    units(OUT / "figure2_units.png")
    categories(OUT / "figure3_categories.png")
    print(f"wrote 3 figures to {OUT}")


if __name__ == "__main__":
    main()
