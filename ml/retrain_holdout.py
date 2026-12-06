"""Fetch the predeclared external evaluation composites using the Falakus collector."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import numpy as np

TILES = {"583680_4608000", "606720_4615680", "614400_4623360"}
YEARS = (2021, 2023, 2024, 2025)


def main():
    from forest.collect import blocks, composite, district

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("ml/cache/retrain-holdout-composites"))
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--year", type=int, choices=YEARS, action="append")
    parser.add_argument("--tile", choices=sorted(TILES), action="append")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("At least one worker is required")
    tile_ids = set(args.tile) if args.tile else TILES
    selected = [block for block in blocks(district()) if block[0] in tile_ids]
    if {block[0] for block in selected} != tile_ids:
        raise ValueError("The original boundary does not include all predeclared holdout tiles")
    args.output.mkdir(parents=True, exist_ok=True)

    def process(task):
        tile, region, grid, inside, year = task
        path = args.output / f"{tile}-{year}.npz"
        if path.exists():
            return
        bands, counts, sources = composite(region, grid, inside, year)
        data = np.where(np.isfinite(bands), np.clip(bands * 10000, 0, 32767), -32768).astype("int16")
        temporary = path.with_suffix(f".{uuid4().hex}.tmp")
        with temporary.open("wb") as stream:
            np.savez_compressed(stream, bands=data, counts=counts, inside=inside,
                                transform=np.asarray(grid["transform"])[:6], sources=json.dumps(sources))
        temporary.replace(path)
        usable = (counts[inside] >= 2).sum() / inside.sum()
        print(f"{tile} {year}: {usable:.1%} usable, {len(sources)} acquisitions", flush=True)

    tasks = [(*block, year) for year in (args.year or YEARS) for block in selected]
    with ThreadPoolExecutor(args.workers) as pool:
        list(pool.map(process, tasks))


if __name__ == "__main__":
    main()
