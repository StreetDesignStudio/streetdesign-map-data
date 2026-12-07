#!/usr/bin/env python3
"""Independent validator for published SDS basemap PMTiles.

Written by the orchestrator, not by the agents that build the layers. It reads only what is
published (PMTiles on streetdesign-map-data gh-pages) and never imports pipeline code, so a
pipeline cannot pass by changing its own audit.

Usage: sds_validate.py --root <gh-pages checkout> --config <layers.json> [--tiles N] [--seed S]
                       [--bbox name:w,s,e,n ...] [--out report.json]
Every check reports counts and a rate. Nothing is excluded from the totals.
"""
import argparse, collections, gzip, json, math, random, re, sys
from pathlib import Path

import numpy as np
import mapbox_vector_tile as mvt
from pmtiles.reader import Reader, MmapSource, all_tiles
from pmtiles.tile import zxy_to_tileid
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, MultiLineString, shape
from shapely.strtree import STRtree
from shapely.ops import linemerge, unary_union

TO_FT = Transformer.from_crs(4326, 2229, always_xy=True)  # CA State Plane zone 5, US survey ft

GOOGLE_RE = re.compile(r"google|\bgsv\b|street ?view", re.I)
INFERRED_RE = re.compile(r"reconstruct|inferr|synth|templat|assum|default|standardi[sz]ed|\bCVC\b|rule|spine|generated|typical", re.I)
OBSERVED_RE = re.compile(r"aerial|lariac|ortho|mapillary|kartaview|lidar|survey|field|as.?built|observed", re.I)
SRC_KEYS = ("src", "source", "provenance", "dataset", "src_layer", "method", "ref_source")
DATE_KEYS = re.compile(r"date|imagery|image|img|year|epoch", re.I)
VERIF_KEYS = ("verification", "verified", "review", "confid", "confidence", "state", "status")
JURIS_KEYS = ("jurisdiction", "city", "agency", "juris")


def tile_bounds(z, x, y):
    n = 2 ** z
    def lon(xx): return xx / n * 360 - 180
    def lat(yy): return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))
    return lon(x), lat(y + 1), lon(x + 1), lat(y)


def lonlat_tile(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


class Archive:
    def __init__(self, path):
        self.f = open(path, "rb")
        self.r = Reader(MmapSource(self.f))
        h = self.r.header()
        self.minz, self.maxz = h["min_zoom"], h["max_zoom"]

    def tile_ids(self, z=None):
        z = self.maxz if z is None else z
        return [(tz, x, y) for (tz, x, y), _ in all_tiles(self.r.get_bytes) if tz == z]

    def features(self, z, x, y):
        """Features of one tile as (shapely geom in EPSG:2229 ft, props, layer)."""
        data = self.r.get(z, x, y)
        if not data:
            return []
        try:
            data = gzip.decompress(data)
        except Exception:
            pass
        out = []
        n = 2 ** z
        for lname, layer in mvt.decode(data).items():
            ext = layer.get("extent", 4096)

            def conv(pt, ext=ext):
                px, py = pt
                gx = (x + px / ext) / n
                gy = (y + 1 - py / ext) / n
                lon = gx * 360 - 180
                lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * gy))))
                return TO_FT.transform(lon, lat)

            def walk(c):
                if isinstance(c[0], (int, float)):
                    return conv(c)
                return [walk(i) for i in c]

            for f in layer["features"]:
                g = f["geometry"]
                try:
                    geom = shape({"type": g["type"], "coordinates": walk(g["coordinates"])})
                except Exception:
                    continue
                if geom.is_empty:
                    continue
                out.append((geom, f["properties"], lname))
        return out

    def features_at(self, z16x, z16y):
        """All features covering a z16 tile, read at this archive's max zoom."""
        dz = self.maxz - 16
        feats = []
        if dz >= 0:
            for dx in range(2 ** dz):
                for dy in range(2 ** dz):
                    feats += self.features(self.maxz, z16x * 2 ** dz + dx, z16y * 2 ** dz + dy)
        else:
            feats = self.features(self.maxz, z16x >> -dz, z16y >> -dz)
        return feats


def lines_of(geom):
    if geom.geom_type == "LineString":
        return [geom]
    if geom.geom_type == "MultiLineString":
        return list(geom.geoms)
    if geom.geom_type == "Polygon":
        return [LineString(geom.exterior.coords)]
    if geom.geom_type == "MultiPolygon":
        return [LineString(p.exterior.coords) for p in geom.geoms]
    return []


def fit_circle(pts):
    """Algebraic least-squares circle. Returns (radius, rms)."""
    a = np.asarray(pts, float)
    c = a.mean(axis=0)
    u = a - c
    A = np.c_[2 * u, np.ones(len(u))]
    b = (u ** 2).sum(axis=1)
    try:
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    except Exception:
        return None, None
    r2 = sol[2] + sol[0] ** 2 + sol[1] ** 2
    if r2 <= 0:
        return None, None
    r = math.sqrt(r2)
    d = np.hypot(u[:, 0] - sol[0], u[:, 1] - sol[1]) - r
    return r, float(np.sqrt((d ** 2).mean()))


def deflections(coords):
    out = []
    for i in range(1, len(coords) - 1):
        ax, ay = coords[i][0] - coords[i - 1][0], coords[i][1] - coords[i - 1][1]
        bx, by = coords[i + 1][0] - coords[i][0], coords[i + 1][1] - coords[i][1]
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        if la < 1e-6 or lb < 1e-6:
            out.append(0.0)
            continue
        cr = ax * by - ay * bx
        dt = ax * bx + ay * by
        out.append(math.degrees(math.atan2(cr, dt)))
    return out


def find_returns(coords, min_turn=55.0, step=1.5, max_len=90.0):
    """Curb returns: runs of consecutive vertices that all turn the same way by at least `step`
    degrees and together turn at least `min_turn` degrees within `max_len` feet.
    Returns (i, j, turn): coords[i-1 .. j+1] spans the return, coords[i .. j] are its turning vertices."""
    defl = deflections(coords)  # defl[k] is the turn at coords[k+1]
    res, k, n = [], 0, len(defl)
    while k < n:
        if abs(defl[k]) < step:
            k += 1
            continue
        sign = 1 if defl[k] > 0 else -1
        m, turn = k, 0.0
        while m < n and defl[m] * sign >= step:
            turn += defl[m]
            m += 1
        first, last = k + 1, m  # vertex indices of the turning run
        length = sum(math.dist(coords[q], coords[q + 1]) for q in range(first - 1, last + 1))
        if abs(turn) >= min_turn and length <= max_len:
            res.append((first, last, turn))
        k = m
    return res


def pct(a, b):
    return round(100.0 * a / b, 2) if b else None


def quant(v, qs=(0.5, 0.9, 0.99)):
    if not len(v):
        return None
    a = np.asarray(v, float)
    return {f"p{int(q*100)}": round(float(np.quantile(a, q)), 3) for q in qs} | {"n": len(a), "max": round(float(a.max()), 3)}


def interior(pt, tb, margin=40.0):
    return tb[0] + margin < pt[0] < tb[2] - margin and tb[1] + margin < pt[1] < tb[3] - margin


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--tiles", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20261207)
    ap.add_argument("--bbox", action="append", default=[], help="name:w,s,e,n count tiles per layer inside this box")
    ap.add_argument("--place", action="append", default=[], help="name:GEOID census place; fetched from TIGERweb and used like a --bbox but with the real boundary")
    ap.add_argument("--only", default=None, help="name of a --bbox to restrict the sample to")
    ap.add_argument("--sites", default=None, help="json list of {name, lon, lat} always included")
    ap.add_argument("--out", default="report.json")
    a = ap.parse_args()

    cfg = json.loads(Path(a.config).read_text())
    arch = {k: Archive(Path(a.root) / v["file"]) for k, v in cfg["layers"].items() if (Path(a.root) / v["file"]).exists()}
    missing_layers = [k for k in cfg["layers"] if k not in arch]
    R = {"config": a.config, "missing_layer_files": missing_layers, "checks": {}}
    C = R["checks"]

    # ---- sample tiles from the curb archive (z16 grid)
    curb = arch[cfg["curb"]]
    dz = curb.maxz - 16
    curb_z16 = sorted({(x >> dz, y >> dz) for _, x, y in curb.tile_ids()}) if dz >= 0 else sorted({(x, y) for _, x, y in curb.tile_ids()})
    boxes = {}
    for b in a.bbox:
        name, rest = b.split(":")
        boxes[name] = tuple(float(v) for v in rest.split(","))

    for pl in a.place:
        name, geoid = pl.split(":")
        try:
            import urllib.parse, urllib.request
            q = urllib.parse.urlencode({"where": f"GEOID='{geoid}'", "outFields": "GEOID", "outSR": "4326", "f": "geojson"})
            url = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/MapServer/4/query?" + q
            gj = json.loads(urllib.request.urlopen(url, timeout=60).read())
            boxes[name] = shape(gj["features"][0]["geometry"])
        except Exception as ex:  # reported, never silently skipped
            R.setdefault("place_boundary_errors", {})[name] = repr(ex)

    def in_box(xy, box):
        w, s, e, n = tile_bounds(16, *xy)
        cx, cy = (w + e) / 2, (s + n) / 2
        if hasattr(box, "contains"):
            return box.contains(Point(cx, cy))
        return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]

    # jurisdiction coverage: tiles present per layer inside each named box
    cov = {}
    for name, box in boxes.items():
        cov[name] = {}
        for k, ar in arch.items():
            d = ar.maxz - 16
            ids = {(x >> d, y >> d) if d >= 0 else (x, y) for _, x, y in ar.tile_ids()}
            cov[name][k] = sum(1 for t in ids if in_box(t, box))
    C["V-C3 tiles present per layer inside each jurisdiction box (z16 tiles)"] = cov

    pool = [t for t in curb_z16 if (not a.only or in_box(t, boxes[a.only]))]
    rnd = random.Random(a.seed)
    sample = rnd.sample(pool, min(a.tiles, len(pool))) if pool else []
    site_names = {}
    if a.sites:
        for s in json.loads(Path(a.sites).read_text()):
            t = lonlat_tile(s["lon"], s["lat"], 16)
            site_names[t] = s["name"]
            if t not in sample:
                sample.append(t)
    R["tiles_sampled"] = len(sample)
    R["sample_pool"] = len(pool)

    acc = collections.defaultdict(list)
    cnt = collections.Counter()
    prov = collections.defaultdict(collections.Counter)
    keys_seen = collections.defaultdict(collections.Counter)
    layer_presence = collections.Counter()
    worst = collections.defaultdict(list)

    for (tx, ty) in sample:
        w, s, e, n = tile_bounds(16, tx, ty)
        x0, y0 = TO_FT.transform(w, s)
        x1, y1 = TO_FT.transform(e, n)
        tb = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        tname = site_names.get((tx, ty), f"16/{tx}/{ty}")
        L = {k: ar.features_at(tx, ty) for k, ar in arch.items()}
        for k, v in L.items():
            if v:
                layer_presence[k] += 1
            for g, p, _ in v:
                cnt[f"features:{k}"] += 1
                for kk in p:
                    keys_seen[k][kk] += 1
                src = " | ".join(str(p[x]) for x in SRC_KEYS if x in p)
                kind = str(p.get("kind") or p.get("asset_type") or p.get("part") or p.get("geom_role") or "")
                prov[k][(kind, src or "(no source attribute)")] += 1
                blob = " ".join(str(x) for x in p.values())
                if GOOGLE_RE.search(blob):
                    cnt[f"google:{k}"] += 1
                has_src = any(x in p for x in SRC_KEYS)
                cnt[f"has_source:{k}"] += has_src
                cnt[f"has_image_date:{k}"] += any(DATE_KEYS.search(x) for x in p)
                cnt[f"has_verification:{k}"] += any(x in p for x in VERIF_KEYS)
                cnt[f"has_jurisdiction:{k}"] += any(x in p for x in JURIS_KEYS)
                if has_src and INFERRED_RE.search(src) and not OBSERVED_RE.search(src):
                    cnt[f"rule_or_inferred:{k}"] += 1
                if has_src and OBSERVED_RE.search(src):
                    cnt[f"observed:{k}"] += 1

        # ---------- curb geometry
        curb_lines = []
        for g, p, _ in L[cfg["curb"]]:
            for ln in lines_of(g):
                if ln.length < 1:
                    continue
                curb_lines.append((ln, p))
        tree = STRtree([c[0] for c in curb_lines]) if curb_lines else None

        def d_curb(pt):
            if not tree:
                return None
            i = tree.nearest(Point(pt))
            return curb_lines[i][0].distance(Point(pt))

        ends = []
        for ln, p in curb_lines:
            co = list(ln.coords)
            segs = [math.dist(co[i], co[i + 1]) for i in range(len(co) - 1)]
            cnt["curb_features"] += 1
            cnt["curb_vertices"] += len(co)
            cnt["curb_length_ft"] += ln.length
            cnt["curb_short_segments_lt2ft"] += sum(1 for s_ in segs if s_ < 2.0)
            cnt["curb_segments"] += len(segs)
            if not ln.is_simple:
                cnt["curb_self_intersections"] += 1
            # redundant vertices: interior vertices within 0.25 ft of the chord of their neighbours
            defl = deflections(co)
            for i, dfl in enumerate(defl, start=1):
                ch = LineString([co[i - 1], co[i + 1]])
                if abs(dfl) < 1.0 and ch.distance(Point(co[i])) < 0.25:
                    cnt["curb_redundant_vertices"] += 1
            for (i, j, turn) in find_returns(co):
                cnt["curb_returns"] += 1
                nturn = j - i + 1  # turning vertices
                acc["return_chords"].append(nturn + 1)
                if nturn == 1:
                    cnt["curb_returns_as_single_angle_point"] += 1
                elif nturn >= 3:
                    r, rms = fit_circle(co[i:j + 1])
                    if r is not None:
                        acc["return_radius_ft"].append(min(r, 500))
                        acc["return_circle_rms_ft"].append(rms)
                        if rms > 0.5:
                            cnt["curb_returns_not_circular_rms_gt_0.5ft"] += 1
                if not (p.get("n_arcs") or p.get("radius_ft") or p.get("primitive") == "arc"):
                    cnt["curb_returns_without_arc_attribute"] += 1
        # endpoints are taken after dissolving tile-buffer overlaps and merging across sub-tiles
        if curb_lines:
            merged = unary_union([c[0] for c in curb_lines])
            if merged.geom_type == "MultiLineString":
                merged = linemerge(merged)
            for ln in (merged.geoms if hasattr(merged, "geoms") else [merged]):
                co = list(ln.coords)
                if co[0] == co[-1]:
                    continue
                for end in (co[0], co[-1]):
                    if interior(end, tb):
                        ends.append(end)
        # endpoint gaps: an endpoint whose nearest other curb endpoint is 0.1 to 3 ft away
        if len(ends) > 1:
            ea = np.asarray(ends)
            for i in range(len(ea)):
                d = np.hypot(ea[:, 0] - ea[i, 0], ea[:, 1] - ea[i, 1])
                d[i] = 1e9
                m = d.min()
                cnt["curb_endpoints_interior"] += 1
                if 0.1 < m <= 3.0:
                    cnt["curb_endpoint_gaps_0.1_to_3ft"] += 1
                elif m > 3.0:
                    cnt["curb_dangling_ends_gt3ft"] += 1

        # ---------- markings
        mk = L.get(cfg.get("markings"), [])
        xw, dy = [], []
        for g, p, _ in mk:
            kind = str(p.get("kind", ""))
            if kind == "crosswalk":
                xw.append((g, p))
            if kind == "double_yellow":
                dy += lines_of(g)
        ramps = L.get(cfg.get("ramps"), [])
        ramp_pts = [g.centroid for g, p, _ in ramps]
        rtree = STRtree(ramp_pts) if ramp_pts else None
        for g, p in xw:
            pts = np.asarray([c for ln in lines_of(g) for c in ln.coords])
            if len(pts) < 2:
                continue
            c0 = pts.mean(axis=0)
            _, _, vt = np.linalg.svd(pts - c0, full_matrices=False)
            proj = (pts - c0) @ vt[0]
            for endp in (pts[proj.argmin()], pts[proj.argmax()]):
                if not interior(endp, tb):
                    continue
                cnt["crosswalk_ends"] += 1
                d = d_curb(endp)
                if d is None:
                    continue
                acc["crosswalk_end_to_curb_ft"].append(d)
                if d > 6.5:
                    cnt["crosswalk_ends_gt6.5ft_from_curb"] += 1
                    worst["crosswalk_short"].append((round(d, 1), tname))
                if rtree is not None:
                    dr = ramp_pts[rtree.nearest(Point(endp))].distance(Point(endp))
                    if dr > 22:
                        cnt["crosswalk_ends_no_ramp_within_22ft"] += 1
                else:
                    cnt["crosswalk_ends_no_ramp_within_22ft"] += 1
        # ramps
        for g, p, _ in ramps:
            c = g.centroid
            if not interior((c.x, c.y), tb):
                continue
            cnt["ramps"] += 1
            d = d_curb((c.x, c.y))
            if d is not None:
                acc["ramp_to_curb_ft"].append(d)
                if d > 6:
                    cnt["ramps_gt6ft_from_curb"] += 1
            sig = tuple(p.get(k) for k in ("f", "w", "fw", "d"))
            prov["__ramp_shape__"][str(sig)] += 1
        # driveways
        for g, p, _ in L.get(cfg.get("driveways"), []):
            c = g.centroid
            if not interior((c.x, c.y), tb):
                continue
            cnt["driveway_parts"] += 1
            d = d_curb((c.x, c.y))
            if d is not None and d > 8:
                cnt["driveway_parts_gt8ft_from_curb"] += 1
        # back of sidewalk crossing curb
        bsw = [ln for g, p, _ in L.get(cfg.get("back_sidewalk"), []) for ln in lines_of(g)]
        if tree and bsw:
            for ln in bsw:
                cnt["bsw_lines"] += 1
                hits = tree.query(ln, predicate="crosses")
                if len(hits):
                    cnt["bsw_lines_crossing_curb"] += 1
        # parcels over roadway: double-yellow centre marking inside a parcel polygon
        parcels = [g for g, p, _ in L.get(cfg.get("parcels"), []) if g.geom_type in ("Polygon", "MultiPolygon") and g.is_valid]
        if parcels and dy:
            ptree = STRtree(parcels)
            for ln in dy:
                mid = ln.interpolate(0.5, normalized=True)
                if not interior((mid.x, mid.y), tb):
                    continue
                cnt["double_yellow_lines"] += 1
                if len(ptree.query(mid, predicate="within")):
                    cnt["double_yellow_inside_a_parcel"] += 1
                    worst["parcel_over_roadway"].append(tname)
        # markings sitting on the centre line that should be at the curb side (bike, bus)
        if dy:
            dtree = STRtree(dy)
            for g, p, _ in mk:
                kind = str(p.get("kind", "")).lower()
                if not re.search(r"bike|bus", kind) or g.geom_type == "Point":
                    continue
                for ln in lines_of(g):
                    mid = ln.interpolate(0.5, normalized=True)
                    if not interior((mid.x, mid.y), tb):
                        continue
                    cnt["bike_bus_lines"] += 1
                    if dy[dtree.nearest(mid)].distance(mid) < 3.0:
                        cnt["bike_bus_lines_on_centerline"] += 1

    # ---------------- report
    g = cnt
    C["V-G1 curb vertex density"] = {
        "features": g["curb_features"], "vertices_per_100ft": round(100 * g["curb_vertices"] / max(g["curb_length_ft"], 1), 2),
        "segments_shorter_than_2ft_pct": pct(g["curb_short_segments_lt2ft"], g["curb_segments"]),
        "redundant_vertices_pct": pct(g["curb_redundant_vertices"], g["curb_vertices"]),
        "pass_rule": "redundant vertices 0 percent, no segment under 2 ft outside an arc"}
    C["V-G2 curb returns"] = {
        "returns_found": g["curb_returns"],
        "returns_that_are_a_single_angle_point_pct": pct(g["curb_returns_as_single_angle_point"], g["curb_returns"]),
        "returns_without_arc_attribute_pct": pct(g["curb_returns_without_arc_attribute"], g["curb_returns"]),
        "returns_not_circular_rms_gt_0.5ft_pct_of_fitted": pct(g["curb_returns_not_circular_rms_gt_0.5ft"], len(acc["return_circle_rms_ft"])),
        "chords_per_return": quant(acc["return_chords"]), "fitted_radius_ft": quant(acc["return_radius_ft"]),
        "circle_rms_ft": quant(acc["return_circle_rms_ft"]),
        "pass_rule": "every return carries arc attributes (radius, PC, PT) and its vertices lie on one circle within 0.5 ft"}
    if acc["return_radius_ft"]:
        rr = collections.Counter(round(r) for r in acc["return_radius_ft"])
        C["V-G2 curb returns"]["most_common_radii_ft"] = rr.most_common(6)
    C["V-T1 curb topology"] = {
        "interior_endpoints": g["curb_endpoints_interior"],
        "endpoint_gaps_0.1_to_3ft_pct": pct(g["curb_endpoint_gaps_0.1_to_3ft"], g["curb_endpoints_interior"]),
        "dangling_ends_gt3ft_pct": pct(g["curb_dangling_ends_gt3ft"], g["curb_endpoints_interior"]),
        "self_intersecting_features": g["curb_self_intersections"],
        "pass_rule": "no gaps between 0.1 and 3 ft, no self-intersections. Dangling ends are legitimate only at driveways and tile clips and need review"}
    P = {}
    for k in arch:
        n = g[f"features:{k}"]
        P[k] = {"features": n, "attributes_seen": sorted(keys_seen[k]),
                "has_source_pct": pct(g[f"has_source:{k}"], n), "has_image_date_pct": pct(g[f"has_image_date:{k}"], n),
                "has_verification_state_pct": pct(g[f"has_verification:{k}"], n), "has_jurisdiction_pct": pct(g[f"has_jurisdiction:{k}"], n),
                "source_is_observation_pct": pct(g[f"observed:{k}"], n), "source_is_rule_or_inference_pct": pct(g[f"rule_or_inferred:{k}"], n),
                "attributed_to_google": g[f"google:{k}"],
                "top_kind_and_source": [(f"{kk} <- {ss}", c) for (kk, ss), c in prov[k].most_common(8)]}
    C["V-P1 provenance and verification attributes per layer"] = P
    C["V-R1 crosswalk ends reach a curb"] = {"ends": g["crosswalk_ends"], "ends_gt6.5ft_from_curb_pct": pct(g["crosswalk_ends_gt6.5ft_from_curb"], g["crosswalk_ends"]),
                                              "distance_ft": quant(acc["crosswalk_end_to_curb_ft"]), "worst": sorted(worst["crosswalk_short"], reverse=True)[:10]}
    C["V-R2 crosswalk ends have a ramp within 22 ft"] = {"ends": g["crosswalk_ends"], "no_ramp_pct": pct(g["crosswalk_ends_no_ramp_within_22ft"], g["crosswalk_ends"]),
                                                         "note": "a missing ramp is a finding to verify on the aerial, not an instruction to add a ramp"}
    C["V-R3 ramps sit on a curb"] = {"ramps": g["ramps"], "gt6ft_from_curb_pct": pct(g["ramps_gt6ft_from_curb"], g["ramps"]), "distance_ft": quant(acc["ramp_to_curb_ft"])}
    shapes = prov["__ramp_shape__"]
    tot = sum(shapes.values())
    C["V-R7 ramp templating"] = {"ramps": tot, "distinct_shapes": len(shapes), "most_common": [(k, v, pct(v, tot)) for k, v in shapes.most_common(5)],
                                  "pass_rule": "shape parameters come from observation. One template covering nearly all ramps means the layer is a design assumption, not existing conditions"}
    C["V-R4 driveways sit on a curb"] = {"parts": g["driveway_parts"], "gt8ft_from_curb_pct": pct(g["driveway_parts_gt8ft_from_curb"], g["driveway_parts"])}
    C["V-R9 back of sidewalk never crosses the curb"] = {"lines": g["bsw_lines"], "crossing_curb_pct": pct(g["bsw_lines_crossing_curb"], g["bsw_lines"])}
    C["V-R6 parcels do not cover the roadway"] = {"double_yellow_lines_tested": g["double_yellow_lines"], "inside_a_parcel_pct": pct(g["double_yellow_inside_a_parcel"], g["double_yellow_lines"]),
                                                  "tiles": sorted(set(worst["parcel_over_roadway"]))[:12]}
    C["V-R11 bike and bus markings are not on the centre line"] = {"lines": g["bike_bus_lines"], "on_centerline_pct": pct(g["bike_bus_lines_on_centerline"], g["bike_bus_lines"])}
    C["V-C1 layer presence in sampled tiles that have curb"] = {k: pct(layer_presence[k], len(sample)) for k in arch}
    Path(a.out).write_text(json.dumps(R, indent=1))
    print(json.dumps(R, indent=1))


if __name__ == "__main__":
    main()
