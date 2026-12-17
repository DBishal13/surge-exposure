"""Robustness checks added for the NHESS pre-submission review.

Reads only the per-unit tables in paper/data/units/ and the high-water-mark
table in paper/data/categories/, so it reruns without any download. Needs
numpy and pandas only.

Outputs (paper/data/review/):
- sfha_take_up.csv       Pearson and Spearman, with block-bootstrap 95% CIs,
                         for SFHA / non-SFHA and take-up terciles at all three
                         units (reviewer point M1).
- thresholds.csv         claim-rate and damage-ratio correlations as the
                         inclusion thresholds change (M9).
- binomial.csv           binomial GLM of claims out of policies on Category 1
                         MOM depth, with a quasi-binomial dispersion (M8).
- coarse_steps.csv       the grid-versus-census-unit and count-versus-rate
                         changes taken one at a time (M7).
- hwm_by_area.csv        Category 1 MOM error at high-water marks by area,
                         for comparison with NHC's Ian report (M3).
- results.json           everything above in one file.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

UNITS = Path("paper/data/units")
HWM = Path("paper/data/categories/hwm_points.csv")
OUT = Path("paper/data/review")
FT = 0.3048
REPS = 2000
SEED = 42  # same as validate_units.py
MIN_POLICIES, MIN_BUILDINGS, MIN_DAMAGE_CLAIMS = 20, 50, 5


# ---------------------------------------------------------------- statistics

def pearson(x, y):
    return float(np.corrcoef(x, y)[0, 1])


def spearman(x, y):
    return pearson(pd.Series(x).rank().to_numpy(), pd.Series(y).rank().to_numpy())


def block_ci(x, y, blocks, f, reps=REPS, seed=SEED):
    """95% CI resampling whole spatial blocks, as in validate_units.py."""
    rng = np.random.default_rng(seed)
    x, y, blocks = np.asarray(x, float), np.asarray(y, float), np.asarray(blocks)
    groups = [np.flatnonzero(blocks == g) for g in np.unique(blocks)]
    draws = []
    for _ in range(reps):
        idx = np.concatenate([groups[i] for i in rng.integers(0, len(groups), len(groups))])
        if len(np.unique(x[idx])) > 2 and len(np.unique(y[idx])) > 2:
            draws.append(f(x[idx], y[idx]))
    return [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))] if draws else [None, None]


def correlate(d: pd.DataFrame, y: str, x: str = "mean_surge_ft") -> dict:
    d = d[d[y].notna() & np.isfinite(d[y])]
    if len(d) < 8:
        return {"n": int(len(d))}
    return {
        "n": int(len(d)), "blocks": int(d["block"].nunique()),
        "pearson": pearson(d[x], d[y]), "pearson_ci95": block_ci(d[x], d[y], d["block"], pearson),
        "spearman": spearman(d[x], d[y]), "spearman_ci95": block_ci(d[x], d[y], d["block"], spearman),
    }


def binomial_glm(k, n, x, iters=50):
    """Logit-link binomial GLM by IRLS. Returns coefficients, model SEs and
    quasi-binomial SEs (scaled by the Pearson dispersion)."""
    X = np.column_stack([np.ones_like(x), x])
    p0 = np.clip(k.sum() / n.sum(), 1e-6, 1 - 1e-6)
    beta = np.array([np.log(p0 / (1 - p0)), 0.0])
    for _ in range(iters):
        eta = X @ beta
        mu = 1 / (1 + np.exp(-eta))
        w = n * mu * (1 - mu)
        z = eta + (k - n * mu) / np.maximum(w, 1e-12)
        new = np.linalg.solve(X.T @ (w[:, None] * X), X.T @ (w * z))
        if np.max(np.abs(new - beta)) < 1e-10:
            beta = new
            break
        beta = new
    mu = 1 / (1 + np.exp(-(X @ beta)))
    w = n * mu * (1 - mu)
    cov = np.linalg.inv(X.T @ (w[:, None] * X))
    pearson_chi2 = float((((k - n * mu) ** 2) / np.maximum(w, 1e-12)).sum())
    dispersion = pearson_chi2 / (len(k) - 2)
    se = np.sqrt(np.diag(cov))
    # deviance-based pseudo R2 (McFadden-style, against the intercept-only model)
    def loglik(m):
        m = np.clip(m, 1e-12, 1 - 1e-12)
        return float((k * np.log(m) + (n - k) * np.log(1 - m)).sum())
    ll1, ll0 = loglik(mu), loglik(np.full_like(mu, k.sum() / n.sum()))
    return {
        "n_units": int(len(k)),
        "intercept": float(beta[0]), "slope_per_ft": float(beta[1]),
        "slope_per_m": float(beta[1] / FT),
        "odds_ratio_per_m": float(np.exp(beta[1] / FT)),
        "se_slope_per_ft": float(se[1]),
        "quasi_se_slope_per_ft": float(se[1] * np.sqrt(dispersion)),
        "pearson_dispersion": float(dispersion),
        "mcfadden_r2": float(1 - ll1 / ll0),
    }


# ---------------------------------------------------------------- analyses

def load(unit: str) -> pd.DataFrame:
    return pd.read_csv(UNITS / f"{unit}.csv")


def enough(d, min_pol=MIN_POLICIES, min_bld=MIN_BUILDINGS):
    return (d["policies"] >= min_pol) & (d["buildings"] >= min_bld)


def sfha_take_up() -> list[dict]:
    rows = []
    for unit in ("block_group", "tract", "grid"):
        d = load(unit)
        e = enough(d)
        groups = {
            "all": d[e],
            "sfha": d[d["policies_sfha"] >= MIN_POLICIES],
            "non_sfha": d[(d["policies"] - d["policies_sfha"]) >= MIN_POLICIES],
        }
        y_of = {"all": "claim_rate", "sfha": "claim_rate_sfha", "non_sfha": "claim_rate_non_sfha"}
        tercile = pd.qcut(d.loc[e, "take_up"], 3, labels=["low", "mid", "high"])
        for t in ("low", "mid", "high"):
            groups[f"take_up_{t}"] = d.loc[tercile[tercile == t].index]
            y_of[f"take_up_{t}"] = "claim_rate"
        for g, sub in groups.items():
            r = correlate(sub, y_of[g])
            rows.append({"unit": unit, "group": g, **flatten(r)})
    return rows


def thresholds() -> list[dict]:
    rows = []
    for unit in ("block_group", "tract"):
        d = load(unit)
        for min_pol in (10, 20, 50, 100):
            for min_bld in (25, 50, 100):
                e = enough(d, min_pol, min_bld)
                rows.append({"unit": unit, "outcome": "claim_rate", "min_policies": min_pol,
                             "min_buildings": min_bld, "min_damage_claims": None,
                             **flatten(correlate(d[e], "claim_rate"))})
        e = enough(d)
        for min_dc in (3, 5, 10, 20):
            rows.append({"unit": unit, "outcome": "damage_ratio", "min_policies": MIN_POLICIES,
                         "min_buildings": MIN_BUILDINGS, "min_damage_claims": min_dc,
                         **flatten(correlate(d[e & (d["damage_claims"] >= min_dc)], "mean_damage_ratio"))})
    return rows


def binomial() -> list[dict]:
    rows = []
    for unit in ("block_group", "tract", "grid"):
        d = load(unit)
        d = d[enough(d)]
        k = d["claims"].clip(upper=d["policies"]).to_numpy(float)
        rows.append({"unit": unit, **binomial_glm(k, d["policies"].to_numpy(float),
                                                    d["mean_surge_ft"].to_numpy(float))})
    return rows


def coarse_steps() -> list[dict]:
    """Change one thing at a time from the main design toward the coarse one.
    The coarse design also used all-years claims and a sampled exposure score;
    those inputs are not in the unit tables, so those two steps are not here."""
    rows = []
    for unit in ("block_group", "tract", "grid"):
        d = load(unit)
        d = d[enough(d)]
        for y, label in (("claim_rate", "claim rate (claims / policies)"),
                         ("claims", "raw claim count")):
            rows.append({"unit": unit, "outcome": label, **flatten(correlate(d, y))})
        dc = d[d["damage_claims"] >= MIN_DAMAGE_CLAIMS]
        for y, label in (("mean_damage_ratio", "mean damage ratio"), ("mean_payout_usd", "mean payout (USD)")):
            rows.append({"unit": unit, "outcome": label, **flatten(correlate(dc, y))})
    return rows


# Rough boxes around the places NHC's Ian report gives inundation ranges for
# (Bucci et al., 2023). Boxes are approximate and chosen by eye from the map;
# marks outside every box are "other".
AREAS = {
    "Fort Myers Beach / Estero Island": (-81.98, 26.38, -81.86, 26.47),
    "Sanibel and Captiva": (-82.26, 26.40, -82.00, 26.55),
    "Pine Island": (-82.20, 26.48, -82.04, 26.74),
    "Cape Coral": (-82.04, 26.53, -81.90, 26.74),
    "Fort Myers (Caloosahatchee)": (-81.90, 26.55, -81.70, 26.74),
}
NHC_RANGE_FT = {  # maximum inundation above ground, NHC TCR (Bucci et al., 2023)
    "Fort Myers Beach / Estero Island": "10-15",
    "Sanibel and Captiva": "9-13 (eastern Sanibel)",
    "Pine Island": "6-9",
    "Cape Coral": "6-9",
    "Fort Myers (Caloosahatchee)": "5-8",
}


def hwm_by_area() -> list[dict]:
    h = pd.read_csv(HWM)

    def area(r):
        for name, (x0, y0, x1, y1) in AREAS.items():
            if x0 <= r.longitude_dd <= x1 and y0 <= r.latitude_dd <= y1:
                return name
        return "other"

    h["area"] = h.apply(area, axis=1)
    rows = []
    for name, g in list(h.groupby("area")) + [("all", h)]:
        err = g["mom_cat1_ft"] - g["height_above_gnd"]
        rows.append({
            "area": name, "n": int(len(g)),
            "observed_mean_m": g["height_above_gnd"].mean() * FT,
            "observed_max_m": g["height_above_gnd"].max() * FT,
            "cat1_mean_m": g["mom_cat1_ft"].mean() * FT,
            "cat1_bias_m": err.mean() * FT,
            "cat1_rmse_m": float(np.sqrt((err ** 2).mean())) * FT,
            "cat4_bias_m": (g["mom_cat4_ft"] - g["height_above_gnd"]).mean() * FT,
            "nhc_max_inundation_ft": NHC_RANGE_FT.get(name, ""),
        })
    return rows


def flatten(r: dict) -> dict:
    out = {}
    for k, v in r.items():
        if isinstance(v, list):
            out[f"{k}_lo"], out[f"{k}_hi"] = v
        else:
            out[k] = v
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    results = {
        "sfha_take_up": sfha_take_up(),
        "thresholds": thresholds(),
        "binomial": binomial(),
        "coarse_steps": coarse_steps(),
        "hwm_by_area": hwm_by_area(),
    }
    for name, rows in results.items():
        pd.DataFrame(rows).to_csv(OUT / f"{name}.csv", index=False, float_format="%.4f")
    (OUT / "results.json").write_text(json.dumps(results, indent=2, default=float))
    for name, rows in results.items():
        print(f"\n== {name}")
        print(pd.DataFrame(rows).to_string(index=False, float_format=lambda v: f"{v:.3f}"))


if __name__ == "__main__":
    main()
