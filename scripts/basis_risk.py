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

Three payout shapes, all functions of depth alone and all zero where the index
is below their threshold:
  step      pays a constant above a depth threshold (what most products sell)
  ramp      zero below a depth threshold, then rising linearly (expectile slope)
  binned    a monotone expectile per depth band

Basis risk is the asymmetric squared error of Maier & Scherer (arXiv
2505.02607): weight alpha where the payout falls short of the loss, 1 - alpha
where it overshoots. alpha = 0.5 is plain mean squared error.

Reports (per event and unit scale):
  - step-trigger threshold curves: false-trigger share and missed-loss share (H1)
  - in-event spatial-block cross-validated basis risk per payout shape (H2)
  - where (H3): out-of-fold basis risk by SFHA share and take-up tercile, plus
    Moran's I of the residuals; per-unit residuals saved for mapping
  - transfer: fit on one event, score on another; Spearman of depth vs loss (H5)
  - --sensitivity: repeat over alpha, material cutoff and minimum policies
  - block-bootstrap 95% CIs on the basis-risk differences

    python scripts/basis_risk.py                       # every event with unit tables
    python scripts/basis_risk.py --alpha 0.7           # penalise under-payment more
    python scripts/basis_risk.py --material 0.10 --min-policies 50
    python scripts/basis_risk.py --sensitivity         # adds sensitivity.csv

Outputs: paper/data/basis_risk/  ({event}_{unit}_thresholds.csv, {event}_{unit}_residuals.csv,
results.json, sensitivity.csv)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import sys

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_units import morans_i  # noqa: E402  (same Moran's I as the published analysis)

EVENT_UNITS = {"ian": Path("paper/data/units"), "helene": Path("paper/data/units_helene")}
OUT = Path("paper/data/basis_risk")
SCALES = ("block_group", "tract", "grid")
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


def fit_ramp(d: pd.DataFrame, alpha: float, iters: int = 200):
    """Zero below a depth threshold t, then rising linearly: b * (depth - t).
    For each candidate t the slope is an expectile regression through the
    origin (IRLS); t is the candidate with the lowest basis risk. Unlike a
    free linear fit, this pays nothing where the index says no surge."""
    y, w = d.loss.to_numpy(), d.policies.to_numpy(float)
    best = None
    for t in THRESHOLDS_FT:
        x = np.clip(d.depth.to_numpy() - t, 0, None)
        if (x > 0).sum() < 3:
            continue
        b = float(np.sum(w * x * y) / np.sum(w * x * x))
        for _ in range(iters):
            k = w * np.where(y > b * x, alpha, 1 - alpha)
            new = float(np.sum(k * x * y) / np.sum(k * x * x))
            if abs(new - b) < 1e-14:
                break
            b = new
        br = basis_risk(y, b * x, w, alpha)
        if best is None or br < best[0]:
            best = (br, t, b)
    _, t, b = best
    return {"threshold_ft": t, "slope_per_ft": b}, lambda z: b * np.clip(z.depth.to_numpy() - t, 0, None)


def fit_binned(d: pd.DataFrame, alpha: float):
    """Expectile per depth band, forced non-decreasing in depth. The lowest band
    (under 0.25 ft, effectively no modelled surge) pays nothing, as a real
    parametric product would."""
    bands = pd.cut(d.depth, DEPTH_BANDS_FT, right=False)
    vals = [weighted_expectile(d.loss[bands == b], d.policies[bands == b], alpha) if (bands == b).any() else np.nan
            for b in bands.cat.categories]
    vals[0] = 0.0
    vals = pd.Series(vals).ffill().fillna(0.0).cummax().to_numpy()

    def predict(x):
        idx = pd.cut(x.depth, DEPTH_BANDS_FT, right=False).cat.codes.to_numpy()
        return vals[np.clip(idx, 0, len(vals) - 1)]
    return {"bands_ft": [str(b) for b in DEPTH_BANDS_FT], "payouts": [float(v) for v in vals]}, predict


SHAPES = {"step": fit_step, "ramp": fit_ramp, "binned": fit_binned}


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
    for name in ("ramp", "binned"):
        out[f"{name}_minus_step_ci95"] = bootstrap_diff(d, preds[name], preds["step"], alpha)
    return out


def where(d: pd.DataFrame, payout: np.ndarray, alpha: float) -> tuple[dict, pd.DataFrame]:
    """Where basis risk concentrates (H3): out-of-fold basis risk by SFHA share and
    take-up tercile, split into under- and over-payment, with payout/loss ratios,
    a block-bootstrap CI on the SFHA gap and Moran's I of the residuals."""
    d = d.assign(payout=payout, residual=d.loss - payout,
                 sfha_share=d.policies_sfha / d.policies)
    d["sfha_group"] = np.where(d.sfha_share >= 0.5, "mostly_sfha", "mostly_non_sfha")
    d["take_up_tercile"] = pd.qcut(d.take_up.rank(method="first"), 3, labels=["low", "mid", "high"]).astype(str)
    w = d.policies.to_numpy(float)

    def parts(mask):
        """Basis risk split into under- and over-payment, and payout / loss."""
        if not mask.any():
            return {}
        e, ww = (d.loss - d.payout)[mask].to_numpy(), w[mask.to_numpy()]
        k = np.where(e > 0, alpha, 1 - alpha)
        return {
            "units": int(mask.sum()), "policies": float(ww.sum()),
            "mean_loss": float(np.average(d.loss[mask], weights=ww)),
            "basis_risk": float(np.sum(ww * k * e * e) / ww.sum()),
            "under_payment_part": float(np.sum(ww * k * e * e * (e > 0)) / ww.sum()),
            "over_payment_part": float(np.sum(ww * k * e * e * (e < 0)) / ww.sum()),
            "payout_to_loss": float(np.sum(ww * d.payout[mask]) / max(np.sum(ww * d.loss[mask]), 1e-12)),
        }

    out = {"sfha": {g: parts(d.sfha_group == g) for g in ("mostly_sfha", "mostly_non_sfha")},
           "take_up": {t: parts(d.take_up_tercile == t) for t in ("low", "mid", "high")}}

    # CI on payout/loss (non-SFHA) - payout/loss (SFHA), resampling spatial blocks
    rng = np.random.default_rng(SEED)
    groups = [np.flatnonzero(d["block"].to_numpy() == g) for g in d["block"].unique()]
    loss, pay, grp = d.loss.to_numpy(), d.payout.to_numpy(), d.sfha_group.to_numpy()

    def ratio(idx, g):
        i = idx[grp[idx] == g]
        denom = np.sum(w[i] * loss[i])
        return np.sum(w[i] * pay[i]) / denom if len(i) >= 3 and denom > 0 else np.nan

    draws = []
    for _ in range(BOOTSTRAP_REPS):
        idx = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        draws.append(ratio(idx, "mostly_non_sfha") - ratio(idx, "mostly_sfha"))
    draws = np.array(draws)[np.isfinite(draws)]
    out["sfha"]["non_minus_sfha_payout_to_loss_ci95"] = (
        [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))] if len(draws) else [float("nan")] * 2)
    out["residual_morans_i"] = morans_i(d.residual, d.lon, d.lat) if len(d) >= 10 else None
    cols = [c for c in d.columns if c in ("block_group", "tract", "grid")] + [
        "lon", "lat", "policies", "sfha_share", "take_up", "depth", "loss", "payout", "residual"]
    return out, d[cols]


def run(args, report: bool = True) -> dict:
    """Every analysis for one parameter set; returns the results dict."""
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
            preds = cv_predictions(d, args.alpha)
            where_res, residuals = where(d, preds["ramp"], args.alpha)
            if report:
                curve.to_csv(OUT / f"{event}_{scale}_thresholds.csv", index=False)
                residuals.to_csv(OUT / f"{event}_{scale}_residuals.csv", index=False)
            results["events"].setdefault(event, {})[scale] = {
                "n_units": int(len(d)),
                "policies": float(d.policies.sum()),
                "material_loss_units": int((d.loss >= args.material).sum()),
                "spearman_depth_loss": float(stats.spearmanr(d.depth, d.loss)[0]),
                "pearson_depth_loss": float(stats.pearsonr(d.depth, d.loss)[0]),
                "step_curve": curve.to_dict(orient="records"),
                "fitted_on_all_units": {name: fit(d, args.alpha)[0] for name, fit in SHAPES.items()},
                "cross_validated_basis_risk": score(d, preds, args.alpha),
                "where_ramp_payout": where_res,
            }
            if report:
                print(f"\n== {event} / {scale}: {len(d)} units, {int(d.policies.sum())} policies")
                print(curve.round(2).to_string(index=False))
                cv = results["events"][event][scale]["cross_validated_basis_risk"]
                print("  CV basis risk:", {k: (round(v, 5) if isinstance(v, float) else [round(x, 5) for x in v])
                                           for k, v in cv.items()})
                print("  where:", json.dumps(where_res, default=float)[:400])

    # Transfer (H5): fit each shape on one event, score on the other at the same scale.
    for (src, scale), d_src in data.items():
        for (dst, scale2), d_dst in data.items():
            if src == dst or scale != scale2:
                continue
            preds = {name: fit(d_src, args.alpha)[1](d_dst) for name, fit in SHAPES.items()}
            key = f"{src}->{dst}/{scale}"
            results["transfer"][key] = score(d_dst, preds, args.alpha)
            if report:
                print(f"\n== transfer {key}:",
                      {k: round(v, 5) for k, v in results["transfer"][key].items() if isinstance(v, float)})
    return results


def sensitivity(args) -> pd.DataFrame:
    """Headline numbers across alpha, material cutoff and minimum policies."""
    rows = []
    for alpha in (0.5, 0.7, 0.9):
        for material in (0.02, 0.05, 0.10):
            for min_pol in (20, 50):
                a = argparse.Namespace(alpha=alpha, material=material, min_policies=min_pol)
                res = run(a, report=False)
                for event, scales in res["events"].items():
                    for scale, r in scales.items():
                        cv = r["cross_validated_basis_risk"]
                        curve = pd.DataFrame(r["step_curve"]).set_index("threshold_ft")
                        rows.append({
                            "event": event, "scale": scale, "alpha": alpha, "material": material,
                            "min_policies": min_pol, "n_units": r["n_units"],
                            "spearman_depth_loss": r["spearman_depth_loss"],
                            "false_trigger_at_1ft": curve.loc[1, "false_trigger_share"],
                            "missed_loss_at_1ft": curve.loc[1, "missed_loss_share"],
                            "cv_no_payout": cv["no_payout"], "cv_step": cv["step"],
                            "cv_ramp": cv["ramp"], "cv_binned": cv["binned"],
                            "ramp_minus_step_lo": cv["ramp_minus_step_ci95"][0],
                            "ramp_minus_step_hi": cv["ramp_minus_step_ci95"][1],
                        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--alpha", type=float, default=0.5,
                    help="weight on under-payment in the basis-risk loss (default 0.5 = MSE)")
    ap.add_argument("--material", type=float, default=0.05,
                    help="loss per policy that counts as a material loss (default 0.05)")
    ap.add_argument("--min-policies", type=int, default=20)
    ap.add_argument("--sensitivity", action="store_true",
                    help="also repeat the analysis over alpha, material cutoff and minimum policies")
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    results = run(args)
    (OUT / "results.json").write_text(json.dumps(results, indent=1, default=float) + "\n", encoding="utf-8")
    print(f"\nwrote {OUT}/results.json")
    if args.sensitivity:
        sens = sensitivity(args)
        sens.to_csv(OUT / "sensitivity.csv", index=False)
        print(f"wrote {OUT}/sensitivity.csv ({len(sens)} rows)")


if __name__ == "__main__":
    main()
