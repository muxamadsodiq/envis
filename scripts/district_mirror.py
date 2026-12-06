"""Prepare unsigned Azure transport URLs for exact Sentinel-2 product matches."""

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil

BAND_NAMES = dict(red="B04", nir="B08", swir16="B11", swir22="B12", green="B03", blue="B02", scl="SCL")


def product_id(source):
    product = source["properties"].get("s2:product_uri", "")
    return re.sub(r"_N\d{4}_", "_", product.removesuffix(".SAFE"))


def mirrored_catalog(source, alternate):
    collection, originals = source
    by_id = {item["id"]: item for item in alternate}
    records = []
    for original in originals:
        matching = by_id.get(product_id(original))
        if (matching is not None and all(name in matching["assets"] for name in BAND_NAMES.values())
                and matching["properties"].get("s2:processing_baseline") == original["properties"].get("s2:processing_baseline")):
            replacement = deepcopy(original)
            for asset, name in BAND_NAMES.items():
                replacement["assets"][asset]["href"] = matching["assets"][name]["href"].split("?", 1)[0]
            replacement["archive"] = "Microsoft Planetary Computer exact-product mirror"
            records.append(replacement)
        else:
            records.append(original)
    return collection, records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--earth-search", type=Path, required=True, help="District cache with AOI and yearly catalog")
    parser.add_argument("--mirror", type=Path, required=True, help="Unsigned Planetary Computer STAC search records")
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalog_name = f"{args.year}.json"
    source = json.loads((args.earth_search / "catalog" / catalog_name).read_text())
    mirror = json.loads(args.mirror.read_text())
    merged = mirrored_catalog(source, mirror)
    output = args.output / "catalog"
    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(args.earth_search / "aoi.geojson", args.output / "aoi.geojson")
    (output / catalog_name).write_text(json.dumps(merged, separators=(",", ":")))
    print(f"{sum('archive' in item for item in merged[1])} of {len(merged[1])} match exactly", flush=True)


if __name__ == "__main__":
    main()
