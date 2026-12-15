"""Blind check of individual bar centers in outward-facing 320 by 400 panels.

Two independent readings of the same 0.4 ft raster establish a comparison
set, never field truth. Match assigned approaches first. A diagnostic then
allows one-to-one reassignment of residual predictions within that site.
The ends are the outermost agreed bar centers, not the curbs or bar tips.
Exact rows exclude disputed positions, unmatched predictions and misses.
"""
import argparse
import math
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment
from shapely.geometry import shape

from paint_compare import records
from placement import parse, require, number, file_digest

STEP=.4
GATE=(1.6,3.)
TIGHT=(.8,1.6)


def assign(a,b,gate):
    """Maximize unique pairs inside a rectangular gate, then minimize error."""
    if not a or not b:return []
    av,bv=[np.array([o['px'] for o in obs],float) for obs in (a,b)]
    diff=(av[:,None,:]-bv[None,:,:])*STEP
    allowed=np.all(abs(diff)<=np.array(gate)+1.e-8,axis=2)
    cost=np.linalg.norm(diff/gate,axis=2)
    i,j=linear_sum_assignment(np.where(allowed,cost,2*(min(cost.shape)+1)))
    return [(int(k),int(l)) for k,l in zip(i,j) if allowed[k,l]]


def observe(points):
    require(isinstance(points,list),'Expected bar labels or null')
    seen=set()
    result=[]
    for x,y,tag in points:
        require(number(x) and number(y) and 0<=x<320 and 0<=y<400 and
                tag in ('clear','possible') and (x,y) not in seen,'Bad bar observation')
        seen.add((x,y))
        result.append(dict(px=[x,y],clear=tag=='clear'))
    return sorted(result,key=lambda e:e['px'])


def consensus(a,b):
    readings=[observe(x) for x in (a,b)]
    clear=[[v for v in r if v['clear']] for r in readings]
    pairs=assign(*clear,GATE)
    target=[dict(px=[(x+y)*.5 for x,y in zip(clear[0][i]['px'],clear[1][j]['px'])],
                 reader_delta_ft=round(STEP*math.dist(clear[0][i]['px'],clear[1][j]['px']),4))
            for i,j in pairs]
    disputed=[]
    for n,r in enumerate(readings):
        paired={k[n] for k in pairs}
        disputed.extend(v for v in r if not v['clear'])
        disputed.extend(v for i,v in enumerate(clear[n]) if i not in paired)
    return sorted(target,key=lambda e:e['px']),disputed


def project(offset,bearing):
    u=math.sin(math.radians(bearing))
    v=math.cos(math.radians(bearing))
    x,y=offset
    return [round(160+(x*v-y*u)/STEP,6),round(400-(x*u+y*v)/STEP,6)]


def inputs(runs,meta,a,b):
    panels={}
    require(set(meta['ids'])=={m['panel'] for m in meta['keys'].values()},'Unexpected panel IDs')
    for site,m in meta['keys'].items():
        r=runs.get(site)
        ids=meta['ids'][m['panel']]
        require(len(ids)==len(set(ids))==len(m['bearings']),'Ambiguous panel layout')
        if r is not None:
            require(r['source']['intensity']['sha256']==m['sha256'],'Image changed')
            angles={v['id']:v['outbound_deg'] for v in r['arms']}
            require(angles==dict(zip(ids,m['bearings'])),'Panel bearings or approaches changed')
        used=set()
        for j,arm in enumerate(ids):
            key=m['panel']+chr(65+j)
            require(key not in panels and key in a and key in b,'Missing or duplicate panel')
            readable=a[key] is not None and b[key] is not None
            refs,uncertain=consensus(a[key],b[key]) if readable else ([],[])
            panels[key]=dict(site=site,arm=arm,bearing=m['bearings'][j],readable=readable,
                missing_site=r is None,references=refs,disputed=uncertain,
                predictions=[],outside=[])
        if not r:continue
        for e in sorted(r['entities'],key=lambda e:e['id']):
            if e['family']!='crosswalk_bar':continue
            require(e['id'] not in used and e['arm'] in ids,'Duplicate or unassigned bar')
            used.add(e['id'])
            panel=panels[m['panel']+chr(65+ids.index(e['arm']))]
            center=shape(e['geometry']).centroid
            offset=[center.x-r['center'][0],center.y-r['center'][1]]
            x,y=project(offset,panel['bearing'])
            label='predictions' if 0<=x<320 and 0<=y<400 else 'outside'
            panel[label].append(dict(px=[x,y],offset_ft=offset,id=e['id'],arm=e['arm'],
                                     status=e.get('status')))
    require(set(panels)==set(a)==set(b),'Panel set mismatch')
    return panels


def score(panels,gate=GATE):
    rows={}
    errors=[]
    for key,p in panels.items():
        r=rows[key]=dict(p,matches=[],missed=[],indeterminate=[],unexplained=[])
        if not p['readable']:continue
        target,pred=p['references'],p['predictions']
        pairs=assign(target,pred,gate)
        for i,j in pairs:
            delta=round(STEP*math.dist(target[i]['px'],pred[j]['px']),4)
            r['matches'].append(dict(ref=target[i],prediction=pred[j],error_ft=delta))
            errors.append(delta)
        hit={i for i,_ in pairs}
        found={j for _,j in pairs}
        r['missed']=[e for i,e in enumerate(target) if i not in hit]
        for j,item in enumerate(pred):
            if j in found:continue
            k='indeterminate' if assign([item],p['disputed'],GATE) else 'unexplained'
            r[k].append(item)
        if len(target)>=3:
            r['both_ends']=0 in hit and len(target)-1 in hit
            r['full_row']=len(hit)==len(target)
            r['exact_row']=r['full_row'] and not p['disputed'] and len(pred)==len(hit)
    readable=[r for r in rows.values() if r['readable']]
    eligible=[r for r in readable if 'both_ends' in r]
    count=lambda k:sum(len(r[k]) for r in readable)
    n=count('references')
    matched=count('matches')
    certain=matched+count('unexplained')
    summary=dict(examined=len(readable),unreadable=len(rows)-len(readable),
        missing_panels=sum(p['missing_site'] for p in readable),
        unreadable_predictions=sum(len(p['predictions']) for p in panels.values() if not p['readable']),
        predictions=count('predictions'),outside=sum(len(p['outside']) for p in panels.values()),
        reference=n,matched=matched,missed=count('missed'),indeterminate=count('indeterminate'),
        unexplained=count('unexplained'),rows=len(eligible),
        both_ends=sum(r['both_ends'] for r in eligible),
        full_rows=sum(r['full_row'] for r in eligible),exact_rows=sum(r['exact_row'] for r in eligible),
        recall=matched/n if n else None,screen_precision=matched/certain if certain else None,
        median_error_ft=round(float(np.median(errors)),4) if errors else None,
        p95_error_ft=round(float(np.percentile(errors,95)),4) if errors else None,
        gate_ft=list(gate),reader_gate_ft=list(GATE))
    return summary,rows


def alternative(rows,summary):
    """Diagnostic of arm ownership only. Keep every primary match fixed."""
    pairs=[]
    for site in sorted({p['site'] for p in rows.values()}):
        subset=[(k,r) for k,r in rows.items() if r['site']==site and r['readable']]
        targets=[(k,ref) for k,r in subset for ref in r['missed']]
        other=[(k,v) for k,r in subset for v in r['unexplained']+r['indeterminate']+r['outside']]
        if not targets or not other:continue
        costs=np.full((len(targets),len(other)),2.*(len(targets)+1))
        for i,(key,t) in enumerate(targets):
            for j,(src,o) in enumerate(other):
                if key==src:continue
                px=project(o['offset_ft'],rows[key]['bearing'])
                if not (0<=px[0]<320 and 0<=px[1]<400):continue
                d=(np.array(px)-t['px'])*STEP
                if np.all(abs(d)<=np.array(GATE)+1.e-8):
                    costs[i,j]=np.linalg.norm(d/GATE)
        for i,j in zip(*linear_sum_assignment(costs)):
            if costs[i,j]>2:continue
            key,t=targets[i]
            src,o=other[j]
            pairs.append(dict(panel=key,owner=src,id=o['id'],ref=t,
                              px=project(o['offset_ft'],rows[key]['bearing'])))
    return dict(reference=summary['reference'],additional=len(pairs),matches=pairs,
                matched=summary['matched']+len(pairs),missed=summary['missed']-len(pairs))


def evaluate(runs,meta,a,b):
    panels=inputs(runs,meta,a,b)
    summary,rows=score(panels)
    return dict(summary=summary,tight=score(panels,TIGHT)[0],
                alternative=alternative(rows,summary),panels=rows,
                interpretation=__doc__,release_authorized=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('output','meta','a','b'):parser.add_argument(arg,type=Path)
    args=parser.parse_args()
    paths=[args.meta,args.a,args.b]
    result=evaluate(records(args.output),*(parse(p.read_bytes()) for p in paths))
    result.update(meta_sha256=file_digest(paths[0]),reader_sha256=[file_digest(p) for p in paths[1:]])
    import json
    print(json.dumps(result,indent=2,sort_keys=True,allow_nan=False))
