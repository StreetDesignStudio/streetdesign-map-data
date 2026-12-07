#!/usr/bin/env python3
"""Independent check of a basemap DXF export (V-D). Usage: dxf_check.py file.dxf [--curb-layer-regex CURB]

Reports, never fixes: entity types per layer, whether curb returns are ARC entities or bulge arcs,
vertex counts, text style and height (ROMANS 3.25 rule), drawing units, extents in EPSG:2229 range.
"""
import collections, json, re, sys
import ezdxf

path = sys.argv[1]
curb_re = re.compile(sys.argv[3] if len(sys.argv) > 3 else r"CURB", re.I)
doc = ezdxf.readfile(path)
msp = doc.modelspace()
by_layer = collections.defaultdict(collections.Counter)
texts, curb = [], collections.Counter()
xs, ys = [], []
for e in msp:
    t = e.dxftype()
    by_layer[e.dxf.layer][t] += 1
    if t in ("TEXT", "MTEXT"):
        style = e.dxf.get("style", "Standard")
        font = doc.styles.get(style).dxf.get("font", "") if style in doc.styles else ""
        h = e.dxf.get("height", None) if t == "TEXT" else e.dxf.get("char_height", None)
        texts.append((style, font.lower(), round(h, 3) if h else None))
    if curb_re.search(e.dxf.layer):
        if t == "ARC":
            curb["arc_entities"] += 1
        elif t == "LINE":
            curb["line_entities"] += 1
            xs += [e.dxf.start.x, e.dxf.end.x]; ys += [e.dxf.start.y, e.dxf.end.y]
        elif t == "LWPOLYLINE":
            pts = list(e.get_points("xyb"))
            curb["lwpolylines"] += 1
            curb["lwpolyline_vertices"] += len(pts)
            curb["bulge_arc_segments"] += sum(1 for p in pts if abs(p[2]) > 1e-9)
            segs = [((pts[i][0]-pts[i+1][0])**2 + (pts[i][1]-pts[i+1][1])**2) ** 0.5 for i in range(len(pts)-1)]
            curb["straight_segments_under_3ft"] += sum(1 for s, p in zip(segs, pts) if s < 3 and abs(p[2]) < 1e-9)
            xs += [p[0] for p in pts]; ys += [p[1] for p in pts]
        elif t in ("POLYLINE", "SPLINE"):
            curb[t.lower() + "_entities_not_allowed"] += 1
tc = collections.Counter(texts)
romans = sum(c for (s, f, h), c in tc.items() if "romans" in f or "romans" in s.lower())
h325 = sum(c for (s, f, h), c in tc.items() if h is not None and abs(h - 3.25) < 1e-6)
R = {
    "file": path, "insunits": doc.header.get("$INSUNITS"), "insunits_pass_feet": doc.header.get("$INSUNITS") == 2,
    "layers": {k: dict(v) for k, v in sorted(by_layer.items())},
    "curb": dict(curb),
    "curb_pass_rules": {"has_true_arcs": (curb["arc_entities"] + curb["bulge_arc_segments"]) > 0,
                        "no_chord_chains": curb["straight_segments_under_3ft"] == 0,
                        "no_heavy_polylines_or_splines": not any(k.endswith("not_allowed") for k in curb)},
    "text": {"total": len(texts), "romans_pct": round(100 * romans / len(texts), 1) if texts else None,
             "height_3.25_pct": round(100 * h325 / len(texts), 1) if texts else None,
             "styles_fonts_heights": [(list(k), c) for k, c in tc.most_common(8)]},
    "extent_ft": [min(xs), min(ys), max(xs), max(ys)] if xs else None,
    "extent_in_la_county_state_plane": bool(xs) and 6.2e6 < min(xs) and max(xs) < 6.8e6 and 1.5e6 < min(ys) and max(ys) < 2.2e6,
}
print(json.dumps(R, indent=1, default=lambda o: bool(o) if "bool" in type(o).__name__ else float(o)))
