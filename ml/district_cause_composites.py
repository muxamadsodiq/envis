"""Extract real summer spectra at loss polygon samples for a dated-scene fallback."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

import numpy as np
from affine import Affine
from rasterio.transform import rowcol
from rasterio.warp import transform

from ml.collect_district_causes import sites_from_loss

BLOCK_SIZE = 7680


def extract(district, roots):
    manifest = json.loads((district / "manifest.json").read_text())
    sites = sites_from_loss(json.loads((district / "loss.geojson").read_text())["features"])
    xs, ys = map(np.asarray, transform("EPSG:4326", "EPSG:32642",
                                      [s[2] for s in sites], [s[3] for s in sites]))
    names = defaultdict(list)
    for index, (x, y) in enumerate(zip(xs, ys, strict=True)):
        block = (int(x // BLOCK_SIZE) * BLOCK_SIZE, int(y // BLOCK_SIZE) * BLOCK_SIZE)
        names[block].append(index)
    output = {}
    for (x, y), group in sorted(names.items()):
        for year in manifest["years"]:
            name = f"{x}_{y}-{year}.npz"
            for root in roots:
                path = root / name
                if not path.is_file():
                    continue
                with np.load(path, allow_pickle=False) as data:
                    affine = Affine(*data["transform"])
                    rows, cols = map(np.asarray, rowcol(affine, xs[group], ys[group]))
                    keep = (rows >= 0) & (rows < data["counts"].shape[0]) & (cols >= 0) & (cols < data["counts"].shape[1])
                    positions = np.asarray(group)[keep]
                    rows, cols = rows[keep], cols[keep]
                    valid = (data["counts"][rows, cols] >= 2) & data["inside"][rows, cols].astype(bool)
                    reflectance = data["bands"][:4, rows, cols].T.astype("float32") / 10_000
                    valid &= np.isfinite(reflectance).all(axis=1) & ((reflectance > 0) & (reflectance <= 1)).all(axis=1)
                for point, values in zip(positions[valid], reflectance[valid], strict=True):
                    output.setdefault(sites[point][0], {}).setdefault(str(year), values.round(5).tolist())
    return {"generation": manifest.get("generated_at"), "observations": output}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("district", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("roots", nargs="+", type=Path)
    args = parser.parse_args()
    result = extract(args.district, args.roots)
    args.output.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    print(len(result["observations"]), "candidate sample points with summer spectra")
