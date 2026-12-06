"""Attach measured terrain and mapped context to an existing district snapshot."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from uuid import uuid4

import numpy as np
import rasterio
from rasterio.warp import transform, transform_geom
from shapely import STRtree
from shapely.geometry import shape
from shapely.validation import make_valid

CRS = "EPSG:32642"


def geometries(path):
    collection = json.loads(path.read_text())
    return [make_valid(shape(transform_geom("EPSG:4326", CRS, record["geometry"])))
            for record in collection["features"]], collection["features"]


def terrain_samples(path, patches):
    locations = [patch.representative_point().coords[0] for patch in patches]
    with rasterio.open(path) as source:
        if source.count != 3:
            raise ValueError("Terrain raster must contain elevation, slope and aspect")
        if source.crs.to_string() != CRS:
            x, y = zip(*locations)
            locations = list(zip(*transform(CRS, source.crs, x, y)))
        results = list(source.sample(locations, masked=True))
        spatial_resolution = list(source.res)
    return results, spatial_resolution


def sample_context(context, loss):
    terrain = context / "terrain-30m.tif"
    road_file = context / "roads.geojson"
    zones_file = context / "protected-areas.geojson"
    if not all(path.is_file() for path in (terrain, road_file, zones_file)):
        raise ValueError("Incomplete district GIS reference files")
    patches, features = geometries(loss)
    if not patches:
        return features, {}, {}
    samples, resolution = terrain_samples(terrain, patches)
    roads, _ = geometries(road_file)
    zones, zone_features = geometries(zones_file)
    distances = {}
    if roads:
        indices, measured = STRtree(roads).query_nearest(patches, return_distance=True, all_matches=False)
        distances = dict(zip(indices[0], measured))
    labels = defaultdict(set)
    if zones:
        candidate_ids, area_ids = STRtree(zones).query(patches, predicate="intersects")
        for candidate, area in zip(candidate_ids, area_ids):
            properties = zone_features[area]["properties"]
            name = properties.get("nameUz") or properties.get("name") or properties.get("nameEn") or properties.get("osmId")
            if name:
                labels[candidate].add(name)
    coverage = dict(terrain=0, roads=0, protected_area=0)
    for index, (feature, values) in enumerate(zip(features, samples)):
        properties = feature["properties"]
        if not np.ma.getmaskarray(values).any() and np.isfinite(values).all():
            elevation, slope, aspect = map(float, values)
            properties.update(elevation_m=round(elevation, 1), slope_deg=round(slope, 1),
                              aspect_deg=round(aspect, 1) % 360)
            coverage["terrain"] += 1
        if index in distances:
            properties["distance_to_mapped_road_m"] = round(float(distances[index]), 1)
            coverage["roads"] += 1
        if index in labels:
            properties["protected_area"] = ", ".join(sorted(labels[index]))
            coverage["protected_area"] += 1
    methods = dict(terrain="Elevation, slope and aspect at a representative interior point of each patch",
                   terrain_resolution_m=resolution[0], terrain_reference="../context/terrain.json",
                   roads="Shortest planar distance from the candidate footprint to a mapped OpenStreetMap road, measured in UTM 42N",
                   protected_area="Names of mapped protected-area polygons intersecting the candidate footprint",
                   osm_reference="../context/osm-provenance.json", annotation="Measured map context")
    return features, coverage, methods


def write_atomic(path, value, indent=None):
    tmp = path.with_suffix(f".{uuid4().hex}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=indent, separators=(",", ":") if indent is None else None))
    tmp.replace(path)


def enrich(snapshot, context):
    manifest_path = snapshot / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    path = snapshot / manifest["loss_geojson"]
    features, count, methods = sample_context(context, path)
    if features:
        methods["candidate_counts"] = count
        write_atomic(path, {"type": "FeatureCollection", "features": features})
        manifest["gis_evidence"] = methods
        write_atomic(manifest_path, manifest, indent=2)
    print(f"GIS context attached to {len(features):,} candidates; {count}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    enrich(args.snapshot, args.context)


if __name__ == "__main__":
    main()
