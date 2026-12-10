# Inter-labeler agreement on double-labeled chips: labeler A as reference, B as prediction, same gate metrics as score.py,
# plus the symmetric crosswalk F1 and per-chip disagreements. Args: labeldirA labeldirB ids.txt out.json
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import score as S
A, B, ids, out = sys.argv[1], sys.argv[2], open(sys.argv[3]).read().split(), sys.argv[4]
rows, per = [], {}
for j in ids:
    a, b = json.load(open(f'{A}/{j}.json')), json.load(open(f'{B}/{j}.json'))
    if a.get('exclude') or b.get('exclude'): per[j] = 'excluded'; continue
    r = S.score(a, b); rows.append(r); per[j] = r
t, g = S.total(rows); x = t['xw']; g['xw_f1'] = 2 * x['tp'] / max(2 * x['tp'] + x['fp'] + x['fn'], 1)
g['stop_f1'] = 2 * t['stop']['matched'] / max(t['stop']['true'] + t['stop']['pred'], 1)
json.dump({'totals': t, 'agreement': g, 'per_chip': per}, open(out, 'w'), indent=1, default=str)
print(json.dumps(t)); print({k: (round(v, 3) if isinstance(v, float) else v) for k, v in g.items() if k != 'pass'})
for j, r in per.items():
    if r != 'excluded' and (r['xw']['fp'] or r['xw']['fn'] or r['stop']['true'] != r['stop']['matched'] or r['stop']['pred'] != r['stop']['matched']): print(j, r['xw'], r['stop'])
