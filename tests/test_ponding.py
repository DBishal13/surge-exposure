import numpy as np
import pytest

from surge_exposure.data.ponding import prepare, simulate


def bowl(n=41, depth=2.0, rim=5.0):
    """Square plateau at `rim` with a cone-shaped pit in the middle."""
    y, x = np.mgrid[0:n, 0:n]
    r = np.hypot(x - n // 2, y - n // 2)
    dem = np.full((n, n), rim)
    pit = r < n // 4
    dem[pit] = rim - depth * (1 - r[pit] / (n // 4))
    return dem


def two_bowls_cascade():
    """Upper bowl (left, higher) spills right into a lower bowl, which
    spills off the right edge. Ground slopes down to the right."""
    rows, cols = 21, 61
    y, x = np.mgrid[0:rows, 0:cols]
    dem = 10.0 - 0.05 * x
    for cx, d in ((15, 1.0), (45, 1.0)):
        r = np.hypot(x - cx, y - rows // 2)
        pit = r < 6
        dem[pit] -= d * (1 - r[pit] / 6)
    # Walls on the top and bottom edges so water only leaves at the far right.
    dem[0, :] += 3
    dem[-1, :] += 3
    dem[:, 0] += 3
    return dem


def test_flat_ground_has_no_ponding():
    st = prepare(np.full((20, 20), 3.0), cell_size=1.0)
    res = simulate(st, rain=0.1)
    assert st.n_depressions == 0
    assert res.depth.max() == 0
    assert res.outflow_off_grid == pytest.approx(res.rain_volume)


@pytest.mark.parametrize("rain", [0.001, 0.01, 0.05, 0.5])
def test_mass_balance(rain):
    st = prepare(bowl(), cell_size=1.0)
    res = simulate(st, rain=rain, runoff_coeff=0.7)
    stored = res.stored.sum()
    assert stored + res.outflow_off_grid == pytest.approx(res.rain_volume, rel=1e-9)
    assert res.depth.sum() * st.cell_area == pytest.approx(stored, rel=1e-9)


def test_water_rises_with_rain_and_caps_at_spill_level():
    dem = bowl()
    st = prepare(dem, cell_size=1.0)
    d_small = simulate(st, rain=0.002).depth.max()
    d_big = simulate(st, rain=0.02).depth.max()
    d_huge = simulate(st, rain=10.0).depth.max()
    assert 0 < d_small < d_big <= d_huge
    # A full bowl never holds water above its rim.
    assert d_huge == pytest.approx(2.0, abs=1e-6)


def test_water_surface_is_flat_inside_a_depression():
    dem = bowl()
    st = prepare(dem, cell_size=1.0)
    res = simulate(st, rain=0.005)
    wet = res.depth > 0
    level = (dem + res.depth)[wet]
    assert level.max() - level.min() < 1e-9


def test_cell_size_scales_volume_not_depth():
    dem = bowl()
    a = simulate(prepare(dem, cell_size=1.0), rain=0.004).depth
    b = simulate(prepare(dem, cell_size=3.0), rain=0.004).depth
    np.testing.assert_allclose(a, b, atol=1e-12)


def test_upper_bowl_spills_into_lower_bowl():
    dem = two_bowls_cascade()
    st = prepare(dem, cell_size=1.0)
    assert st.n_depressions == 2
    left = st.labels[10, 15]
    right = st.labels[10, 45]
    assert left and right and left != right
    assert st.spill_to[left] == right
    assert st.spill_to[right] == 0

    res = simulate(st, rain=5.0)  # enough to fill everything
    assert res.stored[left] == pytest.approx(res.capacity[left])
    assert res.stored[right] == pytest.approx(res.capacity[right])
    # The lower bowl received its own runoff plus the upper bowl's overflow.
    own = st.terminal[right] * 5.0 * st.cell_area
    assert res.inflow[right] > own
    assert res.stored.sum() + res.outflow_off_grid == pytest.approx(res.rain_volume)


def test_min_depth_drops_noise_pits():
    dem = np.full((30, 30), 2.0)
    dem[5, 5] -= 0.01          # LiDAR noise pit
    dem[15:20, 15:20] -= 0.5   # real depression
    st = prepare(dem, cell_size=1.0, min_depth=0.05)
    assert st.n_depressions == 1
    assert st.labels[17, 17] > 0 and st.labels[5, 5] == 0


def test_nodata_cells_are_outlets():
    dem = bowl()
    dem[0, :] = np.nan
    st = prepare(dem, cell_size=1.0)
    res = simulate(st, rain=0.01)
    assert np.isnan(dem).sum() == dem.shape[1]
    assert res.stored.sum() + res.outflow_off_grid == pytest.approx(res.rain_volume)
    assert res.depth[0].sum() == 0


def test_runoff_coefficient_validation():
    st = prepare(bowl(), cell_size=1.0)
    with pytest.raises(ValueError):
        simulate(st, rain=0.01, runoff_coeff=1.5)
