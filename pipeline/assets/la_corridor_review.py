r"""Offline LA City intersection review queue for Sunset Blvd and Westwood Blvd.

Dependencies: shapely >=2, pyproj, pmtiles, mapbox-vector-tile. Run from the data repo:
python pipeline/assets/la_corridor_review.py --download --cache /tmp/cams \
    --land /path/to/dpw-cities-2229.geojson --physical /path/to/citywide_physical_assets.pmtiles \
    --controls /path/to/socal_intersection_control.geojsonl.gz --out /tmp/pilot

Retain the cache (its exact query responses are checksummed in the audit). Re-run without
--download to reproduce a snapshot. Use the DPW geom1.geojson and two SDS files
identified by la-source-lock.json. Use --expect-cams <cams_sha256> for a byte-exact
cached replay or --expect-content <cams_content_sha256> for a new CAMS download
that can differ in JSON formatting, feature order, ArcGIS category/tag order
or the five popularity metrics listed in ARCGIS_POPULARITY.
Both checks read hashes from a trusted prior audit. A new edition needs review.
The SDS 'gh-pages' inputs are dated data/basemap/2026-12-06 and
data/downloads/socal-assets-2026-12-08-deduplicated. The review layer is never paint
or asset geometry. CAMS provides street addressing, not a routable network. Separate
nodes can refer to one physical intersection, particularly on divided roadways.
"""

import argparse
import gzip
import hashlib
import json
import math
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

import shapely as sh
from pyproj import Transformer
from shapely.geometry import shape
from shapely.ops import substring

CAMS = "https://services.arcgis.com/RmCCgQtiZLDCtblq/arcgis/rest/services/eGIS_Addressing_ROAD_LINES/FeatureServer/0"
DPW = "https://dpw.gis.lacounty.gov/dpw/rest/services/CityBoundaries/MapServer/1"
CAMS_ITEM = "https://www.arcgis.com/sharing/rest/content/items/0a72e51eab7949678aff0670bf5d108b"
# The Silver Lake bridge is documented in the Library of Congress. The Glendale bridge is
# visible in the 2020 County orthophoto. Mixed-grade nodes require manual separation.
BRIDGE_CHECKS = {
    "Silver Lake Blvd": "https://www.loc.gov/item/ca2910/",
    "Glendale Blvd": "https://lacounty.hub.arcgis.com/maps/a1dc35b23d7849098f71e56841da8148/about",
}
FIELDS = "OBJECTID,FullName,Type,Elevation,Status,DrivingDir,StName,StPostType,SourceID"
SEEDS = {"where": "UPPER(StName) IN ('SUNSET','WESTWOOD')"}
OUT = Transformer.from_crs(2229, 4326, always_xy=True).transform
IN = Transformer.from_crs(4326, 2229, always_xy=True).transform
# US survey feet in California State Plane V. Screening distances only.
LEG_FT = 100
KEYS = {"sunset": "Sunset Blvd", "westwood": "Westwood Blvd"}


def get_json(path):
    return json.loads(path.read_bytes())


def read_features(path):
    data = get_json(path)
    if (
        data.get("exceededTransferLimit")
        or data.get("crs", {}).get("properties", {}).get("name") != "EPSG:2229"
    ):
        raise ValueError(f"Expected untruncated State Plane Zone V US feet at {path}")
    return data["features"]


def land_geometry(land):
    polygons = [
        shape(f["geometry"])
        for f in read_features(land)
        if f["properties"].get("CITY_NAME") == "Los Angeles" and f["properties"]["FEAT_TYPE"] == "Land"
    ]
    area = sh.union_all(polygons)
    if not area.is_valid or area.is_empty:
        raise ValueError("LA City land unavailable")
    sh.prepare(area)
    return area


def corridor(p):
    if (p.get("StPostType") or "").casefold() == "blvd":
        return KEYS.get((p.get("StName") or "").casefold())


def envelopes(seeds):
    groups = defaultdict(list)
    for f in seeds:
        line = shape(f["geometry"])
        x, y = line.centroid.coords[0]
        groups[int(x // 8500), int(y // 8500)].append(line)
    return {
        f"{x}-{y}": ",".join(
            str(math.floor(v - 120) if i < 2 else math.ceil(v + 120))
            for i, v in enumerate(sh.total_bounds(groups[x, y]))
        )
        for x, y in sorted(groups)
    }


def get_roads(area, cache, download):
    def fetch(file, params):
        url = CAMS + "/query?" + urlencode(params)
        with urlopen(url, timeout=90) as resp:
            data = resp.read()
        if "error" in json.loads(data):
            raise ValueError(f"ArcGIS refused {url}")
        file.write_bytes(data)

    def load(item):
        k, bbox = item
        seed = k == "mains"
        params = (
            SEEDS
            if seed
            else {
                "geometry": bbox,
                "geometryType": "esriGeometryEnvelope",
                "inSR": 2229,
                "spatialRel": "esriSpatialRelIntersects",
                "outSR": 2229,
            }
        )
        path = cache / ("mains.json" if seed else f"roads/{k}.json")
        count = cache / f"roads/{k}.count"
        if download:
            query = (
                {"outFields": "*", "outSR": 2229}
                if seed
                else {"outFields": FIELDS, "orderByFields": "OBJECTID ASC"}
            )
            fetch(path, {**params, **query, "f": "geojson"})
            fetch(count, dict(params, returnCountOnly="true", f="json"))
        rows = read_features(path)
        expected = get_json(count)["count"]
        if len(rows) != expected or len({row["properties"]["OBJECTID"] for row in rows}) != expected:
            raise ValueError(f"{k}: source count/ID mismatch or truncation")
        return rows, [path, count]

    (cache / "roads").mkdir(exist_ok=True, parents=True)
    meta = cache / "meta.json"
    notice = cache / "notice.json"
    if download:
        for url, path in [(CAMS, meta), (CAMS_ITEM, notice)]:
            with urlopen(url + "?f=json", timeout=90) as response:
                path.write_bytes(response.read())
    last_edit = get_json(meta)["editingInfo"]["dataLastEditDate"]
    item = get_json(notice)
    if item["id"] != CAMS_ITEM.rsplit("/", 1)[-1]:
        raise ValueError("Unexpected source item")
    named, files = load(("mains", ""))
    files.extend([meta, notice])
    seeds = [f for f in named if corridor(f["properties"]) and area.intersects(shape(f["geometry"]))]
    if {corridor(f["properties"]) for f in seeds} != set(KEYS.values()):
        raise ValueError("One or both corridors are absent")
    boxes = envelopes(seeds)
    roads = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for records, paths in pool.map(load, boxes.items()):
            files.extend(paths)
            for f in records:
                key = f["properties"]["OBJECTID"]
                if roads.setdefault(key, f) != f:
                    raise ValueError("Cross-envelope update detected")
    for f in seeds:
        fetched = roads[f["properties"]["OBJECTID"]]
        if fetched["geometry"] != f["geometry"] or any(
            f["properties"].get(k) != v for k, v in fetched["properties"].items()
        ):
            raise ValueError("Corridor source changed during download")
    return (
        roads,
        files,
        {
            "name_matches": len(named),
            "corridor_segments": dict(Counter(corridor(f["properties"]) for f in seeds)),
            "boxes_2229": boxes,
            "unique_segments": len(roads),
            "last_edit_utc": datetime.fromtimestamp(last_edit / 1000, UTC).isoformat(),
            "copyright": get_json(meta).get("copyrightText"),
            "license_notice": item.get("licenseInfo"),
        },
    )


def street(p):
    return (p.get("FullName") or "").strip() or ("Unnamed " + (p.get("Type") or "line").lower())


def cut_legs(line, point, area):
    """Return actual source arms from node to 100 feet, record end, or first jurisdiction exit."""
    s = line.project(point)
    for stop in [max(0, s - LEG_FT), min(line.length, s + LEG_FT)]:
        if abs(s - stop) < 0.005:
            continue
        piece = substring(line, s, stop)
        if area.covers(piece):
            yield piece
            continue
        for seg in sh.get_parts(piece.intersection(area)):
            if seg.geom_type == "LineString" and seg.length >= 0.005 and point.distance(seg) < 1e-6:
                yield seg if seg.project(point) < 1e-6 else seg.reverse()


def as_xy(point):
    return [round(c, 8) for c in OUT(*point)]


def feature(geom, props):
    return {"type": "Feature", "geometry": geom, "properties": props}


def make_nodes(roads, area):
    """Each distinct crossing on original geometries. Do not create nodes at clip edges."""
    props, lines, lookup = {}, {}, defaultdict(set)
    for k in sorted(roads):
        f = roads[k]
        for n, g in enumerate(sh.get_parts(shape(f["geometry"]))):
            if g.geom_type != "LineString" or not g.is_valid or not g.length:
                raise ValueError(f"Invalid centerline {k}")
            lines[k, n] = g
            props[k, n] = f["properties"]
    keys = list(lines)
    index = sh.STRtree(list(lines.values()))
    for i, line in lines.items():
        road = corridor(props[i])
        if not road or not area.intersects(line):
            continue
        for j in index.query(line, predicate="intersects"):
            other = keys[j]
            if corridor(props[other]) == road:
                continue
            for pt in sh.get_parts(line.intersection(lines[other])):
                if pt.geom_type != "Point":
                    raise ValueError(f"Review overlapping linework {i} and {other} before rebuilding")
                if area.covers(pt):
                    lookup[road, pt.coords[0]].update([i, other])
    events = []
    for (road, xy), incident in sorted(lookup.items()):
        pt = sh.Point(xy)
        ids = sorted(incident)
        cross = [props[j] for j in ids if corridor(props[j]) != road]
        # Retain exact route aliases as references, count only distinct geometries.
        names = sorted({street(p) for p in cross})
        reason = []
        if road == "Sunset Blvd" and set(names).intersection(BRIDGE_CHECKS):
            reason.append("Bridge at this crossing. Review separate street levels and access.")
        if any(p.get("Type") == "Freeway" for p in cross):
            reason.append("Freeway crossing. Check grade separation.")
        if any(props[j].get("Elevation") != "Surface" for j in ids):
            reason.append("Elevation uncertain or off grade.")
        if any(xy not in (lines[j].coords[0], lines[j].coords[-1]) for j in ids):
            reason.append("Centerlines cross away from a shared endpoint.")
        if any(p.get("Type") in ("Driveway", "Alley", "Private Road", "Pedestrian Walkway") for p in cross):
            reason.append("Check public access and junction type.")
        arms = {}
        for j in ids:
            for seg in cut_legs(lines[j], pt, area):
                # Coordinates follow the source away from the node. Keep different carriageways separate.
                group = arms.setdefault(seg.wkb, [seg, []])
                group[1].append(props[j])
        if len(arms) < 3:
            reason.append("Two or fewer legs. Check a possible name change or endpoint.")
        uid = ("SUN" if road == "Sunset Blvd" else "WES") + "-" + "-".join(str(round(c * 100)) for c in xy)
        common = {
            "corridor": road,
            "cross": " / ".join(names),
            "kind": "candidate" if reason else "junction",
        }
        legs = []
        for seg, refs in arms.values():
            x, y = seg.interpolate(min(30, seg.length)).coords[0]
            bearing = round(math.degrees(math.atan2(x - pt.x, y - pt.y)) % 360, 2) % 360
            name = min((street(p) for p in refs), key=lambda s: (-len(s), s))
            leg = dict(
                common,
                junction_id=uid,
                street=name,
                bearing=bearing,
                length_ft=round(seg.length, 2),
                source_id=",".join(str(p["OBJECTID"]) for p in refs),
            )
            legs.append((seg, leg))
        legs.sort(key=lambda v: (v[1]["bearing"], v[1]["source_id"]))
        for n, (_, p) in enumerate(legs, 1):
            p.update(id=f"{uid}-{n:02}", leg=n)
        note = " ".join(reason) or "Shared centerline node. Review all approaches."
        record = dict(
            common,
            id=uid,
            legs=len(legs),
            approaches=len(legs),
            status="review",
            note=note,
            source="LA County CAMS",
            source_id=",".join(str(o) for o in sorted({k[0] for k in ids})),
        )
        events.append((pt, record, legs))
    if len({n["id"] for pt, n, legs in events}) != len(events):
        raise ValueError("Node identifier collision")
    return events


def topology_checks(roads, area, events):
    """Keep same-name forks and near misses separate from distinct-street point crossings."""
    sites = {(p["corridor"], pt.coords[0]) for pt, p, legs in events}
    parts = []
    forks = defaultdict(set)
    for k, f in sorted(roads.items()):
        name = corridor(f["properties"])
        for line in sh.get_parts(shape(f["geometry"])):
            parts.append((line, k, name))
            if name:
                for xy in (line.coords[0], line.coords[-1]):
                    forks[name, xy].add(k)
    main = [(line, k, name) for line, k, name in parts if name]
    index = sh.STRtree([line for line, _, _ in main])
    gaps = defaultdict(list)
    for line, k, name in parts:
        if name:
            continue
        for xy in (line.coords[0], line.coords[-1]):
            pt = sh.Point(xy)
            if not area.covers(pt):
                continue
            for i in index.query(pt, predicate="dwithin", distance=3):
                seg, source, road = main[i]
                if (road, xy) not in sites:
                    gaps[road, xy].append((seg.distance(pt), source, k))
    extra = []
    for key, ids in sorted(forks.items()):
        if len(ids) > 2 and key not in sites and area.covers(sh.Point(key[1])):
            extra.append((key, "same_name_fork", ids, 0))
    for key, rows in sorted(gaps.items()):
        if min(rows)[0] >= 0.005:
            extra.append((key, "nearby_endpoint", {i for _, a, b in rows for i in (a, b)}, min(rows)[0]))
    return collection(
        [
            feature(
                {"type": "Point", "coordinates": as_xy(xy)},
                {
                    "corridor": road,
                    "reason": reason,
                    "source_id": ",".join(str(i) for i in sorted(ids)),
                    "gap_ft": round(gap, 3),
                    "status": "review",
                },
            )
            for (road, xy), reason, ids, gap in extra
        ]
    )


def signal_checks(events, rows):
    """A proximity disagreement is a question for review, never evidence of a missing installation."""
    signals = {row[0] for row in rows if row[2] == "controls" and row[4] == "Signal"}
    agency = {row[0] for row in rows if row[2] == "controls" and row[4] == "Signal" and row[5] == "agency"}
    heads = {row[0] for row in rows if row[4] == "traffic_signal_head"}
    groups = {
        "agency_signal_without_head_record": agency - heads,
        "fill_only_signal_without_head_record": signals - agency - heads,
        "head_record_without_signal_control": heads - signals,
    }
    return {
        kind: {
            reason: sorted(n["id"] for _, n, _ in events if n["kind"] == kind and n["id"] in ids)
            for reason, ids in groups.items()
        }
        for kind in ["junction", "candidate"]
    }


def collection(features):
    return {"type": "FeatureCollection", "features": features}


def write(file, data):
    file.write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf8"
    )


def leg_coordinates(line, area):
    """Keep the exported line inside DPW land after WGS84 rounding at the clip edge."""
    coords = [as_xy(p) for p in line.coords]
    for trim in [0, 0.001, 0.002, 0.004]:
        if trim:
            if trim >= line.length:
                break
            coords = [as_xy(p) for p in substring(line, 0, line.length - trim).coords]
        encoded = sh.LineString([IN(*xy) for xy in coords])
        if encoded.is_valid and encoded.length > 0 and area.covers(encoded):
            return coords
    raise ValueError("Rounded leg leaves LA City land or has no length")


def export(events, out, area):
    if any(not area.covers(sh.Point(*IN(*as_xy(pt.coords[0])))) for pt, n, legs in events):
        raise ValueError("Rounded intersection outside LA City land")
    write(
        out / "legs.geojson",
        collection(
            [
                feature({"type": "LineString", "coordinates": leg_coordinates(g, area)}, r)
                for pt, n, legs in events
                for g, r in legs
            ]
        ),
    )
    write(
        out / "la-corridor-review.geojson",
        collection(
            [feature({"type": "Point", "coordinates": as_xy(pt.coords[0])}, n) for pt, n, legs in events]
        ),
    )


RADIUS_FT = 100
SIDE_FT = 45
CLASS = {
    "traffic_signal_head": "signals",
    "traffic_signal_cabinet": "signals",
    "pedestrian_signal_equipment": "signals",
    "mutcd_sign": "signs",
    "signpost": "signs",
    "fire_hydrant": "hydrants",
}
CATEGORIES = ("signals", "signs", "hydrants")


def tile_number(lon, lat, zoom):
    n = 2**zoom
    return (
        math.floor((lon + 180) * n / 360),
        math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) * n / 2),
    )


def unproject(x, y, u, v, extent, zoom):
    """Top-down XYZ pixel axis. Discard buffered copies but retain co-located source records."""
    if 0 <= u < extent and 0 <= v < extent:
        n = 2**zoom
        return (
            (x + u / extent) * 360 / n - 180,
            math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + v / extent) / n)))),
        )


def physical(path, area, points):
    import mapbox_vector_tile
    from pmtiles.reader import MmapSource, Reader, all_tiles

    with path.open("rb") as f:
        source = MmapSource(f)
        reader = Reader(source)
        zoom = reader.header()["max_zoom"]
        if zoom != 16 or "physical_assets" not in [v["id"] for v in reader.metadata()["vector_layers"]]:
            raise ValueError("Expected SDS physical_assets with max zoom 16")
        tiles = {tile_number(*OUT(pt.x, pt.y), zoom) for pt in points}
        wanted = {(x + i, y + j) for x, y in tiles for i in [-1, 0, 1] for j in [-1, 0, 1]}
        for (z, x, y), raw in all_tiles(source):
            if z != zoom or (x, y) not in wanted:
                continue
            tile = gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw
            layer = mapbox_vector_tile.decode(tile, default_options={"y_coord_down": True})[
                "physical_assets"
            ]
            for i, row in enumerate(layer["features"]):
                p, g = row["properties"], row["geometry"]
                kind = p["asset_type"]
                if kind not in CLASS:
                    continue
                if g["type"] != "Point":
                    raise ValueError(f"Unexpected geometry in physical_assets: {kind}")
                coords = unproject(x, y, *g["coordinates"], layer["extent"], zoom)
                if coords:
                    pt = sh.Point(*IN(*coords))
                    if area.covers(pt):
                        yield pt, CLASS[kind], f"{z}/{x}/{y}/{i}", kind, p.get("v", "")


def controls(path, area, points):
    lon, lat = zip(*(OUT(pt.x, pt.y) for pt in points))
    left, bottom, right, top = min(lon) - 0.002, min(lat) - 0.002, max(lon) + 0.002, max(lat) + 0.002
    with gzip.open(path, "rb") as f:
        for number, row in enumerate(f, 1):
            feature = json.loads(row)
            p, g = feature["properties"], feature["geometry"]
            if g["type"] != "Point":
                raise ValueError("Control records must be points")
            x, y = g["coordinates"][:2]
            if left <= x <= right and bottom <= y <= top:
                pt = sh.Point(*IN(x, y))
                if area.covers(pt):
                    yield pt, "controls", str(number), p["control"], p["source_type"]


def assign(point, legs):
    """Return one provisional spatial bin, never a verified asset-to-approach relationship."""
    matches = []
    for i, (seg, p) in enumerate(legs):
        offset, station = seg.distance(point), seg.project(point)
        if offset <= SIDE_FT and 5 <= station < seg.length:
            matches.append((offset, i))
    matches.sort()
    # Do not infer the approach at a corner, near the node or beyond the segment endpoint.
    if matches and (len(matches) == 1 or matches[1][0] - matches[0][0] > 5):
        return matches[0][1]


def screen(events, records):
    """Local, non-additive counts. Adjacent nodes can see the same source record."""
    index = sh.STRtree([row[0] for row in records])
    nearby = set()
    detail = []
    for pt, n, legs in events:
        bins = [Counter() for _ in legs]
        counts = Counter()
        for i in sorted(index.query(pt, predicate="dwithin", distance=RADIUS_FT)):
            loc, category, rid, kind, tag = records[i]
            nearby.add(i)
            counts[category] += 1
            if category == "controls" and tag == "fill":
                counts["fill_controls"] += 1
            selected = assign(loc, legs) if category != "controls" else None
            if selected is not None:
                bins[selected][category] += 1
            detail.append(
                [
                    n["id"],
                    legs[selected][1]["id"] if selected is not None else None,
                    category,
                    rid,
                    kind,
                    tag,
                    round(pt.distance(loc), 2),
                ]
            )
        n.update({k: counts[k] for k in (*CATEGORIES, "controls", "fill_controls")})
        n["blank"] = sum(not b for b in bins)
        for (_, p), b in zip(legs, bins):
            p.update({k: b[k] for k in CATEGORIES})
            p.update(status="review", blank=int(not b))
    return {
        "unique_records_by_type": dict(sorted(Counter(records[i][3] for i in nearby).items())),
        "columns": ["node", "leg_or_null", "category", "source_row", "type", "tag", "distance_ft"],
        "rows": detail,
    }


def describe(events):
    stats = {}
    for road in KEYS.values():
        stats[road] = {}
        for kind in ["junction", "candidate"]:
            group = [n for pt, n, legs in events if n["corridor"] == road and n["kind"] == kind]
            stats[road][kind] = {
                "nodes": len(group),
                "legs": sum(n["legs"] for n in group),
                "blank_legs": sum(n["blank"] for n in group),
                "all_blank_nodes": sum(n["legs"] == n["blank"] for n in group),
                "nodes_with_records": {k: sum(n[k] > 0 for n in group) for k in (*CATEGORIES, "controls")},
            }
    return stats


def locked_inputs(land, controls, physical, lock):
    expected = get_json(lock)
    manifest = {}
    for name, path in [
        ("geom1.geojson", land),
        ("socal_intersection_control.geojsonl.gz", controls),
        ("citywide_physical_assets.pmtiles", physical),
    ]:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected[name]["sha256"]:
            raise ValueError(f"{name} differs from la-source-lock.json")
        manifest[name] = digest
    return manifest


# Usage and voting change independently of edits. Raw hashes still cover every byte.
ARCGIS_POPULARITY = ("numViews", "lastViewed", "numComments", "numRatings", "avgRating")


def canonical_response(path):
    """Retain all data, edit dates, terms and geometry order. Ignore only item popularity."""
    data = get_json(path)
    if data.get("type") == "FeatureCollection":
        # get_roads checks OBJECTID uniqueness before a cache is accepted.
        data["features"].sort(key=lambda f: f["properties"]["OBJECTID"])
    if path.name == "notice.json":
        for key in ARCGIS_POPULARITY:
            data.pop(key, None)
        for key in ("categories", "tags"):
            if isinstance(data.get(key), list):
                data[key].sort()
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def verify_content(files, cache, expected):
    """Frame files by relative name and fixed-size digest before hashing the snapshot."""
    hashes = {
        path.relative_to(cache).as_posix(): hashlib.sha256(canonical_response(path)).hexdigest()
        for path in files
    }
    content = json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("ascii")
    digest = hashlib.sha256(content).hexdigest()
    if expected and digest != expected:
        raise ValueError("CAMS content differs from prior audit")
    return digest


def verify_snapshot(files, cache, expected):
    hashes = {str(f.relative_to(cache)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    digest = hashlib.sha256(
        json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode("ascii")
    ).hexdigest()
    if expected and digest != expected:
        raise ValueError("CAMS cache differs from prior audit")
    return hashes, digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--download", action="store_true", help="Refresh CAMS cache. Preserve any previous snapshot first."
    )
    for key in ["cache", "land", "controls", "physical", "out"]:
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--expect-cams", help="Required exact replay hash if supplied")
    parser.add_argument(
        "--expect-content", help="Require the same normalized CAMS content as this audit hash"
    )
    args = parser.parse_args()
    hashes = locked_inputs(
        args.land, args.controls, args.physical, Path(__file__).with_name("la-source-lock.json")
    )
    area = land_geometry(args.land)
    roads, files, stats = get_roads(area, args.cache, args.download)
    camshashes, digest = verify_snapshot(files, args.cache, args.expect_cams)
    content_digest = verify_content(files, args.cache, args.expect_content)
    events = make_nodes(roads, area)
    if {n["corridor"] for pt, n, legs in events if n["kind"] == "junction"} != set(KEYS.values()):
        raise ValueError("Missing corridor junctions")
    points = [pt for pt, n, legs in events]
    inventory = list(physical(args.physical, area, points)) + list(controls(args.controls, area, points))
    if {r[1] for r in inventory} != {*CATEGORIES, "controls"}:
        raise ValueError("Missing required classes in source area")
    detail = screen(events, inventory)
    totals = describe(events)
    topology = topology_checks(roads, area, events)
    audit = {
        "crs_input": "EPSG:2229",
        "crs_export": "EPSG:4326",
        "unit": "US survey feet",
        "cams": CAMS,
        "dpw": DPW,
        "physical": "SDS basemap 2026-12-06, physical_assets, z16, interior tile points",
        "controls": "SDS Intersection Control 2026-12-08, all source types",
        "input_hashes": {**camshashes, **hashes},
        "cams_sha256": digest,
        "cams_content_sha256": content_digest,
        "notice_metrics_excluded_from_content": list(ARCGIS_POPULARITY),
        "control_source": "https://maps.lacity.org/lahub/rest/services/LADOT/MapServer/30",
        "attribution": "County of Los Angeles CAMS and DPW, SDS physical assets, agency controls and © OpenStreetMap contributors (ODbL)",
        "source": stats,
        "bridge_review_sources": BRIDGE_CHECKS,
        "summary": totals,
        "signal_checks": signal_checks(events, detail["rows"]),
        "excluded_endpoints": dict(Counter(f["properties"]["reason"] for f in topology["features"])),
        "unique_records_by_type": detail["unique_records_by_type"],
        "rules": [
            "The queue uses distinct-street intersections. Same-name forks and gaps from 0.005 to 3 ft are separate topology checks.",
            "DPW Los Angeles Land covers each node and nearby record. Nodes can share a physical junction.",
            "All source legs require review, including outbound and undirected legs. No at-grade status inferred.",
            "Clip at first city exit, record end or 100 ft. Exclude precision remnants below 0.005 ft. Trim exports by up to 0.004 ft if rounding would leave LA City.",
            "Node counts are within 100 ft. Records can contribute to multiple nearby nodes.",
            "Control points include agency and OSM fill records. Count equipment separately. Signals include heads, pedestrian equipment and cabinets.",
            "LADOT Signal Locations includes speed feedback signs. A nearby Signal label may belong to another street, a crossing or a different device.",
            "Sign and signpost records include generic or unconfirmed detections. No record confirms a field condition.",
            "Blank means no sign, signal equipment or hydrant assigned by proximity to this leg.",
            "Select nearest leg within 45 ft, projected at least 5 ft along and before its end. Keep ties within 5 ft unassigned.",
            "Row keys are one-based control file line numbers or z/x/y/zero-based MVT feature index in the exact input archive.",
        ],
    }
    args.out.mkdir(exist_ok=True, parents=True)
    export(events, args.out, area)
    write(args.out / "audit.json", audit)
    write(args.out / "matches.json", detail)
    write(args.out / "topology-checks.geojson", topology)
    print(json.dumps(totals, indent=2))
    print(detail["unique_records_by_type"])


if __name__ == "__main__":
    main()
