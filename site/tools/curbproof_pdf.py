"""11x17 landscape proof PDF for the curb datum review at one site (personal brand, Archivo embedded)."""
import sys, json, numpy as np
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer
from reportlab.lib.pagesizes import landscape
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.utils import ImageReader
Image.MAX_IMAGE_PIXELS = None
site, cellsf, verdf, out = sys.argv[1:5]
F = '/tmp/fonts/'
for n in ['Archivo-Regular', 'Archivo-Bold', 'ArchivoExp-Bold', 'ArchivoExp-XBold']: pdfmetrics.registerFont(TTFont(n, F + n + '.ttf'))
CH, CHA, MAN, GR, SAND = (0.133, 0.133, 0.122), (0.180, 0.337, 0.231), (0.431, 0.169, 0.247), (0.965, 0.945, 0.906), (0.886, 0.796, 0.627)
W, H = 17 * 72, 11 * 72
cells = json.load(open(cellsf)); V = json.load(open(verdf))
D = '/tmp/wf/site/out'; meta = json.load(open(f'{D}/{site}_aerial.json')); Z = meta['z']
TO_LL = Transformer.from_crs(2229, 4326, always_xy=True)
def px(xs, ys):
    lon, lat = TO_LL.transform(xs, ys); lat = np.radians(lat); k = 2 ** Z
    return (np.asarray(lon) + 180) / 360 * k * 256 - meta['px0'], (1 - np.log(np.tan(lat) + 1 / np.cos(lat)) / np.pi) / 2 * k * 256 - meta['py0']
c = canvas.Canvas(out, pagesize=(W, H))
def frame(title, sub, page):
    c.setFillColorRGB(*GR); c.rect(0, 0, W, H, fill=1, stroke=0)
    c.setFillColorRGB(*MAN); c.rect(36, H - 52, 13, 13, fill=1, stroke=0)
    c.setFillColorRGB(*CH); c.setFont('ArchivoExp-XBold', 18); c.drawString(58, H - 52, title.upper())
    c.setFillColorRGB(*CHA); c.setFont('ArchivoExp-Bold', 8.5); c.drawString(58, H - 68, sub.upper())
    c.setStrokeColorRGB(*CH); c.setLineWidth(0.75); c.line(36, H - 78, W - 36, H - 78)
    c.setFillColorRGB(*CH); c.setFont('Archivo-Regular', 8); c.drawString(36, 24, 'ESQUINA STREETS STUDIO  ·  PRE-PILOT CURB DATUM  ·  SITE 1 SUNSET / HOLLYWOOD / HILLHURST / VIRGIL / SUNSET DR'); c.drawRightString(W - 36, 24, f'{page}')
def para(x, y, lines, size=10.5, font='Archivo-Regular', lead=1.35):
    c.setFont(font, size); c.setFillColorRGB(*CH)
    for l in lines:
        if l.startswith('##'): c.setFont('ArchivoExp-Bold', 10); c.setFillColorRGB(*CHA); c.drawString(x, y, l[2:].strip().upper()); c.setFont(font, size); c.setFillColorRGB(*CH); y -= size * 1.8; continue
        c.drawString(x, y, l); y -= size * lead
    return y
# page 1: key map + findings
frame('Curb datum review, site 1', 'BOE curb shifted -4.0 ft E, +2.9 ft N onto LARIAC 2020 aerial (0.2 ft/px)  ·  new output only', 1)
im = Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
xs = [x for x, y in cells]; ys = [y for x, y in cells]; x0, x1, y0, y1 = min(xs) - 70, max(xs) + 70, min(ys) - 70, max(ys) + 70
X0, Y0 = px(x0, y1); X1, Y1 = px(x1, y0); km = im.crop((int(X0), int(Y0), int(X1), int(Y1)))
sc = 1400 / max(km.size); km = km.resize((int(km.width * sc), int(km.height * sc))); d = ImageDraw.Draw(km)
fnt = ImageFont.truetype(F + 'Archivo-Bold.ttf', 22)
col = {'match': (46, 160, 70), 'partial': (230, 170, 0), 'hidden': (200, 40, 40)}
for i, (cx, cy) in enumerate(cells):
    a = px(cx - 60, cy + 60); b = px(cx + 60, cy - 60)
    r = [(float(a[0]) - int(X0)) * sc, (float(a[1]) - int(Y0)) * sc, (float(b[0]) - int(X0)) * sc, (float(b[1]) - int(Y0)) * sc]
    d.rectangle(r, outline=col[V[str(i)][0]], width=4); d.text((r[0] + 6, r[1] + 4), str(i), fill=(255, 255, 255), font=fnt, stroke_width=2, stroke_fill=(0, 0, 0))
kh = H - 130; kw = kh * km.width / km.height
c.drawImage(ImageReader(km), 36, 50, kw, kh)
tx = 36 + kw + 30
y = para(tx, H - 110, ['## What was checked',
 'Every 120 ft cell covering all six approaches, to the next',
 'intersection or at least 300 ft (29 cells), viewed one by one',
 'at 3x. Only the shifted BOE curb is drawn (thin cyan).',
 'Old map layers are not shown anywhere in this set.',
 '',
 '## Hand-read ground truth (60 crops)',
 '60 straightened crops across the curb, 10 ft wide, 0.05 ft',
 'ticks. 37 readable, 23 hidden (cars, shadow, trees, aprons).',
 'Least-squares fit of the 37 reads: remaining shift',
 '-0.1 ft E, -0.2 ft N. The visible curb line sits 0.2 ft on',
 'the sidewalk side of the BOE line on average (sd 0.28 ft).',
 'Largest misfit: Hillhurst north leg, up to 1.0 ft, on',
 'low-confidence reads; the 3x tiles there show no offset.',
 '',
 '## Result by cell',
 f"Curb visible and on the line: {sum(v[0]=='match' for v in V.values())} cells",
 f"Partly hidden (shadow, trees): {sum(v[0]=='partial' for v in V.values())} cells",
 f"Hidden, not confirmable from this image: {sum(v[0]=='hidden' for v in V.values())} cells",
 'No cell shows the line off a visible curb by more than',
 'about half a foot.',
 '',
 '## Not yet proven',
 'Curbs inside building and tree shadow (cells 1, 4, 10, 11,',
 '20). Needs a second image (another year or Street View).',
 'The automatic station checker is not trusted yet: at',
 '0.2 ft/px it locks onto the gutter lip, car edges and',
 'shadow edges (16 of 37 agree with the hand reads).',
 'Markings do not start until these are closed.'])
c.showPage()
# tile pages, 2 per page
ids = list(range(len(cells))); p = 2
for k in range(0, len(ids), 2):
    frame('Curb review tiles', 'aerial 3x, 120 ft cells, shifted BOE curb in cyan, 10 ft bar top left', p)
    for m, i in enumerate(ids[k:k + 2]):
        x = 36 + m * ((W - 72) / 2 + 6); s = min((W - 90) / 2, H - 150)
        c.drawImage(f'/home/user/prepilot/proof/s1_curb_tiles/cell{i:02d}.jpg', x, 70, s, s)
        v = V[str(i)]; c.setFillColorRGB(*[t / 255 for t in col[v[0]]]); c.rect(x, 52, 10, 10, fill=1, stroke=0)
        c.setFillColorRGB(*CH); c.setFont('Archivo-Bold', 9.5); c.drawString(x + 16, 53, f'CELL {i}  ·  {v[0].upper()}'); c.setFont('Archivo-Regular', 9.5); c.drawString(x + 130, 53, v[1])
    c.showPage(); p += 1
# ground-truth sheets
import glob
gs = sorted(glob.glob(f'/home/user/prepilot/gt/{site}_sheet*.png'))
for k in range(0, len(gs), 4):
    frame('Hand-read ground truth crops', 'straightened 20 ft x 10 ft across the curb, road at bottom, red tick = shifted BOE, ticks 0.5 ft', p)
    for m, g in enumerate(gs[k:k + 4]):
        im2 = Image.open(g); hh = (H - 150) / 2 - 6; s = hh * im2.width / im2.height
        x = W / 2 - s - 8 if m % 2 == 0 else W / 2 + 8; yb = H - 96 - (m // 2 + 1) * (hh + 10)
        c.drawImage(g, x, yb, s, hh)
    c.showPage(); p += 1
c.save(); print(p - 1, 'pages')
