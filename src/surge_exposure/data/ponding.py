"""Rainfall ponding by fill-and-spill on a bare-earth DEM.

Why this exists
---------------
This project's validation study (paper/paper.md) found that roughly 30% of
Hurricane Ian NFIP claims in Lee County came from inland, rainfall-driven
flooding that the storm-surge term cannot see. This module models that
missing hazard: where rain collects on the ground, and how deep. It adds a
`pond_ft` column per building, next to `surge_ft`.

Method
------
1. Priority-flood (Barnes et al. 2014) fills every closed depression up to
   its spill elevation. While flooding we record each cell's flood parent
   and the order it was reached.
2. Cells where filled > ground form depressions, labelled as connected
   components.
3. Every other cell drains by steepest descent (D8) on the ground surface,
   falling back to its flood parent on flats. Following those pointers sends
   each cell to a depression or off the grid, which gives each depression its
   contributing catchment.
4. Each depression receives rain x runoff coefficient x catchment area.
   It stores up to its capacity; any excess spills out through its pour
   point and is routed (along flood-parent pointers) to the next depression
   downstream, or off the grid. Depressions are processed in reverse flood
   order, which is a valid topological order for the spill graph.
5. Inside each depression the stored volume sets a flat water level, solved
   exactly from the sorted ground elevations.

Known simplifications (documented, not hidden)
----------------------------------------------
* Nested depressions are treated as one basin at their shared spill level.
  Water levels across the whole basin, even if the rain fell in only one
  sub-basin. This overstates spread at low rainfall in compound basins.
* No infiltration over time, no storm drains, no rainfall timing. The
  runoff coefficient stands in for all of that.
* Bare-earth DEM: buildings are not barriers. Results are ground ponding,
  not water inside a structure.

All internal math is in DEM units (metres for USGS 3DEP).
"""

from __future__ import annotations

import argparse
import heapq
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
from rasterio import features
from scipy import ndimage
from shapely.geometry import Point

from surge_exposure.data.dem import (
    Dem,
    auto_resolution,
    fetch_3dep,
    read_dem,
    write_raster,
)

# 8-neighbour offsets and their distances in cell units.
_OFFSETS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
_DIST = np.array([np.sqrt(2.0) if dr and dc else 1.0 for dr, dc in _OFFSETS])


@dataclass
class FloodState:
    """Everything the ponding solve needs, computed once per DEM.

    Reuse it across rainfall scenarios: only `simulate` depends on rain.
    """

    dem: np.ndarray
    valid: np.ndarray
    filled: np.ndarray
    labels: np.ndarray            # 0 = not in a depression, 1..n = depression id
    n_depressions: int
    terminal: np.ndarray          # per depression id: catchment cell count
    spill_to: np.ndarray          # per depression id: downstream depression id, 0 = off grid
    order: np.ndarray             # depression ids, upstream first
    cell_area: float
    _groups: dict = field(default_factory=dict, repr=False)


def _neighbours(r: int, c: int, rows: int, cols: int):
    for dr, dc in _OFFSETS:
        rr, cc = r + dr, c + dc
        if 0 <= rr < rows and 0 <= cc < cols:
            yield rr * cols + cc


def priority_flood(dem: np.ndarray, valid: np.ndarray):
    """Fill depressions. Returns (filled, parent, pop_order) as flat arrays.

    parent[i] is the cell that flooded i (-1 for seeds and invalid cells).
    pop_order[i] is the order cell i was finalized (-1 for invalid cells).
    """
    rows, cols = dem.shape
    n = rows * cols
    z = dem.ravel()
    ok = valid.ravel()
    filled = np.where(ok, z, np.nan).astype(np.float64)
    parent = np.full(n, -1, dtype=np.int64)
    pop_order = np.full(n, -1, dtype=np.int64)
    closed = ~ok.copy()

    # Seeds: valid cells on the grid edge or touching nodata.
    invalid_near = ndimage.binary_dilation(~valid, structure=np.ones((3, 3), bool))
    edge = np.zeros_like(valid)
    edge[0, :] = edge[-1, :] = edge[:, 0] = edge[:, -1] = True
    seeds = np.flatnonzero((edge | invalid_near).ravel() & ok)

    heap: list = []
    counter = 0
    for i in seeds:
        closed[i] = True
        heap.append((z[i], counter, int(i)))
        counter += 1
    heapq.heapify(heap)

    k = 0
    while heap:
        level, _, i = heapq.heappop(heap)
        pop_order[i] = k
        k += 1
        r, c = divmod(i, cols)
        for j in _neighbours(r, c, rows, cols):
            if closed[j]:
                continue
            closed[j] = True
            nz = max(level, z[j])
            filled[j] = nz
            parent[j] = i
            heapq.heappush(heap, (nz, counter, j))
            counter += 1

    return filled, parent, pop_order


def _steepest_receiver(dem: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """Flat index of each cell's steepest strictly-lower neighbour, -1 if none."""
    rows, cols = dem.shape
    big = np.where(valid, dem, np.inf)
    pad = np.pad(big, 1, constant_values=np.inf)
    best_slope = np.zeros(dem.shape)
    best_k = np.full(dem.shape, -1, dtype=np.int64)
    for k, (dr, dc) in enumerate(_OFFSETS):
        nb = pad[1 + dr: 1 + dr + rows, 1 + dc: 1 + dc + cols]
        with np.errstate(invalid="ignore"):
            slope = (big - nb) / _DIST[k]
        slope = np.where(np.isfinite(slope), slope, 0.0)
        better = slope > best_slope
        best_slope = np.where(better, slope, best_slope)
        best_k = np.where(better, k, best_k)

    rr, cc = np.indices(dem.shape)
    dr = np.array([o[0] for o in _OFFSETS])
    dc = np.array([o[1] for o in _OFFSETS])
    safe_k = np.clip(best_k, 0, 7)
    recv = (rr + dr[safe_k]) * cols + (cc + dc[safe_k])
    recv = np.where((best_k >= 0) & valid, recv, -1)
    return recv.ravel()


def _upstream_first(spill_to: np.ndarray, n_dep: int) -> np.ndarray:
    """Topological order of the spill graph (Kahn). Any cycle, which equal
    spill levels could in principle create, is broken by sending its members'
    overflow off the grid so mass is still conserved."""
    while True:
        indeg = np.bincount(spill_to[1:], minlength=n_dep + 1)
        indeg[0] = 0
        queue = [d for d in range(1, n_dep + 1) if indeg[d] == 0]
        order = []
        while queue:
            d = queue.pop()
            order.append(d)
            t = spill_to[d]
            if t:
                indeg[t] -= 1
                if indeg[t] == 0:
                    queue.append(t)
        if len(order) == n_dep:
            return np.array(order, dtype=np.int64)
        # Every unplaced node sits on or below a cycle; cut one cycle edge.
        placed = set(order)
        stuck = next(d for d in range(1, n_dep + 1) if d not in placed and spill_to[d])
        spill_to[stuck] = 0


def prepare(dem: np.ndarray, cell_size: float, nodata: float | None = None,
            min_depth: float = 0.0) -> FloodState:
    """Run the rain-independent analysis for a DEM.

    min_depth: depressions shallower than this (DEM units) are treated as
    noise and filled flat, so they neither store water nor capture runoff.
    """
    dem = np.asarray(dem, dtype=np.float64)
    valid = np.isfinite(dem)
    if nodata is not None:
        valid &= dem != nodata
    rows, cols = dem.shape
    n = rows * cols

    filled, parent, pop_order = priority_flood(dem, valid)
    depth = np.where(valid.ravel(), filled - dem.ravel(), 0.0)
    in_dep = (depth > 1e-9).reshape(dem.shape)

    labels, n_dep = ndimage.label(in_dep, structure=np.ones((3, 3), bool))
    if min_depth > 0 and n_dep:
        max_depth = ndimage.maximum(depth.reshape(dem.shape), labels, index=np.arange(1, n_dep + 1))
        keep = np.concatenate([[False], np.asarray(max_depth) >= min_depth])
        labels = np.where(keep[labels], labels, 0)
        labels, n_dep = ndimage.label(labels > 0, structure=np.ones((3, 3), bool))
    flat_labels = labels.ravel()

    # Routing surface: ground, except dropped noise pits are filled flat so
    # water passes straight through them instead of circling.
    dropped = in_dep & (labels == 0)
    route = np.where(dropped, filled.reshape(dem.shape), dem)

    # Pointer graph: depression cells -> their depression sentinel; others
    # -> steepest lower neighbour, else flood parent, else off-grid sentinel.
    OUT = n
    recv = _steepest_receiver(route, valid)
    nxt = np.empty(n + 1 + n_dep, dtype=np.int64)
    nxt[n:] = np.arange(n, n + 1 + n_dep)
    fallback = np.where(parent >= 0, parent, OUT)
    nxt[:n] = np.where(recv >= 0, recv, fallback)
    nxt[:n] = np.where(valid.ravel(), nxt[:n], OUT)
    dep_cells = flat_labels > 0
    nxt[:n][dep_cells] = n + flat_labels[dep_cells]

    # Pointer jumping: every cell ends at a sentinel in O(log path) rounds.
    for _ in range(64):
        jumped = nxt[nxt]
        if np.array_equal(jumped, nxt):
            break
        nxt = jumped
    else:  # pragma: no cover - would mean a cycle in the drainage graph
        raise RuntimeError("drainage pointers did not converge")

    term = nxt[:n] - n                      # 0 = off grid, k = depression k
    term = np.where(valid.ravel(), term, 0)
    catchment_cells = np.bincount(term[valid.ravel()], minlength=n_dep + 1)

    # Spill routing: the first cell of each depression to be flooded was
    # reached from its pour point. Follow flood parents from there until we
    # leave this depression and land in another one, or reach a seed.
    spill_to = np.zeros(n_dep + 1, dtype=np.int64)
    first_pop = np.full(n_dep + 1, np.iinfo(np.int64).max)
    first_cell = np.full(n_dep + 1, -1, dtype=np.int64)
    dep_idx = np.flatnonzero(dep_cells)
    for i in dep_idx:  # vectorizable, but depressions are few relative to cells
        d = flat_labels[i]
        if pop_order[i] < first_pop[d]:
            first_pop[d] = pop_order[i]
            first_cell[d] = i
    for d in range(1, n_dep + 1):
        j = parent[first_cell[d]]   # the pour point, just outside depression d
        target = 0
        while j >= 0:
            lab = flat_labels[j]
            if lab != 0 and lab != d:
                target = lab        # flood path enters another depression
                break
            if lab == 0 and term[j] != d:
                target = term[j]    # overflow runs downhill to its terminal
                break
            j = parent[j]           # rim cell that drains back in: keep walking out
        spill_to[d] = target

    order = _upstream_first(spill_to, n_dep)

    groups = {}
    if n_dep:
        sort_idx = np.argsort(flat_labels[dep_idx], kind="stable")
        sorted_cells = dep_idx[sort_idx]
        bounds = np.searchsorted(flat_labels[sorted_cells], np.arange(1, n_dep + 2))
        for d in range(1, n_dep + 1):
            groups[d] = sorted_cells[bounds[d - 1]:bounds[d]]

    return FloodState(
        dem=dem, valid=valid, filled=filled.reshape(dem.shape), labels=labels,
        n_depressions=n_dep, terminal=catchment_cells, spill_to=spill_to,
        order=order, cell_area=float(cell_size) ** 2, _groups=groups,
    )


def _water_level(z: np.ndarray, volume: float, cell_area: float) -> float:
    """Flat water level that holds `volume` over ground cells z (unsorted)."""
    zs = np.sort(z)
    # Volume needed to bring water up to zs[k] using the k lowest cells.
    cum = np.cumsum(zs)
    k_idx = np.arange(1, zs.size + 1)
    need = (zs * k_idx - cum) * cell_area   # water up to level zs[k-1] over k cells
    k = int(np.searchsorted(need, volume, side="right"))  # cells that get wet
    k = max(k, 1)
    return (volume / cell_area + cum[k - 1]) / k


@dataclass
class PondingResult:
    depth: np.ndarray             # water depth per cell, DEM units
    stored: np.ndarray            # per depression id: stored volume
    capacity: np.ndarray          # per depression id: full capacity
    inflow: np.ndarray            # per depression id: runoff + spill received
    outflow_off_grid: float       # volume leaving the area
    rain_volume: float            # total effective rain volume on valid cells


def simulate(state: FloodState, rain: float, runoff_coeff: float = 1.0) -> PondingResult:
    """Pond `rain` (DEM units, e.g. metres) with a runoff coefficient (0-1).

    Mass balance holds exactly: rain_volume = sum(stored) + outflow_off_grid.
    """
    if not 0.0 <= runoff_coeff <= 1.0:
        raise ValueError("runoff_coeff must be between 0 and 1")
    eff = rain * runoff_coeff
    a = state.cell_area
    nd = state.n_depressions
    dem_flat = state.dem.ravel()
    filled_flat = state.filled.ravel()

    capacity = np.zeros(nd + 1)
    for d, cells in state._groups.items():
        capacity[d] = float(np.sum(filled_flat[cells] - dem_flat[cells])) * a

    inflow = state.terminal.astype(np.float64) * eff * a
    off_grid = inflow[0]
    inflow[0] = 0.0
    received = inflow.copy()
    stored = np.zeros(nd + 1)

    for d in state.order:
        vol = received[d]
        s = min(vol, capacity[d])
        stored[d] = s
        excess = vol - s
        if excess > 0:
            tgt = state.spill_to[d]
            if tgt == 0:
                off_grid += excess
            else:
                received[tgt] += excess

    depth = np.zeros(dem_flat.size)
    for d, cells in state._groups.items():
        if stored[d] <= 0:
            continue
        if stored[d] >= capacity[d] - 1e-12:
            depth[cells] = filled_flat[cells] - dem_flat[cells]
            continue
        h = _water_level(dem_flat[cells], stored[d], a)
        depth[cells] = np.clip(h - dem_flat[cells], 0.0, None)

    rain_volume = float(state.valid.sum()) * eff * a
    return PondingResult(
        depth=depth.reshape(state.dem.shape), stored=stored, capacity=capacity,
        inflow=received, outflow_off_grid=float(off_grid), rain_volume=rain_volume,
    )


# ---------------------------------------------------------------------------
# Building and address sampling
# ---------------------------------------------------------------------------

M_TO_FT = 3.28084
WET_M = 0.03  # ~1 inch: below this we call the ground damp, not ponded


def sample_pond_depth(gdf: gpd.GeoDataFrame, depth_m: np.ndarray, dem: Dem,
                      buffer_m: float = 3.0, prefix: str = "pond") -> gpd.GeoDataFrame:
    """Add {prefix}_ft (max depth), {prefix}_ft_mean and {prefix}_wet_frac per
    footprint. `pond_ft` mirrors `surge_ft` from storm_surge.sample_surge_class.

    Each footprint is grown by `buffer_m` first: on a bare-earth DEM the
    building itself is ground, and the water that matters pools at the walls.
    Footprints outside the DEM get NaN.
    """
    out = gdf.copy()
    geoms = out.geometry.to_crs(dem.crs).buffer(buffer_m)
    ids = np.arange(1, len(out) + 1)
    zone = features.rasterize(
        zip(geoms, ids), out_shape=depth_m.shape, transform=dem.transform,
        fill=0, all_touched=True, dtype="int32",
    )
    d = np.nan_to_num(depth_m, nan=0.0)
    counts = ndimage.sum(np.ones_like(d), zone, index=ids)
    with np.errstate(invalid="ignore", divide="ignore"):  # empty zones -> NaN below
        dmax = np.asarray(ndimage.maximum(d, zone, index=ids), dtype=float)
        dmean = np.asarray(ndimage.mean(d, zone, index=ids), dtype=float)
        wet = np.asarray(ndimage.mean((d >= WET_M).astype(float), zone, index=ids), dtype=float)
    missing = np.asarray(counts) == 0
    out[f"{prefix}_ft"] = np.where(missing, np.nan, dmax * M_TO_FT)
    out[f"{prefix}_ft_mean"] = np.where(missing, np.nan, dmean * M_TO_FT)
    out[f"{prefix}_wet_frac"] = np.where(missing, np.nan, wet)
    return out


def depth_at_point(lon: float, lat: float, depth_m: np.ndarray, dem: Dem,
                   radius_m: float = 15.0) -> dict:
    """Ponding around an address point: max and mean depth within radius_m."""
    pt = gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(dem.crs).iloc[0]
    mask = features.geometry_mask([pt.buffer(radius_m)], out_shape=depth_m.shape,
                                  transform=dem.transform, invert=True, all_touched=True)
    if not mask.any():
        raise ValueError("Point is outside the DEM")
    d = np.nan_to_num(depth_m[mask], nan=0.0)
    return {
        "radius_m": radius_m,
        "max_ft": round(float(d.max()) * M_TO_FT, 2),
        "mean_ft": round(float(d.mean()) * M_TO_FT, 2),
        "wet_frac": round(float((d >= WET_M).mean()), 3),
    }


# ---------------------------------------------------------------------------
# Command line:  python -m surge_exposure.data.ponding --help
#
#   python -m surge_exposure.data.ponding --bbox -80.072,26.700,-80.060,26.710 \
#       --rain-in 3 6 10 --runoff 0.6 --point 26.7053,-80.0660 --out data/ponding/wpb
# ---------------------------------------------------------------------------

IN_TO_M = 0.0254


def _floats(text: str, n: int) -> list[float]:
    vals = [float(v) for v in text.split(",")]
    if len(vals) != n:
        raise argparse.ArgumentTypeError(f"expected {n} comma-separated numbers")
    return vals


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m surge_exposure.data.ponding", description="Rainfall ponding on a bare-earth DEM.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--bbox", type=lambda s: _floats(s, 4), help="west,south,east,north in degrees (fetches USGS 3DEP)")
    src.add_argument("--dem", type=Path, help="existing projected GeoTIFF DEM in metres")
    p.add_argument("--resolution", type=float, default=None, help="3DEP cell size in metres (default: finest that fits, min 1)")
    p.add_argument("--rain-in", type=float, nargs="+", default=[3.0, 6.0, 10.0], help="storm totals in inches")
    p.add_argument("--runoff", type=float, default=0.6, help="runoff coefficient 0-1 (default 0.6)")
    p.add_argument("--min-depth-cm", type=float, default=3.0, help="ignore depressions shallower than this (LiDAR noise)")
    p.add_argument("--point", type=lambda s: _floats(s, 2), help="lat,lon of an address to report")
    p.add_argument("--buildings", type=Path, help="building footprints (any format GeoPandas reads)")
    p.add_argument("--out", type=Path, required=True, help="output folder")
    return p


def run(args) -> dict:
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    if args.bbox:
        res_m = args.resolution or auto_resolution(args.bbox)
        dem_path = fetch_3dep(args.bbox, out / "dem.tif", res_m)
    else:
        dem_path = args.dem
    dem = read_dem(dem_path)

    t0 = time.time()
    state = prepare(dem.elevation, dem.cell_size, min_depth=args.min_depth_cm / 100.0)
    summary = {
        "dem": str(dem_path),
        "cells": int(np.isfinite(dem.elevation).sum()),
        "cell_size_m": dem.cell_size,
        "depressions": state.n_depressions,
        "runoff_coeff": args.runoff,
        "prepare_seconds": round(time.time() - t0, 2),
        "scenarios": [],
    }

    gdf = gpd.read_file(args.buildings) if args.buildings else None

    cell_area = dem.cell_size ** 2
    for rain_in in args.rain_in:
        res = simulate(state, rain_in * IN_TO_M, args.runoff)
        tag = f"{rain_in:g}in"
        write_raster(out / f"ponding_depth_{tag}.tif", np.where(state.valid, res.depth, np.nan), dem)
        wet = res.depth >= WET_M
        scen = {
            "rain_in": rain_in,
            "wet_area_m2": round(float(wet.sum() * cell_area), 1),
            "wet_share": round(float(wet.sum() / max(summary["cells"], 1)), 4),
            "max_depth_ft": round(float(res.depth.max() * M_TO_FT), 2),
            "stored_m3": round(float(res.stored.sum()), 1),
            "left_area_m3": round(res.outflow_off_grid, 1),
            "full_depressions": int(np.sum(res.stored[1:] >= res.capacity[1:] - 1e-9)),
        }
        if args.point:
            lat, lon = args.point
            scen["point"] = depth_at_point(lon, lat, res.depth, dem)
        if gdf is not None:
            gdf = sample_pond_depth(gdf, res.depth, dem, prefix=f"pond_{tag}")
        summary["scenarios"].append(scen)

    if gdf is not None:
        gdf.to_crs(4326).to_file(out / "buildings_ponding.geojson", driver="GeoJSON")
        summary["buildings"] = len(gdf)

    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not 0 <= args.runoff <= 1:
        print("--runoff must be between 0 and 1", file=sys.stderr)
        return 2
    summary = run(args)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
