"""Unit tests for the payout and basis-risk helpers in scripts/basis_risk.py."""

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd

spec = importlib.util.spec_from_file_location(
    "basis_risk", Path(__file__).resolve().parents[1] / "scripts" / "basis_risk.py")
br = importlib.util.module_from_spec(spec)
spec.loader.exec_module(br)


def test_expectile_half_is_weighted_mean():
    y, w = np.array([0.0, 1.0, 3.0]), np.array([1.0, 1.0, 2.0])
    assert np.isclose(br.weighted_expectile(y, w, 0.5), np.average(y, weights=w))


def test_expectile_increases_with_alpha():
    y, w = np.array([0.0, 0.1, 0.5, 0.9]), np.ones(4)
    assert br.weighted_expectile(y, w, 0.3) < br.weighted_expectile(y, w, 0.5) < br.weighted_expectile(y, w, 0.8)


def test_basis_risk_weights_under_payment():
    loss, w = np.array([1.0]), np.array([1.0])
    under = br.basis_risk(loss, np.array([0.0]), w, alpha=0.8)  # paid nothing on a loss of 1
    over = br.basis_risk(np.array([0.0]), np.array([1.0]), w, alpha=0.8)  # paid 1 on no loss
    assert np.isclose(under, 0.8) and np.isclose(over, 0.2)


def test_step_finds_the_true_threshold():
    depth = np.repeat([0.0, 0.5, 1.0, 2.0, 3.0, 4.0], 10)
    d = pd.DataFrame({"depth": depth, "loss": np.where(depth >= 2, 0.3, 0.0), "policies": 50.0})
    params, predict = br.fit_step(d, 0.5)
    # 1.5 and 2 ft split these depths identically, so either is optimal
    assert params["threshold_ft"] in (1.5, 2) and np.isclose(params["payout"], 0.3)
    assert np.isclose(br.basis_risk(d.loss, predict(d), d.policies, 0.5), 0.0)


def test_binned_is_monotone():
    rng = np.random.default_rng(0)
    depth = rng.uniform(0, 6, 300)
    d = pd.DataFrame({"depth": depth, "loss": np.clip(0.05 * depth + rng.normal(0, 0.05, 300), 0, 1),
                      "policies": 30.0})
    params, _ = br.fit_binned(d, 0.5)
    assert all(np.diff(params["payouts"]) >= 0)


def test_ramp_pays_nothing_below_threshold():
    depth = np.repeat([0.0, 0.5, 1.0, 2.0, 3.0, 4.0], 10)
    d = pd.DataFrame({"depth": depth, "loss": 0.05 * np.clip(depth - 1, 0, None), "policies": 40.0})
    params, predict = br.fit_ramp(d, 0.5)
    assert params["threshold_ft"] == 1 and np.isclose(params["slope_per_ft"], 0.05)
    assert np.all(predict(d)[depth <= 1] == 0)


def test_binned_pays_nothing_in_the_lowest_band():
    d = pd.DataFrame({"depth": [0.0] * 20 + [2.0] * 20, "loss": [0.02] * 20 + [0.2] * 20, "policies": 30.0})
    params, predict = br.fit_binned(d, 0.5)
    assert params["payouts"][0] == 0 and np.all(predict(d)[:20] == 0)
