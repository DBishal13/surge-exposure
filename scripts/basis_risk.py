"""Basis risk of a SLOSH-MOM surge-depth parametric trigger vs Hurricane Ian NFIP losses.

Research plan: research-hub papers/surge-basis-risk/PLAN.md (opportunity map H1).

Treats mean MOM depth per unit as a hypothetical parametric trigger and asks how
well it would have matched insured losses in Lee County, FL. Reads the per-unit
tables written by validate_units.py, so no downloads are needed.

Loss per unit = claim rate x mean damage ratio, i.e. the expected damage ratio
per insured policy. Insured losses only: buildings without NFIP policies are
invisible here (see paper section 8).

    python scripts/basis_risk.py                 # block group and tract, defaults
    python scripts/basis_risk.py --material 0.10 --min-policies 50

Outputs: paper/data/basis_risk/{unit}_thresholds.csv and results.json.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

UNITS = Path("paper/data/units")
OUT = Path("paper/data/basis_risk")
THRESHOLDS_FT = [0.0, 0.25, 0.5, 0.75, 1, 1.5, 2, 2.5, 3, 4, 5, 6]


def load(unit: str, min_policies: int) -> pd.DataFrame:
    d = pd.read_csv(UNITS / f"{unit}.csv")
    d = d[d.policies >= min_policies].copy()
    d["loss"] = d.claim_rate * d.mean_damage_ratio.fillna(0.0)
    return d


def step_curve(d: pd.DataFrame, material: float) -> pd.DataFrame:
    """Error rates of a step trigger at each depth threshold, weighted by policies."""
    w = d.policies
    insured_loss = d.loss * w
    material_loss = d.loss >= material
    rows = []
    for t in THRESHOLDS_FT:
        trig = d.mean_surge_ft >= t
        triggered_policies = w[trig].sum()
        rows.append({
            "threshold_ft": t,
            "units_triggered": int(trig.sum()),
            "policies_triggered": float(triggered_policies),
            # share of triggered policies sitting in units with no material loss
            "false_trigger_share": float(w[trig & ~material_loss].sum() / triggered_policies)
            if triggered_policies else np.nan,
            # share of total insured loss in units the trigger would not pay
            "missed_loss_share": float(insured_loss[~trig].sum() / insured_loss.sum()),
            # share of material-loss units the trigger misses
            "missed_material_units": float((material_loss & ~trig).sum() / material_loss.sum()),
        })
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--material", type=float, default=0.05,
                    help="loss per policy that counts as a material loss (default 0.05)")
    ap.add_argument("--min-policies", type=int, default=20)
    args = ap.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    results = {"material_loss": args.material, "min_policies": args.min_policies, "units": {}}
    for unit in ["block_group", "tract", "grid"]:
        d = load(unit, args.min_policies)
        curve = step_curve(d, args.material)
        curve.to_csv(OUT / f"{unit}_thresholds.csv", index=False)
        results["units"][unit] = {
            "n_units": int(len(d)),
            "policies": float(d.policies.sum()),
            "material_loss_units": int((d.loss >= args.material).sum()),
            "pearson_depth_loss": float(d.mean_surge_ft.corr(d.loss)),
            "spearman_depth_loss": float(d.mean_surge_ft.corr(d.loss, method="spearman")),
        }
        print(f"\n{unit}: {len(d)} units, {int(d.policies.sum())} policies")
        print(curve.round(2).to_string(index=False))
    (OUT / "results.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
