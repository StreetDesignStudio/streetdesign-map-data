# Proposals with current rules for a shard of chips. Args: chipdir ways.json outdir shard nshards [only] (only: chips listed in ways.json)
import sys, os, json, glob, torch
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import propose, autoclass, fill
from PIL import Image
from segment_anything import sam_model_registry, SamPredictor
cd, wf, od, k, n = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
torch.set_num_threads(4); WAYS = json.load(open(wf)); os.makedirs(od, exist_ok=True)
p = SamPredictor(sam_model_registry['vit_b'](checkpoint='/tmp/sam_vit_b.pth'))
FS = [f for f in sorted(glob.glob(f'{cd}/*_2020.jpg')) if len(sys.argv) <= 6 or os.path.basename(f).split('_')[0] in WAYS]
for i, f in enumerate(FS):
    if i % n != k: continue
    jid = os.path.basename(f).split('_')[0]; o = f'{od}/{jid}_2020.json'
    if os.path.exists(o): continue
    im = Image.open(f).convert('RGB'); W = WAYS.get(jid, [])
    P = fill.fill(autoclass.classify(propose.propose(im, p, W), W), im)
    json.dump({'id': jid, 'ways': W, 'props': P}, open(o, 'w'), default=list); print(i, jid, len(P), flush=True)
