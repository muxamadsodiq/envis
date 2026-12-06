#!/usr/bin/env python3
"""Fetch and clip Bo‘stonliq OpenStreetMap road and protected-area context."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from shapely import make_valid, set_precision
from shapely.geometry import LineString, MultiLineString, MultiPolygon, mapping, shape
from shapely.ops import polygonize, unary_union

OSM = "https://api.openstreetmap.org/api/0.6"
ROAD_ENDPOINT = "https://maps.vk.com/osm/tools/overpass/api/interpreter"
ROAD_BOUNDS = (41.17, 69.51, 42.32, 71.29)
ROAD_QUERY = (
    '[out:json][timeout:25];way["highway"~"^(motorway|trunk|primary|secondary|tertiary)(_link)?$"]'
    f'({",".join(map(str, ROAD_BOUNDS))});out geom;'
)
PROTECTED_OBJECTS = [("relation", 2973056), ("relation", 2973255),
                     ("relation", 15635713), ("way", 1156504287)]
COPYRIGHT_URL = "https://www.openstreetmap.org/copyright"
LICENSE_URL = "https://opendatacommons.org/licenses/odbl/1-0/"
SIMPLIFY_DEGREES = 0.00006
COORDINATE_GRID = 0.000001


def request_json(url):
    request = Request(url, headers={"User-Agent": "Bo-stonliq-Forest-Context/1.0"})
    with urlopen(request, timeout=35) as response:
        result = json.load(response)
    if result.get("remark"):
        raise ValueError(result["remark"])
    return result


def load_protected(kind, osm_id):
    url = f"{OSM}/{kind}/{osm_id}/full.json"
    elements = request_json(url)["elements"]
    points = {element["id"]: (element["lon"], element["lat"]) for element in elements
              if element["type"] == "node"}
    ways = {element["id"]: LineString([points[node] for node in element["nodes"]])
            for element in elements if element["type"] == "way"}
    osm_object = next(element for element in elements if element["type"] == kind and element["id"] == osm_id)
    if kind == "way":
        outer = list(polygonize([ways[osm_id]]))
        inner = []
    else:
        members = osm_object["members"]
        outer = list(polygonize([ways[member["ref"]] for member in members
                                 if member["type"] == "way" and member["role"] in ("", "outer")]))
        inner = list(polygonize([ways[member["ref"]] for member in members
                                 if member["type"] == "way" and member["role"] == "inner"]))
    if not outer:
        raise ValueError(f"No polygon could be assembled for {kind}/{osm_id}")
    polygon = unary_union(outer).difference(unary_union(inner))
    return osm_object, polygon, url


def parts_of_type(geometry, kind):
    if geometry.geom_type == kind and not geometry.is_empty:
        return [geometry]
    if hasattr(geometry, "geoms"):
        return [part for component in geometry.geoms for part in parts_of_type(component, kind)]
    return []


def clip(geometry, district, kind, multipart):
    cleaned = make_valid(geometry).simplify(SIMPLIFY_DEGREES, preserve_topology=True).intersection(district)
    clipped = set_precision(cleaned, COORDINATE_GRID)
    components = parts_of_type(clipped, kind)
    if not components:
        return None
    return components[0] if len(components) == 1 else multipart(components)


def feature(element, geometry, attributes):
    osm_id = f"{element['type']}/{element['id']}"
    labels = {"name": "name", "nameUz": "name:uz", "nameEn": "name:en", **attributes}
    properties = {"osmId": osm_id, "osmUrl": f"https://www.openstreetmap.org/{osm_id}"}
    tags = element.get("tags", {})
    properties.update({name: tags[key] for name, key in labels.items() if tags.get(key)})
    return {"type": "Feature", "id": osm_id, "properties": properties, "geometry": mapping(geometry)}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boundary", type=Path, default=Path("web/data/forest/bostanliq.geojson"))
    parser.add_argument("--output", type=Path, default=Path("web/data/forest/context"))
    parser.add_argument("--road-snapshot", type=Path, help="Saved JSON response to the road query")
    args = parser.parse_args()
    boundary = json.loads(args.boundary.read_text())
    district = make_valid(shape(boundary["geometry"]))
    road_url = f"{ROAD_ENDPOINT}?{urlencode({'data': ROAD_QUERY})}"
    with ThreadPoolExecutor(max_workers=5) as pool:
        road_request = None if args.road_snapshot else pool.submit(request_json, road_url)
        protected_requests = [pool.submit(load_protected, *item) for item in PROTECTED_OBJECTS]
        raw_roads = json.loads(args.road_snapshot.read_text()) if args.road_snapshot else road_request.result()
        protected_sources = [result.result() for result in protected_requests]

    roads = []
    for element in raw_roads["elements"]:
        line = LineString([(point["lon"], point["lat"]) for point in element["geometry"]])
        clipped = clip(line, district, "LineString", MultiLineString)
        if clipped is not None:
            roads.append(feature(element, clipped, {"highway": "highway", "ref": "ref"}))

    protected = []
    source_objects = []
    for element, geometry, url in protected_sources:
        clipped = clip(geometry, district, "Polygon", MultiPolygon)
        if clipped is not None:
            protected.append(feature(element, clipped, {"protectClass": "protect_class"}))
        source_objects.append({"url": url, "version": element["version"], "lastEdited": element["timestamp"],
                               "intersectsDistrict": clipped is not None})
    if not roads or not protected:
        raise ValueError("Expected both road lines and protected polygons in the district")

    attribution = {
        "name": "© OpenStreetMap contributors",
        "url": COPYRIGHT_URL,
        "license": "Open Database License 1.0 (ODbL)",
        "licenseUrl": LICENSE_URL,
    }
    metadata = {
        "retrievedUtc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "attribution": attribution,
        "clippingBoundary": boundary["properties"],
        "coordinateReferenceSystem": "WGS 84 (longitude, latitude)",
        "simplificationDegrees": SIMPLIFY_DEGREES,
        "coordinatePrecisionDegrees": COORDINATE_GRID,
        "roads": {
            "filename": "roads.geojson", "sourceUrl": road_url, "overpassQuery": ROAD_QUERY,
            "snapshotUtc": raw_roads["osm3s"]["timestamp_osm_base"], "features": len(roads),
            "scope": "OSM motorway, trunk, primary, secondary, tertiary and associated link ways within Bo‘stonliq.",
        },
        "protectedAreas": {
            "filename": "protected-areas.geojson", "sources": source_objects, "features": len(protected),
            "scope": "Selected OSM-mapped parks and protected places that overlap Bo‘stonliq. Use the responsible authority’s published boundary for regulatory decisions.",
        },
    }
    args.output.mkdir(parents=True, exist_ok=True)
    for filename, features in (("roads.geojson", roads), ("protected-areas.geojson", protected)):
        save(args.output / filename, {"type": "FeatureCollection", "attribution": attribution, "features": features})
    save(args.output / "osm-provenance.json", metadata)
    print(f"Wrote {len(roads)} clipped road segments and {len(protected)} protected polygons")


if __name__ == "__main__":
    main()
