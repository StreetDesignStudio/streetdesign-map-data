# Phase 3 segmentation training on Kaggle (2x T4). One process per GPU: GPU0 = U-Net ResNet34, GPU1 = FPN ConvNeXt-T,
# seeds 0,1,2 each. Loss focal + dice, ignore 255. Balanced sampling (chips with bars or stop bars drawn more often,
# crops centred on paint 70% of the time). Augment: rot90, flips, scale 0.8-1.25, brightness, contrast, gamma, blur.
# Output: /kaggle/working/pred/<run>/<id>.png = region (+40 px margin) probabilities x255, RGB = XB, XL, SB, flip TTA.
import os, sys, json, glob, zipfile, random, time, subprocess
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'segmentation-models-pytorch==0.5.0'], check=True)
import numpy as np, cv2, torch, torch.nn.functional as Fn, segmentation_models_pytorch as smp
W = '/kaggle/working'; EP = int(os.environ.get('EP', 60)); SEEDS = os.environ.get('SEEDS', '0,1,2'); CROP = 512; M0, M1 = 200, 1080
def data_root():
    sp = glob.glob('/kaggle/input/**/splits.json', recursive=True)[0]; r = os.path.dirname(sp)
    if os.path.isdir(f'{r}/img'): return r, r
    for z in ('img', 'mask'):
        if not os.path.isdir(f'{W}/ds/{z}'): zipfile.ZipFile(f'{r}/{z}.zip').extractall(f'{W}/ds/{z}')
    return r, f'{W}/ds'
R, D = data_root(); SPL = json.load(open(f'{R}/splits.json'))
def img_path(i): return glob.glob(f'{D}/img/**/{i}.jpg', recursive=True)[0]
def mask_path(i): return glob.glob(f'{D}/mask/**/{i}.png', recursive=True)[0]
MEAN, STD = np.array([0.485, 0.456, 0.406]) * 255, np.array([0.229, 0.224, 0.225]) * 255

def load(ids, masks=True):
    out = []
    for i in ids:
        im = cv2.cvtColor(cv2.imread(img_path(i)), cv2.COLOR_BGR2RGB); m = cv2.imread(mask_path(i), 0) if masks else None
        out.append((i, im, m))
    return out

def sample(chips, wts, rng):
    i, im, m = chips[rng.choice(len(chips), p=wts)]; s = rng.uniform(0.8, 1.25); c = int(CROP / s)
    pos = np.argwhere((m > 0) & (m < 255))
    if len(pos) and rng.random() < 0.7: cy, cx = pos[rng.integers(len(pos))]
    else: cy, cx = rng.integers(260, 1020, 2)
    y0 = int(np.clip(cy - c // 2 + rng.integers(-c // 4, c // 4 + 1), 0, 1280 - c)); x0 = int(np.clip(cx - c // 2 + rng.integers(-c // 4, c // 4 + 1), 0, 1280 - c))
    a = cv2.resize(im[y0:y0 + c, x0:x0 + c], (CROP, CROP), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    b = cv2.resize(m[y0:y0 + c, x0:x0 + c], (CROP, CROP), interpolation=cv2.INTER_NEAREST)
    k = rng.integers(4); a, b = np.rot90(a, k), np.rot90(b, k)
    if rng.random() < 0.5: a, b = a[:, ::-1], b[:, ::-1]
    a = a * rng.uniform(0.75, 1.25) + rng.uniform(-20, 20); a = (a - a.mean()) * rng.uniform(0.8, 1.2) + a.mean()
    a = 255 * (np.clip(a, 0, 255) / 255) ** rng.uniform(0.8, 1.25)
    if rng.random() < 0.3: a = cv2.GaussianBlur(a, (0, 0), rng.uniform(0.3, 1.2))
    return ((a - MEAN) / STD).transpose(2, 0, 1).copy(), b.copy()

def loss_fn(lo, y):
    valid = y != 255; yt = torch.where(valid, y, torch.zeros_like(y))
    ce = Fn.cross_entropy(lo, yt, reduction='none'); pt = torch.exp(-ce); foc = ((1 - pt) ** 2 * ce)[valid].mean()
    p = lo.softmax(1); oh = Fn.one_hot(yt, 4).permute(0, 3, 1, 2).float(); v = valid[:, None].float()
    inter = (p * oh * v).sum((0, 2, 3)); den = ((p + oh) * v).sum((0, 2, 3))
    dice = 1 - ((2 * inter + 1) / (den + 1))[1:].mean()
    return foc * 10 + dice

def build(arch):
    if arch == 'unet_r34': return smp.Unet('resnet34', encoder_weights='imagenet', classes=4)
    return smp.FPN('tu-convnext_tiny', encoder_weights='imagenet', classes=4)

@torch.no_grad()
def predict(net, im, dev):
    x = torch.from_numpy(((im.astype(np.float32) - MEAN) / STD).transpose(2, 0, 1))[None].float().to(dev); acc = 0
    for f in ([], [3], [2], [2, 3]):
        xf = x.flip(f) if f else x
        with torch.autocast('cuda', dtype=torch.float16): p = net(xf).float().softmax(1)
        acc = acc + (p.flip(f) if f else p)
    return (acc / 4)[0].cpu().numpy()

def run(arch, seed, dev):
    torch.manual_seed(seed); rng = np.random.default_rng(seed); random.seed(seed)
    tr = load(SPL['train']); va = load(SPL['val'])
    w = np.array([1 + 3 * (m == 1).any() + 3 * (m == 3).any() for _, _, m in tr], float); w /= w.sum()
    net = build(arch).to(dev); opt = torch.optim.AdamW(net.parameters(), 3e-4, weight_decay=1e-4)
    it_ep, bs = 80, 12; sch = torch.optim.lr_scheduler.OneCycleLR(opt, 3e-4, total_steps=EP * it_ep, pct_start=0.1)
    scaler = torch.amp.GradScaler(); name = f'{arch}_s{seed}'; log = []; best = (-1, None)
    for ep in range(EP):
        net.train(); t0 = time.time(); tl = 0
        for _ in range(it_ep):
            b = [sample(tr, w, rng) for _ in range(bs)]
            x = torch.from_numpy(np.stack([a for a, _ in b])).float().to(dev); y = torch.from_numpy(np.stack([m for _, m in b]).astype(np.int64)).to(dev)
            with torch.autocast('cuda', dtype=torch.float16): lo = net(x)
            l = loss_fn(lo.float(), y); opt.zero_grad(); scaler.scale(l).backward(); scaler.step(opt); scaler.update(); sch.step(); tl += l.item()
        if ep % 5 == 4 or ep == EP - 1:
            net.eval(); I = np.zeros(4); U = np.zeros(4)
            for i, im, m in va:
                pr = predict(net, im, dev).argmax(0); v = m != 255
                for c in (1, 2, 3): I[c] += ((pr == c) & (m == c) & v).sum(); U[c] += (((pr == c) | (m == c)) & v).sum()
            iou = I[1:] / np.maximum(U[1:], 1); log.append({'ep': ep, 'loss': tl / it_ep, 'iou': iou.round(4).tolist(), 's': round(time.time() - t0, 1)})
            print(name, log[-1], flush=True)
            if iou.mean() > best[0]: best = (iou.mean(), {k: v.detach().cpu().clone() for k, v in net.state_dict().items()})
    net.load_state_dict(best[1]); os.makedirs(f'{W}/models', exist_ok=True); torch.save(best[1], f'{W}/models/{name}.pt')
    net.eval(); od = f'{W}/pred/{name}'; os.makedirs(od, exist_ok=True)
    for sp in ('val', 'test', 'heldout'):
        for i in SPL[sp]:
            im = cv2.cvtColor(cv2.imread(img_path(i)), cv2.COLOR_BGR2RGB); p = predict(net, im, dev)
            cv2.imwrite(f'{od}/{i}.png', np.round(p[[3, 2, 1], M0:M1, M0:M1].transpose(1, 2, 0) * 255).astype(np.uint8))  # BGR file = SB, XL, XB
    json.dump({'arch': arch, 'seed': seed, 'best_val_miou': float(best[0]), 'log': log}, open(f'{W}/pred/{name}.json', 'w'))

if __name__ == '__main__':
    if len(sys.argv) > 1:
        arch, g = sys.argv[1], int(sys.argv[2])
        for s in [int(t) for t in SEEDS.split(',')]: run(arch, s, f'cuda:{g}')
    else:
        src = os.path.abspath(sys.argv[0])
        ps = [subprocess.Popen([sys.executable, src, a, str(g)]) for g, a in enumerate(('unet_r34', 'fpn_cnxt'))]
        print([p.wait() for p in ps])
