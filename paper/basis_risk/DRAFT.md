# Basis risk of a storm-surge parametric trigger: Hurricane Ian results (working draft)

Status: Ian (Lee County) complete. Helene (Pinellas) code ready, data not yet pulled.
Plan and hypotheses: research-hub `papers/surge-basis-risk/PLAN.md` (written before
these runs). Every number here comes from `paper/data/basis_risk/results.json` and
`sensitivity.csv`, produced by `scripts/basis_risk.py --sensitivity`.

## Setup

- **Index:** mean SLOSH MOM depth (Category 1, high tide) over the buildings in a unit.
- **Loss:** claim rate × mean building damage ratio, i.e. the expected damage ratio per
  insured policy. Insured losses only.
- **Units:** 2020 block groups (458 with ≥ 20 policies, 133,154 policies), tracts (200),
  and the 0.1° grid (34). Everything is weighted by policies in force at landfall.
- **Payouts**, each zero where the index is below its threshold:
  - *step*: a fixed payout above a depth threshold;
  - *ramp*: zero below a threshold, then rising linearly with depth;
  - *binned*: a payout per depth band, never decreasing.
- **Basis risk:** policy-weighted asymmetric squared error between loss and payout
  (Maier & Scherer, arXiv 2505.02607). α weights under-payment. α = 0.5 (plain
  squared error) unless stated.
- **Out of sample:** 5-fold cross-validation with whole spatial blocks (0.1° cells)
  held out together. 95% CIs come from a 1,000-rep spatial block bootstrap.

A first version used a free linear fit. It had a positive intercept (it paid 2.6% of
insured value at zero depth), so it paid every policy in the county, including dry
inland ones. That is not a product anyone would sell, so it was replaced by the ramp.
The binned payout's lowest band (< 0.25 ft) is also forced to zero for the same reason.

## Results

### H1. No step threshold keeps both errors low. Supported at the 5% and 10% loss cutoffs, not at 2%.

![Trade-off](../figures/basis-risk-tradeoff-light.png)

At block-group level, a 0.5 ft trigger misses 6% of insured loss, but 42% of the
policies it pays sit in units without material loss (≥ 5%). Raising the threshold to
3 ft cuts that false-trigger share to 23%, but the trigger then misses 53% of the loss.
The best balance is at 1.5 ft, where both errors are about 30% (30% false trigger,
28% missed). Tracts behave the same way: 35% and 28% at 1.5 ft.

This depends on what counts as a material loss. With a 2% cutoff, a 1 ft trigger gets
both errors to 18% (block groups), and for tracts any trigger from 0.25 to 0.75 ft
keeps both under 20% (best: 16% each at 0.75 ft). With 10%, the best block-group balance is 46% false trigger and 28% missed.
The minimum-policies rule (20 vs 50) changes none of this.

### H2. A fitted payout shape does not beat the step trigger. Not supported at block-group or tract scale.

![Payouts](../figures/basis-risk-payouts-light.png)

| Scale | No payout | Step | Ramp | Binned | Ramp − step (95% CI) |
|---|---|---|---|---|---|
| Block group | 8.19 | 4.78 (−42%) | 4.57 (−44%) | 5.85 (−29%) | [−2.09, 1.88] |
| Tract | 7.00 | 3.97 (−43%) | 4.06 (−42%) | 5.21 (−26%) | [−2.14, 3.10] |
| 0.1° grid | 4.16 | 2.42 (−42%) | 1.52 (−63%) | 2.67 (−36%) | [−1.08, −0.29] |

Cross-validated basis risk × 10⁻³; % is the reduction against paying nothing.

Any depth-based payout removes about 40% of the basis risk of having no cover. Beyond
that, payout shape barely matters at block-group or tract scale. The ramp is
nominally best at block-group level, but its CI against the step trigger spans zero.
The binned payout is worst everywhere: with only a few units in the deeper bands it
overfits. On the 0.1° grid the ramp beats the step clearly (CI below zero), but there
are only 34 grid cells. Across the 18 sensitivity settings (α 0.5/0.7/0.9, cutoff
2/5/10%, min policies 20/50), the ramp beats the step significantly on the grid in 6
and at block-group or tract scale in none.

The fitted step pays 11.9% of insured value above 0.5 ft at block-group level. The
ramp pays 3.5% per foot from 0 ft.

### H3. Where basis risk falls: partly supported, and not the way the plan expected.

Using the cross-validated ramp at block-group level:

| Group | Units | Policies | Mean loss | Basis risk ×10⁻³ | Under-pay part | Over-pay part | Payout ÷ loss |
|---|---|---|---|---|---|---|---|
| Mostly SFHA (≥ 50% of policies) | 297 | 115,256 | 8.3% | 5.3 | 3.7 | 1.5 | 0.83 |
| Mostly non-SFHA | 161 | 17,898 | 0.1% | 0.0 | 0.0 | 0.0 | 0.21 |
| Low take-up tercile | 153 | 9,649 | 3.6% | 4.9 | 4.9 | 0.0 | 0.17 |
| Mid take-up | 152 | 32,031 | 7.5% | 6.1 | 6.1 | 0.1 | 0.35 |
| High take-up | 153 | 91,474 | 7.5% | 4.0 | 2.1 | 1.9 | 1.03 |

Absolute basis risk sits almost entirely in the SFHA, simply because that is where
the losses are. The sharper result is about **direction**. The trigger pays roughly the
right total where take-up is high (payout ÷ loss 1.03), but in low- and mid-take-up
block groups it pays only 17–35% of the insured loss, and almost all of their basis
risk is under-payment. The same holds outside the SFHA (0.21 vs 0.83; the block-bootstrap
CI on the difference, −1.04 to −0.26, excludes zero). Tracts show the same pattern;
there the SFHA CI just includes zero (−1.04 to 0.18).

In words: where few buildings are insured, the insured ones that do claim are losing
more than the surge map says they should. That is consistent with losses there coming
from something the MOM envelope doesn't capture (rain, river flow, wave action, or
older and lower buildings). Helene will show whether it holds in another county.

### Spatial pattern

![Residuals](../figures/basis-risk-residuals-light.png)

Ramp residuals are strongly clustered (Moran's I = 0.35, p = 0.001 at block-group level;
0.26 for tracts; 0.11, p = 0.03 on the grid). Two clusters stand out on the map:

- **Under-payment** along a line running east-northeast from about −81.87, 26.65 to
  −81.71, 26.72, which follows the Caloosahatchee River upstream of Fort Myers;
- **Over-payment** along the southern coast near −81.9, 26.4, where MOM depths are high
  but the insured damage ratio per policy is lower than the ramp predicts.

These place names come from reading coordinates off the map. They should be checked
against block-group geometry before they go in the paper.

### H4. Finer units do not give lower basis risk. Not supported.

Measured against paying nothing, the step trigger removes 42%, 43% and 42% of basis
risk at block-group, tract and grid scale; the ramp removes 44%, 42% and 63%. So the
coarsest unit looks best. That is mostly an averaging effect: a grid cell pools
hundreds of policies, so its loss is smoother and easier to fit. It does not mean a
policyholder is better protected by a coarser trigger. The basis risk each policyholder
faces inside a cell is invisible at that scale. This needs to be said plainly in the
paper rather than reported as a scale result.

### H5. Transfer to a second storm. Pending.

`basis_risk.py` fits each payout on Ian and scores it on Helene (and the reverse) as
soon as `paper/data/units_helene/` exists. Run from a normal terminal (OpenFEMA and the
Census TIGER server were unreachable from the sandboxed sessions):

```
python scripts/validate_units.py --event helene
python scripts/basis_risk.py --sensitivity
python scripts/plot_basis_risk.py
```

## What this means for the paper

1. The headline is H1 plus H3: a surge-depth trigger cuts basis risk by about 40%
   against no cover, but no threshold keeps both errors low at a 5% loss cutoff, and the
   remaining error is systematic. It under-pays in low-take-up and non-SFHA areas.
2. H2 is a useful negative: on one storm, payout shape matters much less than the
   choice of trigger and threshold. Expectile-optimal shapes don't help out of sample
   at the scales a product would use.
3. H4 should be reframed as a caution about aggregation, not a finding.
4. Everything rests on one storm in one county until Helene is in.

## Open items

- Pull Helene (Pinellas) and rerun; check the NFIP event code the script picks.
- Check the two residual clusters against geometry and local reports.
- Decide whether loss should use payouts in dollars as well as damage ratios.
- Google Scholar and venue competitor pass (PLAN.md) before writing the introduction.
