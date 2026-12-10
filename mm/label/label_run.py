# Write gated labels for every chip in a decisions file and render a check image (label region raw | labels).
# Args: decisions.json chipdir propsdir labeldir checkdir labeler
import sys, os, json, numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import finalize_g as F
from PIL import Image, ImageDraw, ImageFont
from segment_anything import sam_model_registry, SamPredictor
D, cd, pd, ld, kd, who = json.load(open(sys.argv[1])), *sys.argv[2:7]
os.makedirs(ld, exist_ok=True); os.makedirs(kd, exist_ok=True); pred = None
K = {'XB': (255, 0, 255), 'XL': (255, 0, 160), 'SB': (255, 140, 0)}; Fo = ImageFont.load_default(size=12)
for jid, dec in D.items():
    o = f'{ld}/{jid}.json'
    if os.path.exists(o) and json.load(open(o)).get('dec') == dec: continue
    if dec.get('add') and pred is None: pred = SamPredictor(sam_model_registry['vit_b'](checkpoint='/tmp/sam_vit_b.pth'))
    im = Image.open(f'{cd}/{jid}_2020.jpg').convert('RGB')
    lab = F.finalize(jid, json.load(open(f'{pd}/{jid}_2020.json'))['props'], dec, who, pred, im); lab['dec'] = dec
    json.dump(lab, open(o, 'w'))
    r = im.crop((240, 240, 1040, 1040)); ov = r.copy(); d = ImageDraw.Draw(ov)
    for i, e in enumerate(lab['elements']):
        P = [(x - 240, y - 240) for x, y in e['poly']]; d.line(P + P[:1], fill=K[e['cls']], width=1)
        d.text((e['cx'] - 236, e['cy'] - 246), f"{e['cls']}{i}", fill=(255, 255, 0), font=Fo, stroke_width=2, stroke_fill=(0, 0, 0))
    s = Image.new('RGB', (1608, 800), 'white'); s.paste(r, (0, 0)); s.paste(ov, (808, 0))
    ImageDraw.Draw(s).text((6, 4), f"{jid} labels: {len(lab['elements'])} el, {len(lab['crosswalks'])} xw", fill=(255, 255, 0), font=Fo, stroke_width=2, stroke_fill=(0, 0, 0))
    s.save(f'{kd}/{jid}.jpg', quality=90); print(jid, len(lab['elements']), len(lab['crosswalks']), flush=True)
