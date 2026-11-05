import json
from urllib.parse import parse_qs, urlparse

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from surge_exposure.data import ponding
from surge_exposure.data.dem import auto_resolution, export_url, read_dem, utm_epsg
from surge_exposure.data.ponding import (
    depth_at_point,
    prepare,
    sample_pond_depth,
    simulate,
)
from surge_exposure.pipeline import add_rainfall_ponding

# A 200 m x 200 m patch in West Palm Beach, in NAD83 / UTM 17N.
EPSG = 26917
X0, Y0 = 590000.0, 2955000.0


def synthetic_dem(tmp_path, n=200):
    """Gentle slope with one 0.6 m deep basin centred in the patch."""
    y, x = np.mgrid[0:n, 0:n]
    z = 3.0 + 0.002 * x
    r = np.hypot(x - n / 2, y - n / 2)
    pit = r < 30
    z[pit] -= 0.6 * (1 - r[pit] / 30)
    path = tmp_path / "dem.tif"
    with rasterio.open(path, "w", driver="GTiff", height=n, width=n, count=1,
                       dtype="float32", crs=f"EPSG:{EPSG}",
                       transform=from_origin(X0, Y0 + n, 1.0, 1.0)) as dst:
        dst.write(z.astype("float32"), 1)
    return path


def footprints():
    in_basin = box(X0 + 95, Y0 + 95, X0 + 105, Y0 + 105)
    on_slope = box(X0 + 10, Y0 + 10, X0 + 20, Y0 + 20)
    outside = box(X0 + 5000, Y0 + 5000, X0 + 5010, Y0 + 5010)
    return gpd.GeoDataFrame({"name": ["basin", "slope", "outside"]},
                            geometry=[in_basin, on_slope, outside], crs=EPSG)


def test_utm_zone_for_florida():
    assert utm_epsg(-80.05, 26.7) == 26917   # Palm Beach
    assert utm_epsg(-82.6, 27.9) == 26917    # Tampa Bay
    assert utm_epsg(-87.2, 30.4) == 26916    # Pensacola


def test_export_url_is_a_projected_metre_grid():
    url, epsg, (xmin, ymin, xmax, ymax) = export_url((-80.072, 26.700, -80.060, 26.710), 1.0)
    q = parse_qs(urlparse(url).query)
    assert epsg == 26917 and q["imageSR"] == ["26917"] and q["format"] == ["tiff"]
    cols, rows = map(int, q["size"][0].split(","))
    assert cols == xmax - xmin and rows == ymax - ymin
    assert 1000 < cols < 1400 and 1000 < rows < 1200


def test_auto_resolution_keeps_requests_in_bounds():
    small = (-80.072, 26.700, -80.060, 26.710)
    county = (-82.3, 26.3, -81.6, 26.8)   # roughly Lee County
    assert auto_resolution(small) == 1.0
    res = auto_resolution(county)
    export_url(county, res)               # must not raise
    assert res > 1.0


def test_pipeline_adds_pond_ft_without_touching_score(tmp_path):
    dem_path = synthetic_dem(tmp_path)
    b = footprints()
    b["exposure_score"] = [0.1, 0.2, 0.3]
    out = add_rainfall_ponding(b, bbox=(0, 0, 0, 0), rain_in=6, dem_path=dem_path)
    assert list(out["exposure_score"]) == [0.1, 0.2, 0.3]
    assert out.loc[0, "pond_ft"] > 0.5 and out.loc[1, "pond_ft"] == 0


def test_export_url_rejects_huge_areas():
    with pytest.raises(ValueError):
        export_url((-80.5, 26.0, -80.0, 26.5), 1.0)


def test_building_scores(tmp_path):
    dem = read_dem(synthetic_dem(tmp_path))
    res = simulate(prepare(dem.elevation, dem.cell_size), rain=0.15, runoff_coeff=0.6)
    out = sample_pond_depth(footprints(), res.depth, dem)
    basin, slope, outside = out.itertuples()
    assert basin.pond_ft > 0.5 and basin.pond_wet_frac > 0.9
    assert slope.pond_ft == 0
    assert np.isnan(outside.pond_ft)


def test_depth_at_point(tmp_path):
    dem = read_dem(synthetic_dem(tmp_path))
    res = simulate(prepare(dem.elevation, dem.cell_size), rain=0.15, runoff_coeff=0.6)
    centre = gpd.GeoSeries.from_xy([X0 + 100], [Y0 + 100], crs=EPSG).to_crs(4326).iloc[0]
    got = depth_at_point(centre.x, centre.y, res.depth, dem)
    assert got["max_ft"] > 0.5


def test_cli_end_to_end(tmp_path):
    dem_path = synthetic_dem(tmp_path)
    fp = tmp_path / "fp.geojson"
    footprints().to_crs(4326).to_file(fp, driver="GeoJSON")
    centre = gpd.GeoSeries.from_xy([X0 + 100], [Y0 + 100], crs=EPSG).to_crs(4326).iloc[0]
    out = tmp_path / "run"
    code = ponding.main(["--dem", str(dem_path), "--rain-in", "1", "6", "--runoff", "0.6",
                     "--point", f"{centre.y},{centre.x}", "--buildings", str(fp), "--out", str(out)])
    assert code == 0
    s = json.loads((out / "summary.json").read_text())
    small, big = s["scenarios"]
    assert s["depressions"] == 1
    assert 0 < small["point"]["max_ft"] < big["point"]["max_ft"]
    assert (out / "ponding_depth_6in.tif").exists()
    b = gpd.read_file(out / "buildings_ponding.geojson")
    assert "pond_6in_ft" in b.columns and b.loc[0, "pond_6in_ft"] > 0
