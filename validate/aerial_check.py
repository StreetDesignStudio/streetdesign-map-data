#!/usr/bin/env python3
"""Independent aerial comparison of published curb lines and markings against LARIAC6 imagery.

Reads only published PMTiles and public LA County imagery tiles. Screening measure, not a survey:
  V-A1  curb offset: at sample points on straight curb, the strongest image edge within 8 ft along
        the curb normal. Reports the offset from the published line.
  V-A2  claimed centre markings: is a yellow stripe visible under each published double-yellow line.
  V-A3  claimed crosswalks: is white paint visible under each published crosswalk.
Saves overlay crops so a person or a reviewing agent can look at the worst and a random set.

Usage: aerial_check.py --root <gh-pages checkout> --config layers.json --tiles N [--only name --place name:GEOID]
"""
import argparse, io, json, math, os, random, sys, time, urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent))
from sds_validate import Archive, lines_of, find_returns, tile_bounds, lonlat_tile, quant, pct  # noqa: E402
from pyproj import Transformer
from shapely.geometry import Point

FT2LL = Transformer.from_crs(2229, 4326, always_xy=True)
IMG = "https://image.gis.lacounty.gov/image/rest/services/LARIAC6/LARIAC6_2020_Winter_WebMercator_RGB/ImageServer/tile/{z}/{y}/{x}"
Z = 20
_cache = {}


def get_tile(x, y):
    k = (x, y)
    if k in _cache:
        return _cache[k]
    arr = None
    if os.environ.get("SDS_FAKE_IMG"):  # smoke test only
        arr = np.random.default_rng(x * 7 + y).uniform(60, 160, (256, 256, 3)).astype(np.float32)
    for attempt in range(0 if arr is not None else 3):
        try:
            req = urllib.request.Request(IMG.format(z=Z, x=x, y=y), headers={"User-Agent": "sds-validate"})
            arr = np.asarray(Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=40).read())).convert("RGB"), dtype=np.float32)
            break
        except Exception:
            time.sleep(1 + attempt)
    if len(_cache) > 400:
        _cache.clear()
    _cache[k] = arr
    return arr


def px_of(xft, yft):
    lon, lat = FT2LL.transform(xft, yft)
    n = 2 ** Z
    fx = (lon + 180) / 360 * n
    fy = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return fx, fy


def sample(xft, yft):
    """RGB at a state-plane point, nearest pixel. None when imagery is missing."""
    fx, fy = px_of(xft, yft)
    tx, ty = int(fx), int(fy)
    t = get_tile(tx, ty)
    if t is None:
        return None
    return t[min(255, int((fy - ty) * 256)), min(255, int((fx - tx) * 256))]


def profile(pt, normal, tangent, half=8.0, step=0.4, along=(-4, -2, 0, 2, 4)):
    """Mean RGB profile across a line at pt, averaged over several stations along it."""
    offs = np.arange(-half, half + 1e-6, step)
    acc = np.zeros((len(offs), 3), np.float32)
    n = 0
    for s in along:
        base = (pt[0] + tangent[0] * s, pt[1] + tangent[1] * s)
        row = []
        for o in offs:
            v = sample(base[0] + normal[0] * o, base[1] + normal[1] * o)
            if v is None:
                row = None
                break
            row.append(v)
        if row is not None:
            acc += np.asarray(row)
            n += 1
    return (offs, acc / n) if n else (offs, None)


def crop(center, size_ft, lines, path, colors):
    """Aerial crop centred on a point with published linework drawn on it."""
    s = 4  # pixels per ft
    w = int(size_ft * s)
    img = Image.new("RGB", (w, w))
    pix = img.load()
    for i in range(0, w, 2):
        for j in range(0, w, 2):
            v = sample(center[0] + (i - w / 2) / s, center[1] - (j - w / 2) / s)
            c = tuple(int(q) for q in v) if v is not None else (60, 0, 60)
            for a in (0, 1):
                for b in (0, 1):
                    if i + a < w and j + b < w:
                        pix[i + a, j + b] = c
    d = ImageDraw.Draw(img)
    for ln, kind in lines:
        pts = [((x - center[0]) * s + w / 2, (center[1] - y) * s + w / 2) for x, y in ln.coords]
        d.line(pts, fill=colors.get(kind, (255, 0, 255)), width=1)
    img.save(path)


def shift_report(shift):
    """Signed shift of the published curb against the image edge, split by street direction and by tile."""
    def med(v):
        return round(float(np.median(v)), 2) if len(v) else None
    ns = [e for e, _, _, is_ns in shift if is_ns]
    ew = [n for _, n, _, is_ns in shift if not is_ns]
    tiles = {}
    for e, n, t, is_ns in shift:
        tiles.setdefault(t, {"ns": [], "ew": []})["ns" if is_ns else "ew"].append(e if is_ns else n)
    return {
        "north_south_streets": {"runs": len(ns), "east_ft_median": med(ns),
                                "east_ft_quartiles": [round(float(q), 2) for q in np.quantile(ns, [0.25, 0.75])] if ns else None,
                                "east_2ft_or_more_pct": pct(sum(v >= 2.0 for v in ns), len(ns)),
                                "west_2ft_or_more_pct": pct(sum(v <= -2.0 for v in ns), len(ns))},
        "east_west_streets": {"runs": len(ew), "north_ft_median": med(ew),
                              "north_ft_quartiles": [round(float(q), 2) for q in np.quantile(ew, [0.25, 0.75])] if ew else None,
                              "north_2ft_or_more_pct": pct(sum(v >= 2.0 for v in ew), len(ew)),
                              "south_2ft_or_more_pct": pct(sum(v <= -2.0 for v in ew), len(ew))},
        "per_tile": [{"tile": t, "ns_runs": len(v["ns"]), "east_ft_median": med(v["ns"]),
                      "ew_runs": len(v["ew"]), "north_ft_median": med(v["ew"])} for t, v in sorted(tiles.items())],
        "reading": "a datum or registration error shows as the same signed shift on every tile; random error centres on zero. "
                   "Edges within 7 ft are searched, so a shift near 7 ft is a floor, not a value",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--tiles", type=int, default=25)
    ap.add_argument("--seed", type=int, default=20261207)
    ap.add_argument("--sites", default=None)
    ap.add_argument("--out", default="aerial_report.json")
    ap.add_argument("--crops", default="crops")
    ap.add_argument("--ncrops", type=int, default=24)
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text())
    root = Path(a.root)
    curb = Archive(root / cfg["layers"][cfg["curb"]]["file"])
    mk = Archive(root / cfg["layers"][cfg["markings"]]["file"]) if cfg.get("markings") and (root / cfg["layers"][cfg["markings"]]["file"]).exists() else None
    dz = curb.maxz - 16
    pool = sorted({(x >> dz, y >> dz) for _, x, y in curb.tile_ids()})
    rnd = random.Random(a.seed)
    tiles = rnd.sample(pool, min(a.tiles, len(pool)))
    names = {}
    if a.sites:
        for s in json.loads(Path(a.sites).read_text()):
            t = lonlat_tile(s["lon"], s["lat"], 16)
            names[t] = s["name"]
            if t not in tiles:
                tiles.append(t)
    Path(a.crops).mkdir(parents=True, exist_ok=True)

    offs_abs, signed, no_edge, no_img = [], [], 0, 0
    shift = []
    dy_seen = dy_tot = xw_seen = xw_tot = 0
    recs, dy_recs, xw_recs = [], [], []
    ctl = {"dy_tot": 0, "dy_seen": 0, "xw_tot": 0, "xw_seen": 0}
    for (tx, ty) in tiles:
        cl = [(ln, p) for g, p, _ in curb.features_at(tx, ty) for ln in lines_of(g) if ln.length > 40]
        ml = mk.features_at(tx, ty) if mk else []
        tname = names.get((tx, ty), f"16/{tx}/{ty}")
        # ---- V-A1 curb offset per straight run: stations every 10 ft, median and spread per run
        nruns = 0
        for ln, p in cl:
            if nruns >= 14:
                break
            co = list(ln.coords)
            rets = [ln.project(Point(co[(i + j) // 2])) for i, j, _ in find_returns(co)]
            st, run = 30.0, []
            while st < ln.length - 30 and len(run) < 14:
                if all(abs(st - r) > 25 for r in rets):
                    p0, p1 = ln.interpolate(st - 3), ln.interpolate(st + 3)
                    L = math.hypot(p1.x - p0.x, p1.y - p0.y)
                    if L > 1:
                        tan = ((p1.x - p0.x) / L, (p1.y - p0.y) / L)
                        nor = (-tan[1], tan[0])
                        c = ln.interpolate(st)
                        offs, prof = profile((c.x, c.y), nor, tan, half=8.0, along=(-3, -1.5, 0, 1.5, 3))
                        if prof is None:
                            no_img += 1
                        else:
                            d = np.linalg.norm(np.gradient(prof, axis=0), axis=1)  # colour change per step
                            d[:2] = d[-2:] = 0
                            pk = int(d.argmax())
                            if d[pk] >= 6.0:
                                run.append((float(offs[pk]), (c.x, c.y), nor))
                st += 10.0
            if len(run) >= 5:
                nruns += 1
                o = np.asarray([r[0] for r in run])
                med = float(np.median(o))
                iqr = float(np.quantile(o, 0.75) - np.quantile(o, 0.25))
                mid = run[len(run) // 2][1]
                if iqr <= 1.5:
                    offs_abs.append(abs(med))
                    signed.append(med)
                    nx, ny = run[len(run) // 2][2]
                    # published line minus image edge, as a compass vector (grid east, grid north)
                    shift.append((-med * nx, -med * ny, tname, abs(nx) > abs(ny)))   # last item: street runs north-south
                    recs.append((abs(med), tname, mid))
                else:
                    no_edge += 1
        # ---- V-A2 published centre lines: yellow stripe visible. Control: same line shifted 9 ft sideways.
        def yellow_hits(ln, shift):
            hits = tot = 0
            for f in (0.2, 0.35, 0.5, 0.65, 0.8):
                c = ln.interpolate(f, normalized=True)
                p0, p1 = ln.interpolate(max(0, f - 0.05), normalized=True), ln.interpolate(min(1, f + 0.05), normalized=True)
                L = math.hypot(p1.x - p0.x, p1.y - p0.y)
                if L < 0.5:
                    continue
                tan = ((p1.x - p0.x) / L, (p1.y - p0.y) / L)
                nor = (-tan[1], tan[0])
                offs, prof = profile((c.x + nor[0] * shift, c.y + nor[1] * shift), nor, tan, half=6.0, along=(-2, 0, 2))
                if prof is None:
                    continue
                tot += 1
                yel = prof[:, 0] + prof[:, 1] - 2 * prof[:, 2]
                near, far = np.abs(offs) <= 2.4, np.abs(offs) >= 3.6
                if yel[near].max() - np.median(yel[far]) > 14:
                    hits += 1
            return hits, tot

        def white_share(poly, dx=0.0, dy=0.0):
            minx, miny, maxx, maxy = poly.bounds
            vals, ring = [], []
            for xx in np.arange(minx - 8, maxx + 8, 1.2):
                for yy in np.arange(miny - 8, maxy + 8, 1.2):
                    pt = Point(xx, yy)
                    inside = poly.contains(pt)
                    if not inside and poly.distance(pt) < 3:
                        continue
                    v = sample(xx + dx, yy + dy)
                    if v is None:
                        continue
                    (vals if inside else ring).append(float(v.mean()))
            if len(vals) < 20 or len(ring) < 20:
                return None
            return float((np.asarray(vals) > np.median(ring) + 40).mean())

        nd = nx = 0
        for g, p, _ in ml:
            kind = str(p.get("kind", ""))
            mid = g.centroid
            if kind == "double_yellow" and nd < 40:
                for ln in lines_of(g)[:2]:
                    if ln.length < 40:
                        continue
                    h, t = yellow_hits(ln, 0.0)
                    hc, tc = yellow_hits(ln, 9.0)
                    if t >= 3:
                        nd += 1
                        dy_tot += 1
                        ok = h >= 0.6 * t
                        dy_seen += ok
                        if tc >= 3:
                            ctl["dy_tot"] += 1
                            ctl["dy_seen"] += hc >= 0.6 * tc
                        if not ok:
                            m2 = ln.interpolate(0.5, normalized=True)
                            dy_recs.append((tname, (m2.x, m2.y), str(p.get("provenance", ""))))
            elif kind == "crosswalk" and nx < 25:
                hull = g.convex_hull.buffer(1.0)
                if hull.area < 60 or hull.area > 9000:
                    continue
                w = white_share(hull)
                wc = white_share(hull, 35.0, 35.0)
                if w is None:
                    continue
                nx += 1
                xw_tot += 1
                ok = w >= 0.06
                xw_seen += ok
                if wc is not None:
                    ctl["xw_tot"] += 1
                    ctl["xw_seen"] += wc >= 0.06
                if not ok:
                    xw_recs.append((tname, (mid.x, mid.y), str(p.get("provenance", ""))))

    # ---- crops: worst curb offsets, a random set, and unseen markings
    colors = {"curb": (0, 255, 255), "double_yellow": (255, 160, 0), "crosswalk": (255, 0, 255), "other": (0, 255, 0)}

    def linework(center, half=70):
        tx, ty = lonlat_tile(*FT2LL.transform(*center), 16)
        out = []
        for g, p, _ in curb.features_at(tx, ty):
            out += [(ln, "curb") for ln in lines_of(g)]
        if mk:
            for g, p, _ in mk.features_at(tx, ty):
                k = str(p.get("kind", ""))
                if g.geom_type != "Point" and not k.endswith(("_dim", "_lbl")):
                    out += [(ln, k if k in colors else "other") for ln in lines_of(g)]
        return out

    recs.sort(reverse=True)
    picks = [("worst_curb", r[1], r[2], f"{r[0]:.1f}ft") for r in recs[: a.ncrops // 3]]
    picks += [("random_curb", r[1], r[2], f"{r[0]:.1f}ft") for r in rnd.sample(recs, min(a.ncrops // 3, len(recs)))]
    picks += [("dy_not_seen", r[0], r[1], r[2][:30]) for r in rnd.sample(dy_recs, min(a.ncrops // 6, len(dy_recs)))]
    picks += [("xw_not_seen", r[0], r[1], r[2][:30]) for r in rnd.sample(xw_recs, min(a.ncrops // 6, len(xw_recs)))]
    index = []
    for i, (tag, tname, center, note) in enumerate(picks):
        fn = f"{i:02d}_{tag}.png"
        try:
            crop(center, 140, linework(center), str(Path(a.crops) / fn), colors)
            lon, lat = FT2LL.transform(*center)
            index.append({"file": fn, "tag": tag, "tile": tname, "lon": round(lon, 6), "lat": round(lat, 6), "note": note})
        except Exception as ex:
            index.append({"file": fn, "error": repr(ex)})
        R = {"imagery": "LARIAC6 2020 winter, web mercator zoom 20 (about 0.4 ft per pixel)", "tiles": len(tiles),
         "V-A1 curb offset from strongest image edge": {
             "straight_runs_measured": len(offs_abs), "runs_with_unstable_edge_not_scored": no_edge, "stations_without_imagery": no_img,
             "abs_offset_ft": quant(offs_abs), "signed_offset_ft_median": round(float(np.median(signed)), 2) if signed else None,
             "over_1ft_pct": pct(sum(o > 1.0 for o in offs_abs), len(offs_abs)), "over_2ft_pct": pct(sum(o > 2.0 for o in offs_abs), len(offs_abs)),
             "method": "per straight run, median over 5 to 14 stations of the strongest colour edge within 6 ft of the published line. Runs whose stations disagree by more than 1.5 ft (IQR) are not scored",
             "caution": "screening only. The edge can be the gutter lip or a shadow line. Confirm on the crops"},
         "V-A1b curb shift by compass direction (published line minus image edge)": shift_report(shift),
         "V-A2 published double-yellow lines with a yellow stripe visible": {"lines": dy_tot, "visible_pct": pct(dy_seen, dy_tot),
             "control_same_lines_shifted_9ft_visible_pct": pct(ctl["dy_seen"], ctl["dy_tot"]), "note": "the control is the detector false-positive rate"},
         "V-A3 published crosswalks with white paint visible": {"crosswalks": xw_tot, "visible_pct": pct(xw_seen, xw_tot),
             "control_same_shape_shifted_50ft_visible_pct": pct(ctl["xw_seen"], ctl["xw_tot"])},
         "crops": index}
    Path(a.out).write_text(json.dumps(R, indent=1))
    print(json.dumps(R, indent=1))


if __name__ == "__main__":
    main()
