"""Segment Anything (ViT-B, Meta, public weights) as the paint shape reader.
Prompted with points along each candidate bar / stop bar; returns mask polygons in EPSG:2229 ft."""
import numpy as np, cv2, torch, shapely
from shapely.geometry import Polygon
from segment_anything import sam_model_registry, SamPredictor

class SamReader:
    def __init__(self, aer, ckpt, threads=4):
        torch.set_num_threads(threads)
        self.aer = aer; self.pred = SamPredictor(sam_model_registry['vit_b'](checkpoint=ckpt)); self.key = None
        self.img = np.clip(aer.A, 0, 255).astype(np.uint8)
    def set_region(self, poly):
        x0_, y0_, x1_, y1_ = poly.bounds
        X, Y = self.aer.px(np.array([x0_, x1_, x0_, x1_]), np.array([y0_, y0_, y1_, y1_]))
        H, W = self.img.shape[:2]
        x0 = int(max(0, X.min() - 4)); x1 = int(min(W, X.max() + 4)); y0 = int(max(0, Y.min() - 4)); y1 = int(min(H, Y.max() + 4))
        key = (x0, y0, x1, y1)
        if key != self.key:
            self.pred.set_image(self.img[y0:y1, x0:x1]); self.key = key
        self.x0, self.y0 = x0, y0
        # local affine map px -> ft from the Jacobian at the region centre
        cx, cy = (x0_ + x1_) / 2, (y0_ + y1_) / 2
        a, b = self.aer.px(np.array([cx, cx + 10, cx]), np.array([cy, cy, cy + 10]))
        J = np.array([[a[1] - a[0], a[2] - a[0]], [b[1] - b[0], b[2] - b[0]]]) / 10.0
        self.Ji = np.linalg.inv(J); self.c_px = np.array([a[0], b[0]]); self.c_xy = np.array([cx, cy])
    def to_xy(self, pts_px):
        return (self.Ji @ (np.asarray(pts_px, float) - self.c_px).T).T + self.c_xy
    def masks(self, pts_xy, neg_xy=()):
        X, Y = self.aer.px(np.array([p[0] for p in pts_xy]), np.array([p[1] for p in pts_xy]))
        pc = np.stack([X - self.x0, Y - self.y0], 1); lab = np.ones(len(pc))
        if len(neg_xy):
            Xn, Yn = self.aer.px(np.array([p[0] for p in neg_xy]), np.array([p[1] for p in neg_xy]))
            pc = np.r_[pc, np.stack([Xn - self.x0, Yn - self.y0], 1)]; lab = np.r_[lab, np.zeros(len(neg_xy))]
        ms, sc, _ = self.pred.predict(point_coords=pc, point_labels=lab, multimask_output=True)
        out = []
        for k in np.argsort(-sc):
            cs, _ = cv2.findContours(ms[k].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not cs: continue
            c = max(cs, key=cv2.contourArea)
            if cv2.contourArea(c) < 8: continue
            xy = self.to_xy(c[:, 0, :] + [self.x0, self.y0])
            try:
                g = Polygon(xy).buffer(0)
            except Exception:
                continue
            if g.is_empty: continue
            if g.geom_type != 'Polygon': g = max(g.geoms, key=lambda q: q.area)
            out.append((float(sc[k]), g))
        return out

def rect_dims(g, t):
    """Length along t, width across, centre (s, o offsets need frame) from the min rotated rectangle; returns (L, w, angle_off_deg)."""
    rr = np.array(g.minimum_rotated_rectangle.exterior.coords)[:4]
    e1 = rr[1] - rr[0]; e2 = rr[2] - rr[1]; l1, l2 = np.linalg.norm(e1), np.linalg.norm(e2)
    d = e1 / l1 if l1 >= l2 else e2 / l2; L, w = max(l1, l2), min(l1, l2)
    ang = float(np.degrees(np.arccos(min(1.0, abs(d @ t)))))
    return L, w, ang
