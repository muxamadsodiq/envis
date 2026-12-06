"""Sample calibrated Sentinel-2 scenes inside the released loss polygons."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re

import numpy as np
import rasterio
from rasterio.transform import rowcol
from rasterio.windows import Window
from rasterio.warp import transform
from shapely.geometry import shape

def sites_from_loss(features):
    sites = []
    for feature in features:
        point = shape(feature["geometry"]).representative_point()
        prop = feature["properties"]
        sites.append((prop["id"], int(prop["year"]), point.x, point.y))
    return sites


def staged_scene(job):
    path, inds, x, y, folder, metadata = job
    target = folder / (path.stem + ".npz")
    if target.exists():
        return target.name
    with rasterio.open(path) as src:
        row, col = map(np.asarray, rowcol(src.transform, x, y))
        inside = (row >= 0) & (col >= 0) & (row < src.height) & (col < src.width)
        row, col = row[inside], col[inside]
        if not len(row):
            return None
        block_height, block_width = src.block_shapes[0]
        occupied = (row // block_height) * src.width + col // block_width
        data = np.empty((len(row), 4), dtype=np.float32)
        for block in np.unique(occupied):
            take = np.flatnonzero(occupied == block)
            ri, ci = row[take], col[take]
            top, left = int(ri.min()), int(ci.min())
            win = Window(left, top, int(ci.max()) - left + 1, int(ri.max()) - top + 1)
            pixels = src.read([1, 2, 3, 4], window=win)
            data[take] = pixels[:, ri - top, ci - left].T
        acquired = src.tags()["acquired"]
        values = data / 10_000
    valid = np.isfinite(values).all(axis=1) & ((values > 0) & (values <= 1)).all(axis=1)
    orbit = re.search(r"_R(\d+)_", metadata.get("s2:product_uri", ""))
    tmp = target.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, positions=inds[inside][valid], reflectance=values[valid],
                        date=acquired, orbit=orbit.group(1) if orbit else "",
                        tile=path.stem.split("_")[1])
    tmp.replace(target)
    return target.name


def collect_staged(root, output, archive, catalogs, workers):
    manifest = json.loads((root / "manifest.json").read_text())
    sites = sites_from_loss(json.loads((root / "loss.geojson").read_text())["features"])
    (output / "sites.json").write_text(json.dumps({"generation": manifest.get("generated_at"), "sites": sites}))
    x, y = map(np.asarray, transform("EPSG:4326", "EPSG:32642",
                                     [s[2] for s in sites], [s[3] for s in sites]))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for year in sorted({site[1] for site in sites}, reverse=True):
            folder = output / str(year)
            folder.mkdir(exist_ok=True)
            candidates = np.array([i for i, (_, y, *_rest) in enumerate(sites) if y == year])
            catalog = json.loads((catalogs / f"{year}.json").read_text())[1]
            lookup = {entry["id"]: entry["properties"] for entry in catalog}
            jobs = [(path, candidates, x[candidates], y[candidates], folder, lookup.get(path.stem, {}))
                    for path in sorted((archive / str(year)).glob("*.tif"))]
            files = [name for name in pool.map(staged_scene, jobs) if name]
            (folder / "ready.json").write_text(json.dumps(sorted(files)))
            print(year, len(files), "staged scenes sampled", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("district", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--workers", default=4, type=int)
    p.add_argument("--staged", type=Path, required=True)
    p.add_argument("--catalogs", type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    collect_staged(args.district, args.output, args.staged, args.catalogs, args.workers)
