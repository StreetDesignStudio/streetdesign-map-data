#!/usr/bin/env python3
"""Visual review sheets: one image per intersection for people and reviewing agents.

Three panels, same extent and scale: (A) LARIAC6 aerial alone, (B) the aerial with every published
line drawn on it, (C) the published linework alone. Reads only published PMTiles and public imagery.

Usage: review_sheets.py --root <gh-pages checkout> --config layers.json --sites sites.json
                        [--random N] [--size 280] --out dir
"""
import argparse, json, math, random, sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).parent))
from sds_validate import Archive, lonlat_tile, TO_FT  # noqa: E402
from aerial_check import get_tile, px_of, FT2LL  # noqa: E402
from marking_rules import parts  # noqa: E402
from shapely.geometry import Point

COL = {"curb": (0, 230, 255), "double_yellow": (255, 210, 0), "lane_line": (255, 255, 255), "limit_line": (255, 60, 60),
       "crosswalk": (255, 0, 255), "crosswalk_std": (255, 0, 255), "mutcd_arrow": (255, 140, 0), "bikeway": (0, 255, 90),
       "bus_lane": (255, 0, 0), "ramp": (80, 140, 255), "red_curb": (200, 0, 0), "driveway": (190, 120, 60),
       "back_sidewalk": (150, 150, 150), "slow_street": (0, 200, 200)}
WIDTH = {"bus_lane": 3, "limit_line": 2, "red_curb": 2}
INK = {"lane_line": (90, 90, 90)}       # colour on the white panel where white would vanish


def aerial(center, size_ft, s):
    w = int(size_ft * s)
    cx, cy = center
    corners = [px_of(cx - size_ft / 2, cy + size_ft / 2), px_of(cx + size_ft / 2, cy + size_ft / 2), px_of(cx - size_ft / 2, cy - size_ft / 2)]
    (x0, y0), (x1, y1), (x2, y2) = corners
    u = np.linspace(0, 1, w)
    gx = x0 + np.outer(np.ones(w), u) * (x1 - x0) + np.outer(u, np.ones(w)) * (x2 - x0)
    gy = y0 + np.outer(np.ones(w), u) * (y1 - y0) + np.outer(u, np.ones(w)) * (y2 - y0)
    tx0, ty0 = int(gx.min()), int(gy.min())
    tx1, ty1 = int(gx.max()), int(gy.max())
    mosaic = np.full(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256, 3), (60, 0, 60), np.float32)
    missing = 0
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            t = get_tile(tx, ty)
            if t is None:
                missing += 1
                continue
            mosaic[(ty - ty0) * 256:(ty - ty0 + 1) * 256, (tx - tx0) * 256:(tx - tx0 + 1) * 256] = t
    px = np.clip(((gx - tx0) * 256).astype(int), 0, mosaic.shape[1] - 1)
    py = np.clip(((gy - ty0) * 256).astype(int), 0, mosaic.shape[0] - 1)
    return Image.fromarray(mosaic[py, px].astype(np.uint8)), missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--sites", default=None)
    ap.add_argument("--random", type=int, default=20)
    ap.add_argument("--size", type=float, default=280.0)
    ap.add_argument("--seed", type=int, default=20261208)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text())
    arch = {k: Archive(Path(a.root) / v["file"]) for k, v in cfg["layers"].items() if (Path(a.root) / v["file"]).exists()}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mk = arch[cfg["markings"]]
    picks = []
    if a.sites:
        for s in json.loads(Path(a.sites).read_text()):
            picks.append((s["name"], TO_FT.transform(s["lon"], s["lat"])))
    ids = sorted({(x >> (mk.maxz - 16), y >> (mk.maxz - 16)) for _, x, y in mk.tile_ids()})
    rnd = random.Random(a.seed)
    tries, want = 0, len(picks) + a.random
    while len(picks) < want and tries < a.random * 200:
        tries += 1
        tx, ty = rnd.choice(ids)
        # Intersections are found from painted crossings (stop bars or crosswalks), so a
        # layer that misses stop bars still yields a random sample of intersections.
        lim = [g for g, p, _ in mk.features_at(tx, ty) if p.get("kind") in ("limit_line", "crosswalk")]
        if len(lim) < 3:
            continue
        g = rnd.choice(lim)
        near = [h for h in lim if h.distance(g) < 120]
        if len(near) < 3:
            continue
        cx = sum(h.centroid.x for h in near) / len(near)
        cy = sum(h.centroid.y for h in near) / len(near)
        if any(math.hypot(cx - q[0], cy - q[1]) < 300 for _, q in picks):
            continue
        picks.append((f"random 16/{tx}/{ty}", (cx, cy)))
    s = 2.5
    w = int(a.size * s)
    index = []
    for n, (name, center) in enumerate(picks):
        lon, lat = FT2LL.transform(*center)
        tx, ty = lonlat_tile(lon, lat, 16)
        lines, labels = [], []
        seen_tiles = {(tx + dx, ty + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        here = Point(center)

        def near_center(g):
            return g.distance(here) < a.size
        for (qx, qy) in seen_tiles:
            for key, kind in ((cfg["curb"], "curb"), (cfg.get("ramps"), "ramp"), ("red_curb", "red_curb"), (cfg.get("driveways"), "driveway"), (cfg.get("back_sidewalk"), "back_sidewalk")):
                if key in arch:
                    for g, p, _ in arch[key].features_at(qx, qy):
                        if near_center(g):
                            lines += [(ln, kind) for ln in parts(g)]
            for g, p, _ in mk.features_at(qx, qy):
                k = str(p.get("kind", ""))
                if not near_center(g):
                    continue
                if g.geom_type == "Point":
                    if k == "pavement_legend":
                        labels.append((g, str(p.get("label", ""))))
                    continue
                if k.endswith(("_dim", "_lbl")):
                    continue
                lines += [(ln, k) for ln in parts(g)]
        img_a, missing = aerial(center, a.size, s)
        img_b = img_a.copy()
        img_c = Image.new("RGB", (w, w), (255, 255, 255))
        for img, white in ((img_b, False), (img_c, True)):
            d = ImageDraw.Draw(img)
            for ln, kind in lines:
                pts = [((x - center[0]) * s + w / 2, (center[1] - y) * s + w / 2) for x, y in ln.coords]
                col = COL.get(kind, (0, 255, 0))
                if white:
                    col = INK.get(kind, tuple(int(c * 0.75) for c in col))
                d.line(pts, fill=col, width=WIDTH.get(kind, 1))
            for g, text in labels:
                d.text(((g.x - center[0]) * s + w / 2, (center[1] - g.y) * s + w / 2), text, fill=(255, 140, 0) if not white else (160, 80, 0))
        sheet = Image.new("RGB", (w * 3 + 20, w + 46), (255, 255, 255))
        for i, im in enumerate((img_a, img_b, img_c)):
            sheet.paste(im, (i * (w + 10), 0))
        d = ImageDraw.Draw(sheet)
        d.text((4, w + 4), f"{n:02d}  {name}  {lat:.6f},{lon:.6f}  {a.size:.0f} ft square, north up.  A aerial (LARIAC6 2020)   B aerial + published lines   C published lines", fill=(0, 0, 0))
        legend = "curb cyan | centre line yellow | lane line white (grey in C) | stop bar red | crosswalk magenta | arrow orange | ramp blue | red curb dark red | driveway brown | bus lane thick red | bikeway green | back of walk grey"
        d.text((4, w + 24), legend, fill=(0, 0, 0))
        fn = f"{n:02d}_{'site' if not name.startswith('random') else 'random'}.png"
        sheet.save(out / fn)
        index.append({"file": fn, "name": name, "lon": round(lon, 6), "lat": round(lat, 6), "imagery_tiles_missing": missing,
                      "lines": len(lines), "legends": len(labels)})
        print(fn, name, "lines", len(lines), "missing tiles", missing, flush=True)
    (out / "index.json").write_text(json.dumps(index, indent=1))


if __name__ == "__main__":
    main()
