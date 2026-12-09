"""Curb face reader shared by the checker and the calibration test. Profile across the curb (3 ft along, -2..+2 ft across,
0.05 ft step) on the aerial grey. The curb face shows as a thin line (shadowed face dark, lit face bright) 0.2-0.4 ft wide.
Line score = |v(o) - mean(v(o-0.4), v(o+0.4))|. Read = strongest line in [-1.2, +1.2]; gutter lip (a step, ~1.5 ft roadside) scores low."""
import numpy as np
from scipy import ndimage
OFF = np.arange(-2.0, 2.0001, 0.05); AL = np.arange(-1.5, 1.5001, 0.25)
def read(G, px, p, t, n):
    P = p[None, None, :] + OFF[:, None, None] * n + AL[None, :, None] * t
    X, Y = px(P[..., 0].ravel(), P[..., 1].ravel())
    V = ndimage.map_coordinates(G, [Y, X], order=1).reshape(len(OFF), len(AL))
    v = np.median(V, 1); sd_al = float(np.median(V.std(1)))
    k = 8   # 0.4 ft
    sc = np.zeros_like(v); sc[k:-k] = np.abs(v[k:-k] - 0.5 * (v[:-2 * k] + v[2 * k:]))
    win = (OFF >= -1.2) & (OFF <= 1.2); i = np.argmax(np.where(win, sc, -1))
    # contrast/noise: line score vs along-curb variability
    return float(OFF[i]), float(sc[i]), sd_al, float(v[i] - 0.5 * (v[i - k] + v[i + k]))
