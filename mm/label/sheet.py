# Review sheets: chip quadrant raw | overlay at full resolution (1 chip px = 1 sheet px, then x1.5). Args: chip.jpg props.json outprefix
import json, sys, numpy as np
from PIL import Image, ImageDraw, ImageFont
F = ImageFont.load_default(size=13)
K = {'XB': (255, 0, 255), 'XL': (255, 0, 160), 'SB': (255, 140, 0), 'LL': (0, 220, 255), 'LD': (0, 255, 120), 'NEG': (120, 120, 120)}
C = {'bar_or_stop': (255, 0, 255), 'line': (0, 220, 255), 'dash': (0, 255, 120), 'other': (255, 170, 0)}
def sheets(img, props, pre, q=640, up=1.5):
    W, H = img.size; files = []
    for qi, (x0, y0) in enumerate([(0, 0), (W - q, 0), (0, H - q), (W - q, H - q)]):
        raw = img.crop((x0, y0, x0 + q, y0 + q)); ov = raw.copy(); d = ImageDraw.Draw(ov)
        for e in props:
            if e['guess'] == 'other' or (e.get('cls') == 'NEG' and e['guess'] == 'dash'): continue
            if not (x0 - 20 <= e['cx'] <= x0 + q + 20 and y0 - 20 <= e['cy'] <= y0 + q + 20): continue
            P = e.get('sam_poly') or e['poly']; P = [(x - x0, y - y0) for x, y in P]
            if e.get('inferred'):
                d.line(P + P[:1], fill=(255, 255, 0), width=1); d.text((e['cx'] - x0 + 3, e['cy'] - y0 - 6), f"{e['k']}:{int(100 * e['p'])}%", fill=(255, 255, 0), font=F, stroke_width=2, stroke_fill=(0, 0, 0)); continue
            d.line(P + P[:1], fill=(255, 40, 40) if e.get('conflict') else K[e['cls']] if 'cls' in e else C[e['guess']], width=2 if e.get('conflict') else 1)
            d.text((e['cx'] - x0 + 3, e['cy'] - y0 - 6), str(e['k']) + (e.get('cls', '')[:2].lower() if e.get('cls') not in (None, 'NEG') else ''), fill=(255, 255, 0), font=F, stroke_width=2, stroke_fill=(0, 0, 0))
        s = Image.new('RGB', (2 * q + 8, q), 'white'); s.paste(raw, (0, 0)); s.paste(ov, (q + 8, 0))
        s = s.resize((int(s.width * up), int(s.height * up)), Image.LANCZOS)
        ImageDraw.Draw(s).text((6, 4), f'{pre.split("/")[-1]} q{qi} x0={x0} y0={y0} px (0.25 ft/px)', fill=(255, 255, 0), font=F, stroke_width=2, stroke_fill=(0, 0, 0))
        f = f'{pre}_q{qi}.jpg'; s.save(f, quality=90); files.append(f)
    return files
if __name__ == '__main__':
    sheets(Image.open(sys.argv[1]).convert('RGB'), json.load(open(sys.argv[2])), sys.argv[3])
