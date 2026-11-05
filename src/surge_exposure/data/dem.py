"""Get a bare-earth DEM for an area: USGS 3DEP, or a GeoTIFF you already have.

3DEP is served by USGS's public ImageServer. We ask it for a GeoTIFF already
projected to the local UTM zone (NAD83), so cells are square metres and the
ponding math can use a single cell size.
"""

from __future__ import annotations

import math
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import Affine

from surge_exposure.config import settings

MAX_PIXELS = 4000  # per side; the service rejects very large requests


@dataclass
class Dem:
    elevation: np.ndarray     # metres, NaN where missing
    transform: Affine
    crs: str
    cell_size: float          # metres

    @property
    def shape(self):
        return self.elevation.shape


def utm_epsg(lon: float, lat: float) -> int:
    """NAD83 UTM zone EPSG code (269xx). Covers the conterminous US."""
    zone = int(math.floor((lon + 180) / 6) + 1)
    if lat < 0 or not 10 <= zone <= 19:
        raise ValueError("3DEP fetch supports conterminous US locations only")
    return 26900 + zone


def _project_bbox(bbox, epsg):
    from pyproj import Transformer

    tr = Transformer.from_crs(4326, epsg, always_xy=True)
    xs, ys = zip(*(tr.transform(x, y) for x in (bbox[0], bbox[2]) for y in (bbox[1], bbox[3])))
    return min(xs), min(ys), max(xs), max(ys)


def auto_resolution(bbox_lonlat, finest_m: float = 1.0) -> float:
    """Finest whole-metre cell size that keeps the bbox within MAX_PIXELS."""
    epsg = utm_epsg((bbox_lonlat[0] + bbox_lonlat[2]) / 2, (bbox_lonlat[1] + bbox_lonlat[3]) / 2)
    xmin, ymin, xmax, ymax = _project_bbox(bbox_lonlat, epsg)
    span = max(xmax - xmin, ymax - ymin)
    return float(max(finest_m, math.ceil(span / MAX_PIXELS)))


def export_url(bbox_lonlat, resolution_m: float = 1.0) -> tuple[str, int, tuple]:
    """Build the 3DEP exportImage request for a lon/lat bbox.

    Returns (url, epsg, projected_bbox).
    """
    w, s, e, n = bbox_lonlat
    epsg = utm_epsg((w + e) / 2, (s + n) / 2)
    xmin, ymin, xmax, ymax = _project_bbox(bbox_lonlat, epsg)
    # Snap to the resolution grid so the transform is exact.
    xmin = math.floor(xmin / resolution_m) * resolution_m
    ymin = math.floor(ymin / resolution_m) * resolution_m
    cols = math.ceil((xmax - xmin) / resolution_m)
    rows = math.ceil((ymax - ymin) / resolution_m)
    if max(cols, rows) > MAX_PIXELS:
        raise ValueError(
            f"Area is {cols}x{rows} cells at {resolution_m} m. Use a smaller bbox "
            f"or a coarser resolution (limit {MAX_PIXELS} per side)."
        )
    xmax = xmin + cols * resolution_m
    ymax = ymin + rows * resolution_m
    params = {
        "bbox": f"{xmin},{ymin},{xmax},{ymax}",
        "bboxSR": epsg,
        "imageSR": epsg,
        "size": f"{cols},{rows}",
        "format": "tiff",
        "pixelType": "F32",
        "noData": -9999,
        "noDataInterpretation": "esriNoDataMatchAny",
        "interpolation": "RSP_BilinearInterpolation",
        "f": "image",
    }
    return settings.dem_3dep_export_url + "?" + urllib.parse.urlencode(params), epsg, (xmin, ymin, xmax, ymax)


def fetch_3dep(bbox_lonlat, out_path: str | Path, resolution_m: float = 1.0,
               timeout: float = 120) -> Path:
    """Download a 3DEP DEM GeoTIFF for a lon/lat bbox to out_path."""
    url, _, _ = export_url(bbox_lonlat, resolution_m)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "surge-exposure"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if not data.startswith((b"II*\x00", b"MM\x00*")):
        raise RuntimeError("3DEP did not return a GeoTIFF: " + data[:300].decode("utf8", "replace"))
    out_path.write_bytes(data)
    return out_path


def read_dem(path: str | Path) -> Dem:
    """Read a projected GeoTIFF DEM in metres. Rejects geographic (degree) CRSs."""
    with rasterio.open(path) as src:
        if src.crs is None or src.crs.is_geographic:
            raise ValueError("DEM must be in a projected CRS with metre units (e.g. UTM)")
        z = src.read(1, masked=True).astype("float64").filled(np.nan)
        z[z <= -9000] = np.nan
        xres, yres = src.res
        if abs(xres - yres) > 1e-6 * max(xres, yres):
            raise ValueError(f"DEM cells must be square (got {xres} x {yres})")
        return Dem(z, src.transform, src.crs.to_string(), float(xres))


def write_raster(path: str | Path, array: np.ndarray, like: Dem, nodata: float = -9999.0) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.where(np.isfinite(array), array, nodata).astype("float32")
    with rasterio.open(
        path, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
        dtype="float32", crs=like.crs, transform=like.transform, nodata=nodata,
        compress="deflate",
    ) as dst:
        dst.write(arr, 1)
    return path
