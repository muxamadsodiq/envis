"""Index comparable GAEZ irrigated cells for a lightweight site lookup."""
import argparse
import json
from pathlib import Path


def load(path):
    return json.loads(path.read_text())


def store(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    temporary.replace(path)


def build(web):
    manifest = load(web / "data/crop-zones/manifest.json")
    selected = ("irrigated", "water", "yieldIrrigated")
    base = next(iter(manifest["crops"].values()))["irrigated"]["grid"]
    keys = ("bounds", "width", "height")
    grid = {key: base[key] for key in keys}
    cols, rows = grid["width"], grid["height"]
    mapped = []
    for crop, layers in manifest["crops"].items():
        arrays = []
        for name in selected:
            layer_grid = layers[name]["grid"]
            if any(layer_grid[key] != grid[key] for key in keys):
                raise ValueError(f"{crop} {name} has a non-aligned GAEZ grid")
            record = load(web / layer_grid["values"])
            values = record if isinstance(record, list) else record["values"]
            if len(values) != cols * rows:
                raise ValueError(f"{crop} {name} has an invalid grid array")
            arrays.append(values)
        mapped.append((crop, arrays))

    directory = web / "data/crop-zones/site-index"
    directory.mkdir(parents=True, exist_ok=True)
    available = set()
    for row in range(rows):
        cells = {}
        for col in range(cols):
            i = row * cols + col
            entries = []
            for crop, (classes, water, output) in mapped:
                classification = classes[i]
                demand, potential = water[i], output[i]
                if classification is None or not 1 <= classification <= 5 or demand is None or potential is None:
                    continue
                entries.append((crop, classification, demand, potential))
            if entries:
                cells[col] = sorted(entries, key=lambda item: (item[2], item[1], item[0]))
        if cells:
            available.add(row)
            store(directory / f"{row}.json", cells)
    store(directory / "manifest.json", {
        **grid, "rows": sorted(available), "cropIds": list(manifest["crops"]),
        "period": manifest["period"], "units": {
            crop: layers["yieldIrrigated"]["units"] for crop, layers in manifest["crops"].items()
        },
        "method": "Within each cell, irrigated GAEZ high-input classes 1 to 5 are listed by net irrigation requirement. Output units differ by crop.",
    })
    print(f"Indexed {len(available)} rows for {len(mapped)} crops")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web", type=Path, default=Path("web"))
    build(parser.parse_args().web)
