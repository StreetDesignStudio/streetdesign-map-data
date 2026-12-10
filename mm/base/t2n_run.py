# Baseline: Tile2Net (BSD-3, satellite_2021 weights, HRNet-OCR mscale) crosswalk class on chips, zero-shot.
# Chips (0.25 ft/px) are resampled to Tile2Net's z19 scale (0.81 ft/px at LA). Args: chipdir outdir [ids.txt]
# Needs PYTHONPATH with a tile2net source tree (tileseg only) T2N_W = satellite_2021.pth, T2N_IMNET = hrnetv2_w48_imagenet_pretrained.pth. Output: crosswalk prob png per chip (chip px).
import sys, os, glob, numpy as np, torch, torch.nn.functional as Fn
from PIL import Image
from tile2net.tileseg.config import cfg
import tile2net.tileseg.network.ocrnet as O
cfg.MODEL.BNFUNC = torch.nn.BatchNorm2d; cfg.DATASET.NUM_CLASSES = 4; cfg.OPTIONS.TORCH_VERSION = 2.0; cfg.MODEL.N_SCALES = [0.5, 1.0, 2.0]; cfg.MODEL.HRNET_CHECKPOINT = os.environ['T2N_IMNET']  # init only, then overwritten by the snapshot
cd, od = sys.argv[1], sys.argv[2]; os.makedirs(od, exist_ok=True)
ids = set(open(sys.argv[3]).read().split()) if len(sys.argv) > 3 else None
net = O.HRNet_Mscale(4, None); sd = torch.load(os.environ['T2N_W'], map_location='cpu', weights_only=False)['state_dict']
print(net.load_state_dict({k.replace('module.', '', 1): v for k, v in sd.items()}, strict=False)); net.eval(); torch.set_num_threads(4)
M, S = torch.tensor([0.485, 0.456, 0.406])[:, None, None], torch.tensor([0.229, 0.224, 0.225])[:, None, None]
for f in sorted(glob.glob(f'{cd}/*_2020.jpg')):
    jid = os.path.basename(f).split('_')[0]; o = f'{od}/{jid}_xw.png'
    if (ids and jid not in ids) or os.path.exists(o): continue
    im = Image.open(f).convert('RGB'); n = 400  # 320 ft / 0.8 ft
    x = (torch.from_numpy(np.asarray(im.resize((n, n), Image.BILINEAR))).permute(2, 0, 1).float() / 255 - M) / S
    with torch.no_grad(): p = Fn.softmax(net({'images': x[None]})['pred'], 1)[0, 2]
    Image.fromarray((p.numpy() * 255).astype(np.uint8)).resize(im.size, Image.BILINEAR).save(o); print(jid, float(p.max()), flush=True)
