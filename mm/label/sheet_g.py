# Gated-class review sheet for the label region (centre 800 px = 200 ft of the chip): raw | overlay at 1:1 (full resolution). Args: chip.jpg props.json outprefix
import json, sys
from PIL import Image, ImageDraw, ImageFont
F = ImageFont.load_default(size=12)
K = {'XB': (255, 0, 255), 'XL': (255, 0, 160), 'SB': (255, 140, 0), 'LL': (0, 220, 255), 'LD': (0, 255, 120)}
G = ('XB', 'XL', 'SB')
def draw(d, e, x0, y0, s, lab=True):
    P = [((x - x0) * s, (y - y0) * s) for x, y in (e.get('sam_poly') or e['poly'])]
    d.line(P + P[:1], fill=K[e['cls']], width=2)
    if lab: d.text(((e['cx'] - x0) * s + 4, (e['cy'] - y0) * s - 7), str(e['k']), fill=(255, 255, 0), font=F, stroke_width=2, stroke_fill=(0, 0, 0))
def sheets(img, props, pre, t=800):
    W, H = img.size; x0 = y0 = (W - t) // 2
    E = [e for e in props if e.get('cls') in G and not e.get('inferred')]
    L = [e for e in props if e.get('cls') in ('LL', 'LD') and not e.get('inferred')]
    raw = img.crop((x0, y0, x0 + t, y0 + t)); ov = raw.copy(); d = ImageDraw.Draw(ov)
    for e in L + E:
        if x0 - 30 <= e['cx'] <= x0 + t + 30 and y0 - 30 <= e['cy'] <= y0 + t + 30: draw(d, e, x0, y0, 1, e in E)
    s = Image.new('RGB', (2 * t + 8, t), 'white'); s.paste(raw, (0, 0)); s.paste(ov, (t + 8, 0))
    ImageDraw.Draw(s).text((6, 4), f'{pre.split("/")[-1]} label region x0={x0} y0={y0} 0.25 ft/px', fill=(255, 255, 0), font=F, stroke_width=2, stroke_fill=(0, 0, 0))
    f = f'{pre}_g.jpg'; s.save(f, quality=92); return f
if __name__ == '__main__':
    print(sheets(Image.open(sys.argv[1]).convert('RGB'), json.load(open(sys.argv[2]))['props'], sys.argv[3]))
