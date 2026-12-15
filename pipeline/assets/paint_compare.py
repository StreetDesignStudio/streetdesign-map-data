"""Compare presence and limit-line station with two independent image readings.
Blind reference panels are 320 x 400 at .4 US ft per pixel with the node
at (160,400). Outward is up. Disagreements and obscured views are unknown.
"""
from collections import Counter
from pathlib import Path
from statistics import median
from placement import parse, require, file_digest
from paint_flow import _line


def compare(runs,ref):
    results={}
    for key in ('bars','limit'):
        counts=Counter();errors=[];rows={};reader_deltas=[]
        for site,v in sorted(ref.items()):
            rec=runs.get(site)
            if rec:
                require(rec['source']['intensity']['sha256']==v['sha256'],'Image changed after labeling')
                require(set(v['arms'])=={a['id'] for a in rec['arms']},'Arm ownership changed')
            for k,(a,b) in sorted(v['arms'].items()):
                if not rec:
                    counts['missing']+=1
                    continue
                index=0 if key=='bars' else 1
                if type(a[index])!=bool or type(b[index])!=bool or a[index]!=b[index]:
                    counts['unknown']+=1
                    continue
                leg=next(a for a in rec['arms'] if a['id']==k)
                require(v['bearings'][k]==leg['outbound_deg'],'Reader orientation changed')
                family='crosswalk_bar' if key=='bars' else 'limit_line'
                items=[e for e in rec['entities'] if e['arm']==k and e['family']==family]
                groups=Counter(e['group'] for e in items)
                positive=bool(items) if key=='limit' else max(groups.values(),default=0)>=3
                status={ (True,True):'tp',(True,False):'fn',(False,False):'tn',(False,True):'fp'}[(a[index],positive)]
                counts[status]+=1
                rows[k]=dict(outcome=status,reference=a[index],predicted=positive,entities=len(items))
                if key=='limit' and a[1] and all(isinstance(r[2],(int,float)) and 0<=r[2]<400 for r in (a,b)):
                    delta=abs(a[2]-b[2])*.4
                    reader_deltas.append(delta)
                    if len(items)!=1 or delta>4:
                        counts['station_unresolved']+=1
                    else:
                        error=abs(_line(rec,leg,items[0])[0]-(400-(a[2]+b[2])/2)*.4)
                        errors.append(error)
                        rows[k].update(midpoint_error_ft=round(error,3))
        p=counts['tp']+counts['fp'];n=counts['tp']+counts['fn']
        results[key]=dict(counts={k:counts[k] for k in ['tp','fp','fn','tn','unknown','missing']},
             recall=counts['tp']/n if n else None,precision=counts['tp']/p if p else None,
             reader_positive=n,reader_negative=counts['tn']+counts['fp'],rows=rows)
        if key=='limit':
            results[key].update(center_pairs=len(errors),station_unresolved=counts['station_unresolved'],
                 median_reader_difference_ft=round(median(reader_deltas),3) if reader_deltas else None,
                 median_station_error_ft=round(median(errors),3) if errors else None,
                 max_station_error_ft=round(max(errors),3) if errors else None)
    return results


def records(output):
    summary=parse((output/parse((output/'last-run.json').read_bytes())['batch']/'summary.json').read_bytes())
    rows={}
    for k,v in summary['sites'].items():
        path=output/'cache'/v/'result.json'
        require(file_digest(path)==parse((path.parent/'hashes.json').read_bytes())['result.json'],'Changed reconstruction')
        rows[k]=parse(path.read_bytes())
    return rows


if __name__=='__main__':
    import argparse,json
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    p.add_argument('reference',type=Path)
    args=p.parse_args()
    print(json.dumps(compare(records(args.output),parse(args.reference.read_bytes())),indent=2,sort_keys=True))
