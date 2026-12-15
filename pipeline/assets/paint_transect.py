"""Private comparison of individual longitudinal strokes with two blind readings.

Panels look outward from a junction with the arm axis at x=160. One pixel
equals 0.4 survey feet. Errors describe image agreement, never field accuracy.
An unmatched proposal is unsupported by these readings, not a known false
positive. Widths measure adjacent visible marks and do not certify lane use.
"""
from itertools import pairwise
from math import cos, sin, radians, isfinite
from string import ascii_uppercase

import numpy as np
from scipy.optimize import linear_sum_assignment

from placement import require


STEP=.4
STATION=100.
MODES=('raw','reconstructed','thin_supported')


def _pair(a,b,radius):
    """Maximize the number of in-gate pairs before minimizing absolute error."""
    if not a or not b:return {}
    delta=np.abs(np.subtract.outer(a,b))
    penalty=(min(len(a),len(b))+1)*(radius+1.)
    row,col=linear_sum_assignment(np.where(delta<=radius,delta,penalty))
    return {int(i):int(j) for i,j in zip(row,col) if delta[i,j]<=radius}


def _labels(a,b):
    clear=[];uncertain=[]
    for reader in (a,b):
        require(isinstance(reader,list),'Expected a list of transect observations or null')
        values=[]
        for x,tag in reader:
            require(type(x) in (int,float) and isfinite(x) and 0<=x<320 and
                    tag in ('clear','possible'),'Invalid transect observation')
            (values if tag=='clear' else uncertain).append(x)
        clear.append(sorted(values))
    left,right=clear
    match=_pair(left,right,4)
    uncertain.extend(x for i,x in enumerate(left) if i not in match)
    uncertain.extend(x for j,x in enumerate(right) if j not in match.values())
    return sorted((left[i]+right[j])/2 for i,j in match.items()),sorted(uncertain)


def _crossings(record,arm,station=STATION):
    """Interpolate actual center strokes. Shared vertices count once per entity."""
    cx,cy=record['center']
    az=radians(arm['outbound_deg'])
    u,v=sin(az),cos(az)
    hits=[]
    for e in record['entities']:
        if e['arm']!=arm['id'] or e['family']!='longitudinal':continue
        g=e['geometry']
        require(g['type']=='LineString','Expected a longitudinal stroke')
        points=[(round((x-cx)*u+(y-cy)*v,8),(x-cx)*v-(y-cy)*u) for x,y in g['coordinates']]
        cuts=set()
        for (s,t),(end,q) in pairwise(points):
            if s==end or not min(s,end)<=station<=max(s,end):continue
            offset=t+(q-t)*(station-s)/(end-s)
            x=round(160+offset/STEP,8)
            if 0<=x<320:cuts.add(x)
        for x in sorted(cuts):
            hits.append(dict(x=x,id=e.get('id'),group=e.get('group'),
                 reconstructed=e.get('status')=='reconstructed',
                 thin_supported=(e.get('thin') or {}).get('status')=='supported'))
    return sorted(hits,key=lambda h:(h['x'],str(h['id'])))


def _summary(errors):
    return dict(median_error_ft=round(float(np.median(errors)),4) if errors else None,
                p95_error_ft=round(float(np.percentile(errors,95)),4) if errors else None)


def _score(samples,mode,radius):
    panels={};errors=[];widths=[];censored=0;absent=0
    nref=npred=indeterminate=width_ref=width_interrupted=width_uncertain=0
    for panel,sample in samples.items():
        if 'status' in sample:
            panels[panel]=sample
            censored+=sample['status']=='excluded'
            absent+=sample['status']=='missing'
            continue
        absent+=int(sample.get('missing',False))
        ref=sample['reference_px'];unknown=sample['uncertain_px']
        hits=[h for h in sample['hits'] if mode=='raw' or h[mode]]
        x=[h['x'] for h in hits]
        nref+=len(ref);npred+=len(x)
        match=_pair(ref,x,radius)
        pairs=[];missed=[];ambiguous=[];unsupported=[]
        for i,pos in enumerate(ref):
            if i not in match:
                missed.append(pos)
                continue
            j=match[i]
            error=round(abs(x[j]-pos)*STEP,6)
            errors.append(error)
            pairs.append(dict(reference_px=pos,prediction_px=x[j],id=hits[j]['id'],
                              group=hits[j]['group'],error_ft=error))
        for j,pos in enumerate(x):
            if j not in match.values():
                uncertain=any(abs(pos-z)<=radius for z in unknown)
                (ambiguous if uncertain else unsupported).append(hits[j])
        indeterminate+=len(ambiguous)
        spaces=[]
        for i,(lo,hi) in enumerate(pairwise(ref)):
            expected=round((hi-lo)*STEP,6)
            if not 7.5<=expected<=15:continue
            row=dict(endpoints_px=[lo,hi],reference_ft=expected)
            spaces.append(row)
            # A distinct tentative marking between the boundaries defeats
            # the claim that the two reader-agreed strokes are adjacent.
            if any(lo+4<z<hi-4 for z in unknown):
                width_uncertain+=1
                row.update(status='uncertain_interior')
                continue
            width_ref+=1
            if i not in match or i+1 not in match:
                row.update(status='missing_endpoint')
                continue
            j,k=match[i],match[i+1]
            if k!=j+1:
                width_interrupted+=1
                row.update(status='intervening_prediction')
                continue
            actual=round((x[k]-x[j])*STEP,6)
            error=round(abs(actual-expected),6)
            widths.append(error)
            row.update(status='matched',predicted_ft=actual,error_ft=error)
        panels[panel]=dict(arm=sample['arm'],status='missing' if sample.get('missing') else 'examined',reference_px=ref,
             uncertain_px=unknown,matches=pairs,misses_px=missed,indeterminate=ambiguous,
             unmatched_by_either_reader=unsupported,widths=spaces)
    matched=len(errors)
    return dict(tolerance_px=radius,examined_panels=len(samples)-censored-absent,
             excluded_panels=censored,missing_panels=absent,reference=nref,predictions=npred,
             matched=matched,misses=nref-matched,indeterminate=indeterminate,
             unmatched_by_either_reader=npred-matched-indeterminate,
             screen_precision=matched/(npred-indeterminate) if npred>indeterminate else None,
             recall=matched/nref if nref else None,**_summary(errors),
             widths=dict(reference=width_ref,matched=len(widths),misses=width_ref-len(widths),
                  uncertain_interior=width_uncertain,intervening_prediction=width_interrupted,
                  recall=len(widths)/width_ref if width_ref else None,**_summary(widths)),
             panels=panels)


def _lane_score(index,panels,radius,station=STATION):
    """Can a consumer cut the delivered spacing polygons at the test station?

    Require BOTH boundaries, not just a plausible width. A mark missing from
    a sampled dash break earns no credit. These are spacing targets only.
    """
    from paint_intervals import strips
    errors=[];details={};targets=predictions=0
    for panel,item in panels.items():
        if item['status']=='excluded':continue
        key=item['arm']
        truth=[w['endpoints_px'] for w in item['widths'] if w['status']!='uncertain_interior']
        outputs=[]
        if key in index:
            scene,_=index[key]
            for tr in scene.get('flow',{}).get(key,{}).get('tracks',[]):
                values=[(q,w) for part in strips(tr) for s,q,w in part if s==station]
                if not values:continue
                q,w=values[0]
                ends=[160+(q+v*w)/STEP for v in (-.5,.5)]
                if min(ends)>=0 and max(ends)<320:outputs.append((tr['id'],ends))
        targets+=len(truth);predictions+=len(outputs)
        hits=[]
        if truth and outputs:
            delta=np.max(np.abs(np.asarray(truth)[:,None,:]-np.array([p for _,p in outputs])),axis=2)
            high=(max(delta.shape)+1)*(radius+1)
            a,b=linear_sum_assignment(np.where(delta<=radius,delta,high))
            for i,j in zip(a,b):
                if delta[i,j]>radius:continue
                p,q=truth[i];track,(u,v)=outputs[j]
                error=abs((q-p)-(v-u))*STEP
                errors.append(error)
                hits.append(dict(track=track,reference_px=[p,q],error_ft=round(error,5)))
        details[panel]=dict(targets=len(truth),predicted=len(outputs),matched=hits)
    return dict(reference=targets,predictions=predictions,matched=len(errors),misses=targets-len(errors),
                recall=len(errors)/targets if targets else None,panels=details,**_summary(errors))


def evaluate(runs,ids,reader_a,reader_b,station=STATION):
    """Read graph arm IDs in panel order. Never use reader labels to fit paint."""
    index={}
    for record in runs.values():
        for arm in record['arms']:
            require(arm['id'] not in index,'Duplicate arm in production output')
            index[arm['id']]=(record,arm)
    samples={};used=set()
    for row,keys in sorted(ids.items(),key=lambda item:str(item[0])):
        require(isinstance(keys,list) and 0<len(keys)<=26,'Invalid panel group')
        for letter,key in zip(ascii_uppercase,keys):
            panel=str(row)+letter
            require(panel not in samples and key not in used,'Repeated transect panel or arm')
            require(panel in reader_a and panel in reader_b,'Missing reader label. Use null for an obscured panel')
            used.add(key)
            a,b=reader_a[panel],reader_b[panel]
            if a is None or b is None:
                samples[panel]=dict(status='excluded',arm=key)
            else:
                # A held scene is a production miss at every readable reference.
                # Exclude occlusion, never abstention, from the denominator.
                ref,unknown=_labels(a,b)
                samples[panel]=dict(arm=key,reference_px=ref,uncertain_px=unknown,
                                    missing=key not in index,
                                    hits=_crossings(*index[key],station) if key in index else [])
    require(samples and set(samples)==set(reader_a)==set(reader_b),'Reader and panel IDs disagree')
    result=dict(station_ft=station,pixel_ft=STEP,reader_tolerance_px=4,
        **{mode:_score(samples,mode,4) for mode in MODES},
        sensitivity_2px={mode:_score(samples,mode,2) for mode in MODES})
    result['delivered_spacing']=_lane_score(index,result['raw']['panels'],4,station)
    return result


def multi(runs,ids,reader_a,reader_b):
    """Stratify by distance, count clear misses even in a completely held scene."""
    from collections import Counter
    cuts={}
    for distance in (68,100,132):
        a,b=[{panel:row[str(distance)] for panel,row in r.items()} for r in (reader_a,reader_b)]
        cuts[str(distance)]=evaluate(runs,ids,a,b,distance)
    overall={}
    for field in ('raw','thin_supported','reconstructed','delivered_spacing'):
        rows=[v[field] for v in cuts.values()]
        totals={k:sum(row.get(k,0) for row in rows) for k in ('reference','predictions','matched','misses')}
        if field!='delivered_spacing':
            totals.update({k:sum(row[k] for row in rows) for k in
                           ('indeterminate','unmatched_by_either_reader','examined_panels','excluded_panels','missing_panels')})
            denom=totals['predictions']-totals['indeterminate']
            totals['screen_precision']=totals['matched']/denom if denom else None
        errors=[item['error_ft'] for row in rows for p in row['panels'].values()
                for item in p.get('matched' if field=='delivered_spacing' else 'matches',[])]
        require(len(errors)==totals['matched'],'Inconsistent pooled counts')
        totals['recall']=totals['matched']/totals['reference'] if totals['reference'] else None
        overall[field]=dict(totals,**_summary(errors))
    # Each approach contributes once for transverse paint presence, not once per cut.
    features={a['id']:[e for e in r['entities'] if e['arm']==a['id']]
              for r in runs.values() for a in r['arms']}
    for label,family in [('bars','crosswalk_bar'),('limit','limit_line')]:
        c=Counter();details={}
        for panel,row in cuts['100']['raw']['panels'].items():
            a,b=reader_a[panel][label],reader_b[panel][label]
            groups=Counter(e['group'] for e in features.get(row['arm'],[]) if e['family']==family)
            found=max(groups.values(),default=0)>=(3 if label=='bars' else 1)
            if not isinstance(a,bool) or not isinstance(b,bool) or a!=b:tag='unknown'
            elif row['arm'] not in features and not a:tag='missing'
            elif a:tag='tp' if found else 'fn'
            else:tag='fp' if found else 'tn'
            c[tag]+=1
            details[panel]=dict(arm=row['arm'],result=tag,entities=sum(groups.values()))
        overall[label]=dict(counts=dict(c),panels=details)
    return dict(by_station=cuts,overall=overall,release_authorized=False)


if __name__=='__main__':
    import argparse,json
    from pathlib import Path
    from paint_compare import records
    from placement import parse
    cmd=argparse.ArgumentParser(description=__doc__)
    for k in ('output','panels','reader_a','reader_b'):cmd.add_argument(k,type=Path)
    cmd.add_argument('--multi',action='store_true')
    args=cmd.parse_args()
    rec=records(args.output)
    meta=parse(args.panels.read_bytes())
    for k,item in meta['keys'].items():
        if k not in rec:continue
        r=rec[k]
        require(r['source']['intensity']['sha256']==item['sha256'] and
                [a['outbound_deg'] for a in r['arms']]==item['bearings'] and
                [a['id'] for a in r['arms']]==meta['ids'][item['panel']],
                'Registration or imagery changed since labeling')
    print(json.dumps((multi if args.multi else evaluate)(rec,meta['ids'],parse(args.reader_a.read_bytes()),
                               parse(args.reader_b.read_bytes())),sort_keys=True,indent=2))
