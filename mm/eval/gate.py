# Model run -> labels -> gate scores. Vector stage = vectorize.py + refine.py (paint snap) + standardize.py (crosswalk bar protocol). Colour is not scored.
# sweep: thresholds chosen on validation only (crosswalk F1 first, then stop F1); test and held-out use the val thresholds.
# usage: python3 gate.py sweep preddir chipdir truthdir val_ids.txt out.json
#        python3 gate.py score preddir chipdir truthdir ids.txt out.json tXB tXL tSB [labelsout]
import sys, os, json, subprocess, tempfile, itertools
H = os.path.dirname(os.path.abspath(__file__)); V, R, Z = f'{H}/../vec/vectorize.py', f'{H}/../label/refine.py', f'{H}/../vec/standardize.py'
def run(pd, cd, td, ids, t, keep=None):
    w = keep or tempfile.mkdtemp(); a, r, b = f'{w}_v', f'{w}_r', w
    subprocess.run([sys.executable, V, pd, ids, a, *map(str, t)], check=True)
    subprocess.run([sys.executable, R, cd, a, r], check=True, capture_output=True)
    subprocess.run([sys.executable, Z, r, b], check=True, capture_output=True)
    o = f'{w}.json'; subprocess.run([sys.executable, f'{H}/agree.py', td, b, ids, o], check=True, capture_output=True)
    return json.load(open(o))
if __name__ == '__main__':
    mode, pd, cd, td, ids, out = sys.argv[1:7]
    if mode == 'sweep':
        rows = []
        for tx, ts in itertools.product((0.3, 0.4, 0.5, 0.6, 0.7), (0.3, 0.4, 0.5, 0.6, 0.7)):
            g = run(pd, cd, td, ids, (tx, tx, ts))['agreement']; rows.append({'t': [tx, tx, ts], **{k: v for k, v in g.items() if k != 'pass'}})
        bx = max(rows, key=lambda r: (round(r['xw_f1'], 3), r['bars_matched']))['t'][0]
        bs = max([r for r in rows if r['t'][0] == bx], key=lambda r: (r['stop_f1'], r['stop_within_1ft']))['t'][2]
        json.dump({'best': [bx, bx, bs], 'rows': rows}, open(out, 'w'), indent=1); print('best', [bx, bx, bs])
    else:
        t = [float(v) for v in sys.argv[7:10]]; r = run(pd, cd, td, ids, t, sys.argv[10] if len(sys.argv) > 10 else None)
        json.dump(r, open(out, 'w'), indent=1, default=str)
        print(json.dumps(r['totals'])); print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r['agreement'].items()})
