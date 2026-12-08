#!/usr/bin/env python3
"""Marking relationship rules for published SDS base map layers.

Orchestrator-owned and independent of the generators: it reads only published PMTiles and
tests how drawn elements relate to each other. A layer can pass every single-feature check
and still be wrong at an intersection; these rules test the relationships.

  M1  every non-line element is a block reference (block name, insertion point, rotation)
  M2  arrows sit inside a lane, never on a line, crosswalk or stop bar
  M3  lane movement: left arrow only beside the centre line, right arrow only in the curb lane
  M4  crosswalk bars carry a 24 in width; crosswalks reach both curbs
  M5  stop bar topology: centre line to right curb, 4 ft or more clear of the crosswalk,
      parallel to it, square to the lanes, no line running through it, one per approach
  M6  line ends: every lane line and centre line ends on a stop bar, a crosswalk or the next
      piece of the same line; no centre line through a crosswalk or a curb
  M7  curb ramps have no bottom edge (the curb line is the bottom) and touch the curb
  M8  intersections: lanes entering against lanes receiving, centre line continuity, stop bar
      on every signalised approach, wide legs with no lane markings
  M9  no stacked duplicates (same symbol within 6 ft, overlapping arrows, overlapping driveways)
  M10 sign posts carry a sign code
  M11 drawn from paint: longitudinal lines, stop bars and crosswalks name imagery or an agency
      marking record as their basis (not a lane model or a setback rule); the share of lane
      spacings in one half foot (template indicator) and the centre line offset from the curb
      midpoint are reported
  M5h stop bars only on approaches that stop (signal, or a stop or yield record on that leg)
  M2f arrows and legends sit inside the roadway (curb on both sides)

Usage: marking_rules.py --root <gh-pages checkout> --config layers.<name>.json [--tiles N]
                        [--sites sites.json] [--out report.json]
Every rule reports tested, failed and rate, with up to 8 example locations. Nothing is excluded.
"""
import argparse, collections, json, math, random, sys
from pathlib import Path

from pyproj import Transformer
from shapely.geometry import LineString, Point, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

sys.path.insert(0, str(Path(__file__).parent))
from sds_validate import Archive, tile_bounds, lonlat_tile, TO_FT  # noqa: E402
import re

SIGN_CODE = re.compile(r"^(R|W|S|SW|SR|SG|D|G|M|E|OM|I|C)\d+[A-Z]?(-\d+[A-Z]?)?(\s?\(CA\))?", re.I)

TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
ROT_KEYS = ("rot", "rotation", "angle", "bearing", "heading", "azimuth")
BLOCK_KEYS = ("block", "blk", "symbol", "block_name")
WIDTH_KEYS = ("bar_w", "bar_width", "width", "w", "line_w")
LONG = ("double_yellow", "lane_line")


def parts(geom):
    t = geom.geom_type
    if t == "LineString":
        return [geom]
    if t == "MultiLineString":
        return list(geom.geoms)
    if t == "Polygon":
        return [LineString(geom.exterior.coords)]
    if t == "MultiPolygon":
        return [LineString(g.exterior.coords) for g in geom.geoms]
    return []


def unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n else (0.0, 0.0)


def axis(line):
    c = list(line.coords)
    return unit(c[0], c[-1])


def angle_between(u, v):
    """Unsigned angle between two undirected axes, degrees, 0 to 90."""
    d = abs(u[0] * v[0] + u[1] * v[1])
    return math.degrees(math.acos(max(-1.0, min(1.0, d))))


def crossings(geom):
    if geom.is_empty:
        return []
    t = geom.geom_type
    if t == "Point":
        return [geom]
    if t in ("MultiPoint", "GeometryCollection"):
        out = []
        for g in geom.geoms:
            out += crossings(g)
        return out
    if t in ("LineString", "MultiLineString"):
        return [geom.centroid]
    return []


class Rule:
    def __init__(self):
        self.tested = 0
        self.failed = 0
        self.examples = []

    def add(self, bad, xy=None, note=None):
        self.tested += 1
        if bad:
            self.failed += 1
            if xy is not None and len(self.examples) < 8:
                lon, lat = TO_LL.transform(xy[0], xy[1])
                self.examples.append({"lon": round(lon, 6), "lat": round(lat, 6), **({"note": note} if note else {})})

    def out(self):
        return {"tested": self.tested, "failed": self.failed,
                "rate_pct": round(100.0 * self.failed / self.tested, 1) if self.tested else None,
                "examples": self.examples}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--tiles", type=int, default=60)
    ap.add_argument("--seed", type=int, default=20261207)
    ap.add_argument("--sites", default=None)
    ap.add_argument("--out", default="marking_rules.json")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text())
    files = dict(cfg["layers"])
    for i, f in enumerate(cfg.get("centerline_files", [])):
        files[f"centerline_{i}"] = {"file": f}
    arch = {k: Archive(Path(a.root) / v["file"]) for k, v in files.items() if (Path(a.root) / v["file"]).exists()}
    need = [cfg["markings"], cfg["curb"]]
    for k in need:
        if k not in arch:
            print(json.dumps({"error": f"required layer file missing: {k}"}))
            return 0
    mk = arch[cfg["markings"]]
    ids = sorted({(x >> (mk.maxz - 16), y >> (mk.maxz - 16)) if mk.maxz >= 16 else (x, y) for _, x, y in mk.tile_ids()})
    rnd = random.Random(a.seed)
    sample = rnd.sample(ids, min(a.tiles, len(ids)))
    if a.sites:
        for s in json.loads(Path(a.sites).read_text()):
            t = lonlat_tile(s["lon"], s["lat"], 16)
            if t not in sample:
                sample.append(t)

    R = collections.defaultdict(Rule)
    N = collections.Counter()
    hist = collections.defaultdict(collections.Counter)

    for (tx, ty) in sample:
        w, s, e, n = tile_bounds(16, tx, ty)
        x0, y0 = TO_FT.transform(w, s)
        x1, y1 = TO_FT.transform(e, n)
        tb = box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        inner = tb.buffer(-60)
        core = tb.buffer(-150)
        L = {k: ar.features_at(tx, ty) for k, ar in arch.items()}

        by = collections.defaultdict(list)
        for g, p, _ in L[cfg["markings"]]:
            by[p.get("kind")].append((g, p))
        curbs = [ln for g, _, _ in L[cfg["curb"]] for ln in parts(g) if ln.length >= 1]
        curb_tree = STRtree(curbs) if curbs else None
        curb_u = unary_union(curbs) if curbs else None
        longs = [(ln, k) for k in LONG for g, _ in by.get(k, []) for ln in parts(g) if ln.length >= 1]
        long_tree = STRtree([l[0] for l in longs]) if longs else None
        xw = [ln for g, _ in by.get("crosswalk", []) + by.get("crosswalk_std", []) for ln in parts(g) if ln.length >= 1]
        xw_tree = STRtree(xw) if xw else None
        stops = [ln for g, _ in by.get("limit_line", []) for ln in parts(g) if ln.length >= 1]
        stop_tree = STRtree(stops) if stops else None
        N["tiles"] += 1
        N["tiles_with_markings"] += bool(L[cfg["markings"]])

        def near(tree, items, geom, dist):
            if tree is None:
                return []
            return [items[i] for i in tree.query(geom.buffer(dist)) if (items[i][0] if isinstance(items[i], tuple) else items[i]).distance(geom) <= dist]

        def d_to(tree, items, geom):
            if tree is None:
                return None
            i = tree.nearest(geom)
            it = items[i]
            return (it[0] if isinstance(it, tuple) else it).distance(geom)

        def transect(c, nrm, half=70.0):
            """Ordered crossings of a line through c along nrm: [(t, kind)], t > 0 on the nrm side."""
            tr = LineString([(c[0] - nrm[0] * half, c[1] - nrm[1] * half), (c[0] + nrm[0] * half, c[1] + nrm[1] * half)])
            out = []
            if long_tree is not None:
                for i in long_tree.query(tr):
                    for pt in crossings(tr.intersection(longs[i][0])):
                        out.append(((pt.x - c[0]) * nrm[0] + (pt.y - c[1]) * nrm[1], longs[i][1]))
            if curb_tree is not None:
                for i in curb_tree.query(tr):
                    for pt in crossings(tr.intersection(curbs[i])):
                        out.append(((pt.x - c[0]) * nrm[0] + (pt.y - c[1]) * nrm[1], "curb"))
            return sorted(out)

        # ---------------- M11 drawn from paint, not from a model
        for k, label in (("double_yellow", "centre line"), ("lane_line", "lane line"), ("limit_line", "stop bar"),
                         ("crosswalk", "crosswalk"), ("crosswalk_std", "crosswalk")):
            for g, p in by.get(k, []):
                c = g.centroid
                if not inner.contains(c):
                    continue
                prov = str(p.get("provenance") or p.get("source") or p.get("basis") or "")
                hist[f"basis of {label}"][prov or "none stated"] += 1
                low = prov.lower()
                modeled = (not prov) or any(w in low for w in ("reconstruct", "model", "setback", "template", "rule", "assum", "inferred"))
                R[f"M11a {label} is read from paint (imagery or an agency marking record), not built from a model or rule"].add(
                    modeled, (c.x, c.y), prov or "no basis stated")

        # ---------------- M1 blocks
        for g, p in by.get("mutcd_arrow", []):
            is_ref = g.geom_type == "Point" and any(k in p for k in BLOCK_KEYS) and any(k in p for k in ROT_KEYS)
            R["M1a arrow is a block reference (point + block name + rotation), not a drawn outline"].add(not is_ref, g.centroid.coords[0])
        for g, p in by.get("pavement_legend", []):
            is_ref = g.geom_type == "Point" and any(k in p for k in BLOCK_KEYS) and any(k in p for k in ROT_KEYS)
            R["M1b pavement legend is a block reference with rotation"].add(not is_ref, g.centroid.coords[0], p.get("label"))
        ak = cfg.get("physical_assets", "physical_assets")
        assets = [(g, p) for g, p, _ in L.get(ak, []) if g.geom_type == "Point"]
        for g, p in assets:
            R["M1c roadside symbol carries a block name"].add(not any(k in p for k in BLOCK_KEYS))
            R["M1d roadside symbol carries a rotation"].add(not any(k in p for k in ROT_KEYS))

        # ---------------- M2 / M3 arrows
        arrows = [(g, p) for g, p in by.get("mutcd_arrow", []) if g.geom_type in ("Polygon", "MultiPolygon")]
        for g, p in arrows:
            c = g.centroid
            if not inner.contains(c):
                continue
            cxy = (c.x, c.y)
            touch_line = bool(near(long_tree, longs, g, 0.3))
            R["M2a arrow clear of every lane line and centre line"].add(touch_line, cxy, p.get("arrow_kind"))
            on_x = bool(near(xw_tree, xw, g, 0.3)) or bool(near(stop_tree, stops, g, 0.3))
            R["M2b arrow clear of crosswalks and stop bars"].add(on_x, cxy)
            mrr = g.minimum_rotated_rectangle
            rc = list(mrr.exterior.coords)
            e1, e2 = LineString(rc[0:2]), LineString(rc[1:3])
            u = axis(e1 if e1.length >= e2.length else e2)
            target, best = None, 1e9
            for tree, items in ((stop_tree, stops), (xw_tree, xw)):
                if tree is None:
                    continue
                it = items[tree.nearest(c)]
                d = it.distance(c)
                if d < best:
                    best, target = d, it
            ahead = best <= 200 and target is not None
            R["M2c arrow has a stop bar or crosswalk within 200 ft"].add(not ahead, cxy)
            if not ahead:
                continue
            q = target.interpolate(target.project(c))
            sgn = 1.0 if (q.x - c.x) * u[0] + (q.y - c.y) * u[1] >= 0 else -1.0
            h = (u[0] * sgn, u[1] * sgn)
            nl = (-h[1], h[0])                       # left of the direction of travel
            tr = transect(cxy, nl)
            left = [t for t in tr if t[0] > 0.5]
            right = [t for t in tr if t[0] < -0.5]
            lk = left[0][1] if left else None
            rk = right[-1][1] if right else None
            R["M2d arrow sits between two drawn lane boundaries (lines or curb within 70 ft each side)"].add(lk is None or rk is None, cxy)
            if lk and rk:
                wd = left[0][0] - right[-1][0]
                hist["arrow lane width ft"][int(wd // 2 * 2)] += 1
                R["M2e arrow lane is 8.5 to 20 ft wide"].add(not (8.5 <= wd <= 20.0), cxy, f"{wd:.1f} ft")
            kind = str(p.get("arrow_kind") or "")
            if "left" in kind and "right" not in kind:
                R["M3a left arrow lane is beside the centre line (or a median curb)"].add(lk not in ("double_yellow", "curb"), cxy, f"left boundary: {lk}")
                dy_right = any(k == "double_yellow" for _, k in right) and not any(k == "double_yellow" for _, k in left)
                R["M3b left arrow is on the correct side of the centre line"].add(dy_right, cxy)
            if "right" in kind and "left" not in kind:
                R["M3c right arrow lane is the curb lane"].add(rk != "curb", cxy, f"right boundary: {rk}")

        # ---------------- M4 crosswalks
        for g, p in by.get("crosswalk", []) + by.get("crosswalk_std", []):
            c = g.centroid
            ps = [ln for ln in parts(g) if ln.length >= 1]
            if not ps:
                continue
            style = "two-line" if len(ps) <= 2 else "bars" if len(ps) >= 4 else "other"
            hist["crosswalk drawing"][f"{g.geom_type}:{style}"] += 1
            has_w = g.geom_type in ("Polygon", "MultiPolygon") or any(k in p for k in WIDTH_KEYS)
            R["M4a crosswalk carries its line or bar width (24 in bars, 12 in lines)"].add(not has_w, (c.x, c.y))
            R["M4b crosswalk states its type (two-line, ladder, continental)"].add(not any(k in p for k in ("style", "type", "xw_type", "pattern")), (c.x, c.y))
            if style == "bars":
                sp = sorted(ps, key=lambda ln: ln.centroid.x + ln.centroid.y)
                gaps = [sp[i].distance(sp[i + 1]) for i in range(len(sp) - 1)]
                if gaps:
                    hist["bar gap ft"][round(sorted(gaps)[len(gaps) // 2])] += 1
            if inner.contains(c) and curb_tree is not None and style == "two-line":
                for ln in ps:
                    for end in (ln.coords[0], ln.coords[-1]):
                        d = d_to(curb_tree, curbs, Point(end))
                        R["M4c two-line crosswalk end lands on the curb (within 1.5 ft)"].add(d is None or d > 1.5, end, f"{d:.1f} ft" if d is not None else None)

        # ---------------- M4d crosswalk reaches a curb ramp at both ends of its run
        rk4 = cfg.get("ramps")
        if rk4 in L:
            ramp_g = [unary_union(parts(g)) for g, _, _ in L[rk4] if parts(g)]
            ramp_tree = STRtree(ramp_g) if ramp_g else None
            for g, p in by.get("crosswalk", []) + by.get("crosswalk_std", []):
                c = g.centroid
                if not inner.contains(c) or g.length < 20:
                    continue
                rect = g.minimum_rotated_rectangle
                if rect.geom_type != "Polygon":
                    continue
                rc = list(rect.exterior.coords)[:4]
                edges = [LineString([rc[i], rc[(i + 1) % 4]]) for i in range(4)]
                short = sorted(edges, key=lambda e: e.length)[:2]
                run = max(e.length for e in edges)
                if run < 18:
                    continue
                for e in short:
                    d = min((ramp_g[i].distance(e) for i in ramp_tree.query(e.buffer(12))), default=None) if ramp_tree is not None else None
                    R["M4d crosswalk end has a curb ramp within 6 ft"].add(d is None or d > 6.0, e.centroid.coords[0],
                                                                         "no ramp within 12 ft" if d is None else f"{d:.1f} ft")
                    if d is not None:
                        hist["crosswalk end to ramp ft"][min(12, round(d))] += 1

        # ---------------- M5 stop bars
        for ln in stops:
            c = ln.centroid
            if not inner.contains(c):
                continue
            cxy = (c.x, c.y)
            e0, e1 = Point(ln.coords[0]), Point(ln.coords[-1])
            dc = [d_to(curb_tree, curbs, e) for e in (e0, e1)]
            dyl = [(l, k) for l, k in longs if k == "double_yellow"]
            dd = [min((l.distance(e) for l, _ in dyl), default=None) for e in (e0, e1)]
            curb_end = [d is not None and d <= 1.5 for d in dc]
            centre_end = [d is not None and d <= 1.5 for d in dd]
            ok = (curb_end[0] and (centre_end[1] or curb_end[1])) or (curb_end[1] and (centre_end[0] or curb_end[0]))
            R["M5a stop bar runs from the centre line (or median) to the curb"].add(not ok, cxy,
                f"ends to curb {dc[0] if dc[0] is None else round(dc[0],1)}/{dc[1] if dc[1] is None else round(dc[1],1)} ft")
            R["M5b stop bar reaches a curb at one end"].add(not any(curb_end), cxy)
            near_c = min((d for d in dc if d is not None), default=None)
            if near_c is not None:
                hist["stop bar end to curb ft"][min(15, int(near_c))] += 1
            far_dy = min((d for d in dd if d is not None), default=None)
            if far_dy is not None:
                hist["stop bar end to centre line ft"][min(15, int(far_dy))] += 1
            dx = d_to(xw_tree, xw, ln)
            if dx is not None and dx <= 30:
                hist["stop bar to crosswalk ft"][min(12, int(dx))] += 1
                R["M5c stop bar is 4 ft or more clear of the crosswalk"].add(dx < 3.9, cxy, f"{dx:.1f} ft")
                xl = xw[xw_tree.nearest(ln)]
                ang = angle_between(axis(ln), axis(xl))     # bars run with traffic, edge lines across it
                R["M5d stop bar is parallel to its crosswalk (3 degrees; square to the bars of a ladder)"].add(min(ang, 90.0 - ang) > 3.0, cxy, f"{min(ang, 90.0 - ang):.0f} deg")
            else:
                N["stop bars with no crosswalk within 30 ft"] += 1
            nl = near(long_tree, longs, ln, 30.0)
            if nl:
                best = min(nl, key=lambda it: it[0].distance(ln))
                skew = abs(90.0 - angle_between(axis(ln), axis(best[0])))
                R["M5e stop bar is square to the lane lines (within 10 degrees)"].add(skew > 10.0, cxy, f"{skew:.0f} deg")
            through = False
            for l, k in near(long_tree, longs, ln, 0.01):
                x = l.intersection(ln)
                if x.is_empty:
                    continue
                pt = x.centroid
                dpos = l.project(pt)
                if dpos > 2.0 and l.length - dpos > 2.0:
                    through = True
            R["M5f no lane line or centre line runs through the stop bar"].add(through, cxy)
            others = [o for o in near(stop_tree, stops, ln, 6.0) if o is not ln and not o.equals(ln)]
            R["M5g one stop bar per approach (no second bar within 6 ft)"].add(bool(others), cxy)

        # ---------------- M6 line ends and lines through crosswalks or curbs
        end_pts = []
        for l, k in longs:
            end_pts += [Point(l.coords[0]), Point(l.coords[-1])]
        end_tree = STRtree(end_pts) if end_pts else None
        for l, k in longs:
            for idx, end in enumerate((l.coords[0], l.coords[-1])):
                pt = Point(end)
                if not tb.buffer(-10).contains(pt):
                    continue
                on_stop = (d_to(stop_tree, stops, pt) or 1e9) <= 1.5
                on_xw = (d_to(xw_tree, xw, pt) or 1e9) <= 1.5
                joined = sum(1 for i in end_tree.query(pt.buffer(1.0)) if end_pts[i].distance(pt) <= 1.0) >= 2
                bad_end = not (on_stop or on_xw or joined)
                if bad_end:
                    gap = min(d_to(stop_tree, stops, pt) or 1e9, d_to(xw_tree, xw, pt) or 1e9)
                    hist[f"{k} loose end: distance to nearest stop bar or crosswalk ft"]["none within 100" if gap > 100 else int(gap // 5 * 5)] += 1
                R[f"M6a {k} end lands on a stop bar, a crosswalk or the next piece of the line"].add(bad_end, end)
            if not inner.intersects(l):
                continue
            if xw_tree is not None:
                hit = False
                for i in xw_tree.query(l):
                    x = l.intersection(xw[i])
                    if x.is_empty:
                        continue
                    dpos = l.project(x.centroid)
                    if dpos > 3.0 and l.length - dpos > 3.0:
                        hit = True
                R[f"M6b {k} does not run through a crosswalk"].add(hit, l.interpolate(0.5, normalized=True).coords[0])
            if curb_tree is not None:
                hit = any(l.crosses(curbs[i]) for i in curb_tree.query(l))
                R[f"M6c {k} does not cross a curb line"].add(hit, l.interpolate(0.5, normalized=True).coords[0])

        # ---------------- M7 ramps
        rk = cfg.get("ramps")
        if rk in L and curb_u is not None:
            band = None
            for g, p, _ in L[rk]:
                c = g.centroid
                if not inner.contains(c):
                    continue
                ps = parts(g)
                if not ps:
                    continue
                geom = unary_union(ps)
                local = unary_union([curbs[i] for i in curb_tree.query(geom.buffer(3))]) if curb_tree is not None else None
                if local is None or local.is_empty:
                    R["M7b ramp touches the curb line (within 1 ft)"].add(True, (c.x, c.y))
                    continue
                on = geom.intersection(local.buffer(0.4)).length
                R["M7a ramp has no bottom edge drawn on the curb line (2 ft or more of ramp linework on the curb)"].add(on >= 2.0, (c.x, c.y), f"{on:.1f} ft on curb")
                R["M7b ramp touches the curb line (within 1 ft)"].add(geom.distance(local) > 1.0, (c.x, c.y))
                closed = any(ln.is_ring for ln in ps)
                R["M7c ramp is open linework, not a closed outline"].add(closed, (c.x, c.y))

        # ---------------- M9 stacked duplicates
        groups = collections.defaultdict(list)
        for g, p in assets:
            groups[p.get("asset_type")].append(g)
        for kind, pts in groups.items():
            tree = STRtree(pts)
            for i, pt in enumerate(pts):
                if not inner.contains(pt):
                    continue
                rad = 40.0 if kind == "railroad_crossing" else 6.0
                dup = any(j != i and pts[j].distance(pt) <= rad for j in tree.query(pt.buffer(rad)))
                R[f"M9a no second {kind} within {rad:.0f} ft"].add(dup, (pt.x, pt.y))
        # ---------------- M10 sign posts carry a sign code
        for g, p in assets:
            if p.get("asset_type") != "mutcd_sign" or not inner.contains(g):
                continue
            lab = str(p.get("label") or p.get("mutcd") or p.get("code") or "").strip()
            coded = bool(SIGN_CODE.match(lab))
            R["M10a sign post carries a sign code (R1-1, W11-2, R30A(CA) ...)"].add(not coded, (g.x, g.y), lab or "no label")
            hist["sign label"][lab if coded else f"not a code: {lab[:24] or 'blank'}"] += 1
        polys = [g for g, _ in arrows]
        if polys:
            tree = STRtree(polys)
            for i, g in enumerate(polys):
                dup = any(j != i and polys[j].intersects(g) for j in tree.query(g))
                R["M9b arrows do not overlap each other"].add(dup, g.centroid.coords[0])
        legs_pts = [(g, p) for g, p in by.get("pavement_legend", []) if g.geom_type == "Point"]
        if legs_pts:
            tree = STRtree([g for g, _ in legs_pts])
            for i, (g, p) in enumerate(legs_pts):
                dup = any(j != i and legs_pts[j][0].distance(g) <= 6.0 for j in tree.query(g.buffer(6.0)))
                R["M9c no second pavement legend within 6 ft"].add(dup, (g.x, g.y), p.get("label"))

        dk = cfg.get("driveways")
        if dk in L:
            hulls = [g.convex_hull for g, p, _ in L[dk] if p.get("part") == "x" and g.convex_hull.area > 4]
            if hulls:
                tree = STRtree(hulls)
                for i, hgeom in enumerate(hulls):
                    if not inner.contains(hgeom.centroid):
                        continue
                    dup = any(j != i and hulls[j].intersection(hgeom).area > 0.2 * min(hgeom.area, hulls[j].area) for j in tree.query(hgeom))
                    R["M9d driveways do not overlap each other (more than 20 percent of the apron)"].add(dup, hgeom.centroid.coords[0])
                    if curb_tree is not None:
                        R["M9e driveway apron touches the curb line (within 1.5 ft)"].add((d_to(curb_tree, curbs, hgeom) or 0) > 1.5, hgeom.centroid.coords[0])

        # ---------------- M8 intersections
        cl = []
        for k in L:
            if k.startswith("centerline_"):
                for g, p, _ in L[k]:
                    for ln in parts(g):
                        if ln.length >= 20 and ln.intersects(tb):
                            cl.append((ln, p))
        nodes = collections.defaultdict(list)
        for ln, p in cl:
            co = list(ln.coords)
            nodes[(round(co[0][0] / 3), round(co[0][1] / 3))].append((ln, p, 0))
            nodes[(round(co[-1][0] / 3), round(co[-1][1] / 3))].append((ln, p, 1))
        controls = [(g, p) for g, p, _ in L.get(cfg.get("control") or "", []) if g.geom_type == "Point"]
        ctl_tree = STRtree([c[0] for c in controls]) if controls else None
        cl_lines = [c[0] for c in cl if str(c[1].get("Type") or "") not in ("Freeway", "Ramp", "Railroad")]
        fw_lines = [c[0] for c in cl if str(c[1].get("Type") or "") in ("Freeway", "Ramp")]
        cl_tree = STRtree(cl_lines) if cl_lines else None
        for k, label in (("mutcd_arrow", "arrow"), ("pavement_legend", "pavement legend")):
            for g, p in by.get(k, []):
                c = g.centroid
                if not inner.contains(c) or cl_tree is None:
                    continue
                cand = [cl_lines[i] for i in cl_tree.query(c.buffer(80)) if cl_lines[i].distance(c) <= 80]
                if any(l.distance(c) <= 30 for l in fw_lines):
                    N[f"{label} on a freeway or ramp (no curb published there, not tested)"] += 1
                    continue
                if not cand:
                    N[f"{label} with no street centerline within 80 ft"] += 1
                    continue
                dcurb = d_to(curb_tree, curbs, c)
                if dcurb is None or dcurb > 150:
                    N[f"{label} where no curb line is published within 150 ft"] += 1
                    continue
                both = False
                for ln in cand:          # near a corner the nearest centerline can be the cross street: any street may pass it
                    s0 = ln.project(c)
                    qa, qb = ln.interpolate(max(0.0, s0 - 3)), ln.interpolate(min(ln.length, s0 + 3))
                    if qa.distance(qb) < 0.5:
                        continue
                    u = unit((qa.x, qa.y), (qb.x, qb.y))
                    tr = transect((c.x, c.y), (-u[1], u[0]), 70.0)
                    if any(k2 == "curb" and t > 0 for t, k2 in tr) and any(k2 == "curb" and t < 0 for t, k2 in tr):
                        both = True
                        break
                R[f"M2f {label} sits inside the roadway (curb on both sides within 70 ft)"].add(not both, (c.x, c.y))
        signals = [g for g, p in assets if p.get("asset_type") == "traffic_signal_head"]
        sig_tree = STRtree(signals) if signals else None
        for key, inc in nodes.items():
            seen, legs = set(), []
            for ln, p, endi in inc:
                kk = (round(ln.length), p.get("id") or p.get("OBJECTID"))
                if kk in seen:
                    continue
                seen.add(kk)
                legs.append((ln, p, endi))
            if len(legs) < 3:
                continue
            node = Point(legs[0][0].coords[0] if legs[0][2] == 0 else legs[0][0].coords[-1])
            if not core.contains(node):
                continue
            N["intersections"] += 1
            signalised = sig_tree is not None and any(signals[i].distance(node) <= 110 for i in sig_tree.query(node.buffer(110)))
            N["intersections signalised (signal head within 110 ft)"] += signalised
            flags = 0
            info = []
            leg_segs = [ln if ln.length <= 130 else (LineString([ln.coords[0], ln.interpolate(130).coords[0]]) if endi == 0
                        else LineString([ln.interpolate(ln.length - 130).coords[0], ln.coords[-1]])) for ln, _, endi in legs]
            stop_legs, ctl_signal = set(), False
            if ctl_tree is not None:
                for i in ctl_tree.query(node.buffer(120)):
                    cg, cp = controls[i]
                    if cg.distance(node) > 120:
                        continue
                    kind = str(cp.get("control") or "").lower()
                    if kind.startswith("signal"):
                        ctl_signal = True
                    elif kind:
                        stop_legs.add(min(range(len(leg_segs)), key=lambda j: leg_segs[j].distance(cg)))
            N["intersections with no signal, stop or yield record"] += (ctl_tree is not None and not (signalised or ctl_signal or stop_legs))
            for li, (ln, p, endi) in enumerate(legs):
                dist = min(75.0, ln.length * 0.8)
                pos = dist if endi == 0 else ln.length - dist
                pos2 = min(ln.length, dist + 5) if endi == 0 else max(0.0, ln.length - dist - 5)
                pa, pb = ln.interpolate(pos), ln.interpolate(pos2)
                d = unit((pa.x, pa.y), (pb.x, pb.y))            # away from the node
                nrm = (-d[1], d[0])                              # approach lanes are on this side
                tr = transect((pa.x, pa.y), nrm, 60.0)
                cl_pos = [t for t, k in tr if k == "curb" and t > 0]
                cr_pos = [t for t, k in tr if k == "curb" and t < 0]
                seg = ln if ln.length <= 130 else (LineString([ln.coords[0], ln.interpolate(130).coords[0]]) if endi == 0
                                                  else LineString([ln.interpolate(ln.length - 130).coords[0], ln.coords[-1]]))
                has_xw = xw_tree is not None and any(xw[i].distance(seg) <= 3 for i in xw_tree.query(seg.buffer(3)))
                has_stop = stop_tree is not None and any(stops[i].distance(seg) <= 14 for i in stop_tree.query(seg.buffer(14)))
                rec = {"brg": math.degrees(math.atan2(d[1], d[0])), "type": p.get("Type"), "xw": has_xw, "stop": has_stop,
                       "w": None, "dy": None, "app": None, "dep": None}
                if cl_pos and cr_pos:
                    tl, trr = min(cl_pos), max(cr_pos)
                    rec["w"] = tl - trr
                    inside = [(t, k) for t, k in tr if trr + 1 < t < tl - 1 and k != "curb"]
                    dys = [t for t, k in inside if k == "double_yellow"]
                    lanes = [t for t, k in inside if k == "lane_line"]
                    rec["lines"] = len(inside)
                    if dys:
                        mid = sum(dys) / len(dys)
                        rec["dy"] = mid
                        rec["app"] = 1 + sum(1 for t in lanes if t > mid)
                        rec["dep"] = 1 + sum(1 for t in lanes if t < mid)
                    pos_all = sorted(t for t, _ in inside)
                    for t0, t1 in zip(pos_all, pos_all[1:]):
                        sp = t1 - t0
                        if sp < 6.0:                 # the two lines of one double line
                            continue
                        hist["spacing between adjacent lane boundaries ft"][round(sp * 2) / 2] += 1
                    if dys:
                        off = rec["dy"] - (tl + trr) / 2.0
                        hist["centre line offset from curb midpoint ft"][max(-10, min(10, round(off)))] += 1
                    wide = rec["w"] >= 44 and p.get("Type") != "Minor"
                    if wide:
                        bad = rec["lines"] == 0
                        flags += bad
                        R["M8a wide leg (44 ft or more, not a minor street) has lane markings"].add(bad, (pa.x, pa.y), f"{rec['w']:.0f} ft curb to curb")
                else:
                    N["legs with no curb on both sides at 75 ft"] += 1
                N["legs"] += 1
                if ctl_tree is not None and has_stop:
                    controlled = signalised or ctl_signal or li in stop_legs
                    flags += not controlled
                    R["M5h stop bar is on an approach that stops (signal, or a stop or yield record on that leg)"].add(
                        not controlled, (pa.x, pa.y), "no control record at this intersection" if not stop_legs else "stop record is on another leg")
                if signalised:
                    bad = not has_stop
                    flags += bad
                    R["M8b signalised approach has a stop bar"].add(bad, (pa.x, pa.y))
                    R["M8c signalised approach has a crosswalk drawn (review where the crossing is closed)"].add(not has_xw, (pa.x, pa.y))
                info.append(rec)
            for i, ri in enumerate(info):
                opp = [rj for j, rj in enumerate(info) if j != i and abs(abs(((rj["brg"] - ri["brg"] + 180) % 360) - 180) - 180) <= 30]
                if not opp:
                    continue
                rj = min(opp, key=lambda r: abs(abs(((r["brg"] - ri["brg"] + 180) % 360) - 180) - 180))
                if ri["app"] is not None and rj["dep"] is not None:
                    bad = ri["app"] - 1 > rj["dep"]       # allows one turn lane to drop
                    flags += bad
                    R["M8d lanes entering do not exceed lanes receiving on the far side by more than one"].add(bad, (node.x, node.y), f"{ri['app']} in, {rj['dep']} out")
                if ri["dy"] is not None and rj["dy"] is not None and i < info.index(rj):
                    shift = abs(ri["dy"] + rj["dy"])
                    hist["centre line shift across intersection ft"][min(20, int(shift))] += 1
                    bad = shift > 6.0
                    R["M8e centre line lines up across the intersection (6 ft)"].add(bad, (node.x, node.y), f"{shift:.1f} ft")
                if (ri["dy"] is None) != (rj["dy"] is None) and ri["w"] and rj["w"] and min(ri["w"], rj["w"]) >= 36 and i < info.index(rj):
                    flags += 1
                    R["M8f centre line present on both opposite legs or on neither"].add(True, (node.x, node.y))
                elif ri["w"] and rj["w"] and i < info.index(rj):
                    R["M8f centre line present on both opposite legs or on neither"].add(False)
            zone = node.buffer(120)
            for l, k in near(long_tree, longs, node, 120.0):
                if xw_tree is not None and any(not l.intersection(xw[i]).is_empty and 3.0 < l.project(l.intersection(xw[i]).centroid) < l.length - 3.0 for i in xw_tree.query(l)):
                    flags += 1
                if l.length > 30 and l.distance(node) < 8.0:
                    flags += 1
                    N["lines running through an intersection centre"] += 1
            R["M8g intersection is clean (no flag from M8a to M8f, no line through a crosswalk or the intersection centre)"].add(flags > 0, (node.x, node.y), f"{flags} flags")

    ind = {}
    sp = hist.get("spacing between adjacent lane boundaries ft")
    if sp:
        top, n = max(sp.items(), key=lambda kv: kv[1])
        ind["lane boundary spacing"] = {"measured": sum(sp.values()), "most_common_ft": top,
                                         "share_in_that_half_foot_pct": round(100.0 * n / sum(sp.values()), 1),
                                         "reading": "painted lanes vary by street; over 50 percent in one half foot means a template"}
    out = {"config": a.config, "tiles_sampled": len(sample), "counts": dict(N), "indicators": ind,
           "rules": {k: R[k].out() for k in sorted(R)},
           "histograms": {k: dict(sorted(v.items(), key=lambda kv: str(kv[0]))) for k, v in hist.items()}}
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(f"{'rule':<110} tested  failed  rate")
    for k in sorted(R):
        r = R[k].out()
        print(f"{k[:110]:<110} {r['tested']:>6} {r['failed']:>7}  {r['rate_pct']}")
    print(json.dumps(out["counts"]))
    print(json.dumps(out["indicators"]))
    print(json.dumps(out["histograms"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
