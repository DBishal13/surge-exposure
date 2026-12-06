"""Figures for the basis-risk study (scripts/basis_risk.py must have run first).

    python scripts/plot_basis_risk.py

Writes, in light and dark versions, to paper/figures/:
  basis-risk-tradeoff-{mode}.png   false-trigger vs missed-loss share per step threshold
  basis-risk-payouts-{mode}.png    unit losses vs depth with the three fitted payouts
  basis-risk-residuals-{mode}.png  where the ramp payout under- or over-pays (block groups)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import basis_risk as br  # noqa: E402
from plot_validation_chart import THEMES  # noqa: E402

FIGURES = Path("paper/figures")
RES = br.OUT
SCALE_LABELS = {"block_group": "Block group", "tract": "Tract", "grid": "0.1° grid"}
# A second colour for the comparison lines, picked to sit beside the accent blue.
SECOND = {"light": "#c2410c", "dark": "#f97316"}


def style(ax, theme):
    ax.set_facecolor(theme["surface"])
    ax.tick_params(colors=theme["muted"], labelsize=8.5)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("bottom", "left"):
        ax.spines[spine].set_color(theme["axis"])
    ax.grid(color=theme["gridline"], linewidth=1, zorder=0)
    ax.set_axisbelow(True)


def tradeoff(results: dict, theme: dict, mode: str, out: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.4), facecolor=theme["surface"], sharey=True)
    fig.suptitle("A surge-depth step trigger cannot keep both errors low (Hurricane Ian, Lee County)",
                 color=theme["primary"], fontsize=11.5, fontweight="bold", x=0.02, ha="left")
    for ax, scale in zip(axes, ("block_group", "tract")):
        c = pd.DataFrame(results["events"]["ian"][scale]["step_curve"])
        c = c[c.threshold_ft > 0]
        style(ax, theme)
        ax.axvspan(0, 0.2, ymin=0, ymax=0.2 / 0.9, color=theme["accent"], alpha=0.08, zorder=1)
        ax.plot(c.missed_loss_share, c.false_trigger_share, color=theme["accent"], linewidth=1.8, zorder=2)
        ax.scatter(c.missed_loss_share, c.false_trigger_share, s=26, color=theme["accent"],
                   edgecolors=theme["surface"], linewidths=1, zorder=3)
        for _, r in c.iterrows():
            if r.threshold_ft in (0.25, 0.5, 1, 2, 3, 5):
                ax.annotate(f"{r.threshold_ft:g} ft", (r.missed_loss_share, r.false_trigger_share),
                            textcoords="offset points", xytext=(6, 4), fontsize=8, color=theme["secondary"])
        ax.set_xlim(0, 0.9)
        ax.set_ylim(0, 0.9)
        ax.set_title(SCALE_LABELS[scale], color=theme["primary"], fontsize=10, pad=6)
        ax.set_xlabel("Share of insured loss outside the trigger (missed)", color=theme["secondary"], fontsize=9)
    axes[0].set_ylabel("Share of triggered policies with no material loss", color=theme["secondary"], fontsize=9)
    axes[0].text(0.01, 0.015, "both < 20%", color=theme["accent"], fontsize=8, transform=axes[0].transData)
    fig.text(0.02, 0.01, f"Material loss: ≥ {results['material_loss']:.0%} of insured value per policy. "
             f"Units with ≥ {results['min_policies']} policies. Weighted by policies in force.",
             color=theme["muted"], fontsize=8)
    fig.tight_layout(rect=(0, 0.04, 1, 0.95))
    fig.savefig(out, dpi=200, facecolor=theme["surface"])
    plt.close(fig)


def payouts(results: dict, theme: dict, mode: str, out: Path) -> None:
    d = br.load(br.EVENT_UNITS["ian"], "block_group", results["min_policies"])
    fig, ax = plt.subplots(figsize=(7.5, 4.6), facecolor=theme["surface"])
    style(ax, theme)
    ax.scatter(d.depth, d.loss, s=np.sqrt(d.policies) * 1.6, color=theme["muted"], alpha=0.45,
               edgecolors="none", zorder=2, label="Block group (size = policies)")
    grid = pd.DataFrame({"depth": np.linspace(0, d.depth.max(), 400)})
    lines = {"step": (theme["primary"], "-"), "ramp": (theme["accent"], "-"), "binned": (SECOND[mode], "--")}
    for name, fit in br.SHAPES.items():
        params, predict = fit(d, results["alpha"])
        color, ls = lines[name]
        ax.plot(grid.depth, predict(grid), color=color, linestyle=ls, linewidth=2, zorder=3, label=name)
    ax.set_xlabel("Mean SLOSH MOM depth, Category 1 high tide (ft)", color=theme["secondary"], fontsize=9)
    ax.set_ylabel("Loss per insured policy (damage ratio)", color=theme["secondary"], fontsize=9)
    ax.set_title("Fitted payouts against Ian losses, block groups", color=theme["primary"],
                 fontsize=11, fontweight="bold", loc="left")
    leg = ax.legend(frameon=False, fontsize=8.5, labelcolor=theme["secondary"])
    for h in leg.legend_handles[:1]:
        h.set_sizes([20])
    fig.tight_layout()
    fig.savefig(out, dpi=200, facecolor=theme["surface"])
    plt.close(fig)


def residuals(results: dict, theme: dict, mode: str, out: Path) -> None:
    r = pd.read_csv(RES / "ian_block_group_residuals.csv")
    fig, ax = plt.subplots(figsize=(6.6, 7.0), facecolor=theme["surface"])
    style(ax, theme)
    ax.grid(False)
    lim = np.nanpercentile(np.abs(r.residual), 97)
    sc = ax.scatter(r.lon, r.lat, c=r.residual, cmap="RdBu", vmin=-lim, vmax=lim,
                    s=np.sqrt(r.policies) * 1.8, edgecolors=theme["axis"], linewidths=0.3, zorder=2)
    ax.set_aspect(1 / np.cos(np.radians(r.lat.mean())))
    cb = fig.colorbar(sc, ax=ax, orientation="horizontal", shrink=0.75, pad=0.09, aspect=40)
    cb.set_label("Loss − payout (red: over-paid, blue: under-paid)", color=theme["secondary"], fontsize=8.5)
    cb.ax.tick_params(colors=theme["muted"], labelsize=8)
    mi = results["events"]["ian"]["block_group"]["where_ramp_payout"]["residual_morans_i"]
    ax.set_title(f"Where a ramp payout misses Ian losses\n"
                 f"Moran's I of residuals = {mi['I']:.2f} (p = {mi['p_perm']:.3f})",
                 color=theme["primary"], fontsize=10.5, fontweight="bold", loc="left")
    ax.set_xlabel("Longitude (block-group centres, size = policies)", color=theme["secondary"], fontsize=9)
    ax.set_ylabel("Latitude", color=theme["secondary"], fontsize=9)
    fig.tight_layout()
    fig.savefig(out, dpi=200, facecolor=theme["surface"])
    plt.close(fig)


def main() -> None:
    results = json.loads((RES / "results.json").read_text())
    FIGURES.mkdir(parents=True, exist_ok=True)
    for mode, theme in THEMES.items():
        for name, fn in (("tradeoff", tradeoff), ("payouts", payouts), ("residuals", residuals)):
            out = FIGURES / f"basis-risk-{name}-{mode}.png"
            fn(results, theme, mode, out)
            print(f"Wrote {out}")


if __name__ == "__main__":
    main()
