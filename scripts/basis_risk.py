"""Basis risk of a SLOSH-MOM surge-depth parametric trigger against NFIP insured losses.

Research plan: research-hub papers/surge-basis-risk/PLAN.md (opportunity map H1).

Treats mean MOM depth per census unit as a hypothetical parametric index and
asks how well payouts built on it would have matched insured losses. Reads the
per-unit tables written by validate_units.py (no downloads):

    paper/data/units/          Ian, Lee County      (validate_units.py)
    paper/data/units_helene/   Helene, Pinellas     (validate_units.py --event helene)

Loss per unit = claim rate x mean damage ratio: the expected building damage
ratio per insured policy. Payouts are in the same unit (fraction of insured
value). Everything is weighted by policies in force. Insured losses only.

Three payout shapes, all functions of depth alone:
  step      pays a constant above a depth threshold (what most products sell)
  linear    an expectile regression line in depth, floored at zero
  binned    a monotone expectile per depth band

Basis risk is the asymmetric squared error of Maier & Scherer (arXiv
2505.02607): weight alpha where the payout falls short of the loss, 1 - alpha
where it overshoots. alpha = 0.5 is plain mean squared error.

Reports (per event and unit scale):
  - step-trigger threshold curves: false-trigger share and missed-loss share (H1)
  - in-event spatial-block cross-validated basis risk per payout shape (H2)
  - transfer: fit on one event, score on another; Spearman of depth vs loss (H5)
  - block-bootstrap 95% CIs on the basis-risk differences

    python scripts/basis_risk.py                       # every event with unit tables
    python scripts/basis_risk.py --alpha 0.7           # penalise under-payment more
    python scripts/basis_risk.py --material 0.10 --min-policies 50

Outputs: paper/data/basis_risk/  ({event}_{unit}_thresholds.csv, results.json)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

EVENT_UNITS = {"ian": Path("paper/data/units"), "helene": Path("paper/data/units_helene")}
OUT = Path("paper/data/basis_risk")
SCALES = ("block_group", "tract")
THRESHOLDS_FT = [0.0, 0.25, 0.5, 0.75, 1, 1.5, 2, 2.5, 3, 4, 5, 6]
DEPTH_BANDS_FT = [0.0, 0.25, 0.5, 1, 2, 3, 5, np.inf]
CV_FOLDS = 5
BOOTSTRAP_REPS = 1000
SEED = 42


# ---------------------------------------------------------------- data

def load(units_dir: Path, scale: str, min_policies: int) -> pd.DataFrame | None:
    path = units_dir / f"{scale}.csv"
    if not path.exists():
        return None
    d = pd.read_csv(path, dtype={scale: str})
    d = d[d.policies >= min_policies].copy()
    d["loss"] = d.claim_rate * d.mean_damage_ratio.fillna(0.0)
    d["depth"] = d.mean_surge_ft
    return d.reset_index(drop=True)


# ---------------------------------------------------------------- basis risk

def basis_risk(loss, payout, w, alpha: float) -> float:
    """Policy-weighted asymmetric squared error (alpha on under-payment)."""
    loss, payout, w = map(np.asarray, (loss, payout, w))
    e = loss - payout
    k = np.where(e > 0, alpha, 1 - alpha)
    return float(np.sum(w * k * e * e) / np.sum(w))


def weighted_expectile(y, w, alpha: float, iters: int = 100) -> float:
    """The alpha-expectile of y with weights w (fixed-point iteration)."""
    y, w = np.asarray(y, float), np.asarray(w, float)
    if len(y) == 0:
        return 0.0
    m = float(np.average(y, weights=w))
    for _ in range(iters):
        k = np.where(y > m, alpha, 1 - alpha) * w
        m_new = float(np.sum(k * y) / np.sum(k))
        if abs(m_new - m) < 1e-12:
            break
        m = m_new
    return m


# ---------------------------------------------------------------- payout shapes

def fit_step(d: pd.DataFrame, alpha: float):
    """Best threshold and constant payout above it (expectile of triggered losses)."""
    best = None
    for t in THRESHOLDS_FT[1:]:
        trig = d.depth >= t
        if trig.sum() < 3:
            continue
        c = weighted_expectile(d.loss[trig], d.policies[trig], alpha)
        br = basis_risk(d.loss, np.where(trig, c, 0.0), d.policies, alpha)
        if best is None or br < best[0]:
            best = (br, t, c)
    _, t, c = best
    return {"threshold_ft": t, "payout": c}, lambda x: np.where(x.depth >= t, c, 0.0)


def fit_linear(d: pd.DataFrame, alpha: float, iters: int = 200):
    """Linear expectile regression of loss on depth (IRLS), floored at zero."""
    X = np.column_stack([np.ones(len(d)), d.depth])
    y, w = d.loss.to_numpy(), d.policies.to_numpy(float)
    beta = np.linalg.lstsq(X * np.sqrt(w)[:, None], y * np.sqrt(w), rcond=None)[0]
    for _ in range(iters):
        k = w * np.where(y > X @ beta, alpha, 1 - alpha)
        new = np.linalg.solve(X.T @ (X * k[:, None]), X.T @ (k * y))
        if np.allclose(new, beta, atol=1e-12):
            break
        beta = new
    b0, b1 = map(float, beta)
    return {"intercept": b0, "slope_per_ft": b1}, lambda x: np.clip(b0 + b1 * x.depth, 0, None)


def fit_binned(d: pd.DataFrame, alpha: float):
    """Expectile per depth band, forced non-decreasing in depth."""
    bands = pd.cut(d.depth, DEPTH_BANDS_FT, right=False)
    vals = [weighted_expectile(d.loss[bands == b], d.policies[bands == b], alpha) if (bands == b).any() else np.nan
            for b in bands.cat.categories]
    vals = pd.Series(vals).ffill().fillna(0.0).cummax().to_numpy()

    def predict(x):
        idx = pd.cut(x.depth, DEPTH_BANDS_FT, right=False).cat.codes.to_numpy()
        return vals[np.clip(idx, 0, len(vals) - 1)]
    return {"bands_ft": [str(b) for b in DEPTH_BANDS_FT], "payouts": [float(v) for v in vals]}, predict


SHAPES = {"step": fit_step, "linear": fit_linear, "binned": fit_binned}


# ---------------------------------------------------------------- analyses

def step_curve(d: pd.DataFrame, material: float) -> pd.DataFrame:
    """Error rates of a step trigger at each threshold, weighted by policies."""
    w = d.policies
    insured_loss = d.loss * w
    material_loss = d.loss >= material
    rows = []
    for t in THRESHOLDS_FT:
        trig = d.depth >= t
        tp = w[trig].sum()
        rows.append({
            "threshold_ft": t,
            "units_triggered": int(trig.sum()),
            "policies_triggered": float(tp),
            # share of triggered policies sitting in units with no material loss
            "false_trigger_share": float(w[trig & ~material_loss].sum() / tp) if tp else np.nan,
            # share of total insured loss in units the trigger would not pay
            "missed_loss_share": float(insured_loss[~trig].sum() / insured_loss.sum()),
            # share of material-loss units the trigger misses
            "missed_material_units": float((material_loss & ~trig).sum() / max(material_loss.sum(), 1)),
        })
    return pd.DataFrame(rows)


def cv_predictions(d: pd.DataFrame, alpha: float) -> dict[str, np.ndarray]:
    """Out-of-fold payouts per shape; folds are whole spatial blocks."""
    rng = np.random.default_rng(SEED)
    blocks = d["block"].unique()
    fold_of = dict(zip(blocks, rng.permutation(len(blocks)) % CV_FOLDS))
    fold = d["block"].map(fold_of).to_numpy()
    preds = {s: np.zeros(len(d)) for s in SHAPES}
    for f in range(CV_FOLDS):
        train, test = d[fold != f], d[fold == f]
        if len(test) == 0 or len(train) < 10:
            continue
        for name, fit in SHAPES.items():
            _, predict = fit(train, alpha)
            preds[name][fold == f] = predict(test)
    return preds


def bootstrap_diff(d: pd.DataFrame, p_a, p_b, alpha: float) -> list[float]:
    """95% block-bootstrap CI for basis_risk(a) - basis_risk(b) on the same units."""
    rng = np.random.default_rng(SEED)
    groups = [np.flatnonzero(d["block"].to_numpy() == g) for g in d["block"].unique()]
    loss, w = d.loss.to_numpy(), d.policies.to_numpy(float)
    draws = []
    for _ in range(BOOTSTRAP_REPS):
        idx = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        draws.append(basis_risk(loss[idx], p_a[idx], w[idx], alpha) - basis_risk(loss[idx], p_b[idx], w[idx], alpha))
    return [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))]


def score(d: pd.DataFrame, preds: dict[str, np.ndarray], alpha: float) -> dict:
    """Basis risk per shape, plus CIs on each fitted shape vs the step trigger.
    The no-payout baseline shows how much of the loss any trigger explains."""
    out = {"no_payout": basis_risk(d.loss, np.zeros(len(d)), d.policies, alpha)}
    for name, p in preds.items():
        out[name] = basis_risk(d.loss, p, d.policies, alpha)
    for name in ("linear", "binned"):
        out[f"{name}_minus_step_ci95"] = bootstrap_diff(d, preds[name], preds["step"], alpha)
    return out


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--alpha", type=float, default=0.5,
                    help="weight on under-payment in the basis-risk loss (default 0.5 = MSE)")
    ap.add_argument("--material", type=float, default=0.05,
                    help="loss per policy that counts as a material loss (default 0.05)")
    ap.add_argument("--min-policies", type=int, default=20)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    results = {"alpha": args.alpha, "material_loss": args.material, "min_policies": args.min_policies,
               "events": {}, "transfer": {}}
    data: dict[tuple[str, str], pd.DataFrame] = {}
    for event, units_dir in EVENT_UNITS.items():
        for scale in SCALES:
            d = load(units_dir, scale, args.min_policies)
            if d is None:
                continue
            data[event, scale] = d
            curve = step_curve(d, args.material)
            curve.to_csv(OUT / f"{event}_{scale}_thresholds.csv", index=False)
            fits = {name: fit(d, args.alpha)[0] for name, fit in SHAPES.items()}
            results["events"].setdefault(event, {})[scale] = {
                "n_units": int(len(d)),
                "policies": float(d.policies.sum()),
                "material_loss_units": int((d.loss >= args.material).sum()),
                "spearman_depth_loss": float(stats.spearmanr(d.depth, d.loss)[0]),
                "pearson_depth_loss": float(stats.pearsonr(d.depth, d.loss)[0]),
                "fitted_on_all_units": fits,
                "cross_validated_basis_risk": score(d, cv_predictions(d, args.alpha), args.alpha),
            }
            print(f"\n== {event} / {scale}: {len(d)} units, {int(d.policies.sum())} policies")
            print(curve.round(2).to_string(index=False))
            print("  cross-validated basis risk:",
                  {k: (round(v, 5) if isinstance(v, float) else [round(x, 5) for x in v])
                   for k, v in results["events"][event][scale]["cross_validated_basis_risk"].items()})

    # Transfer (H5): fit each shape on one event, score on the other at the same scale.
    for (src, scale), d_src in data.items():
        for (dst, scale2), d_dst in data.items():
            if src == dst or scale != scale2:
                continue
            preds = {name: fit(d_src, args.alpha)[1](d_dst) for name, fit in SHAPES.items()}
            results["transfer"][f"{src}->{dst}/{scale}"] = score(d_dst, preds, args.alpha)
            print(f"\n== transfer {src} -> {dst} / {scale}:",
                  {k: round(v, 5) for k, v in results["transfer"][f"{src}->{dst}/{scale}"].items()
                   if isinstance(v, float)})

    (OUT / "results.json").write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    print(f"\nwrote {OUT}/results.json")


if __name__ == "__main__":
    main()
