"""Historical street-level image cues for the private omission search.

Detect rows of repeated light bars on the camera-facing roadway without
consulting the overhead fits. A visual cue along the approach may also be the
far side, a prior condition, or another crossing. Camera coordinates never
become paint coordinates. One drive is one correlated source.
"""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re

import cv2
import numpy as np

from delivery_history import safe_private
from placement import parse,require
from paint_compare import records


def _runs(binary):
    edges=np.flatnonzero(np.diff(np.r_[False,binary,False]))
    return edges.reshape(-1,2)


def _groups(row):
    """Contrast to both asphalt shoulders, robust to a moderate perspective skew."""
    floor=np.percentile(row,30)
    if not 35<=floor<195:return
    width=len(row)
    for threshold in (max(120,floor+38),max(160,floor+61)):
        marks=[]
        for x,y in _runs(row>threshold):
            if not .009*width<=y-x<=.115*width:continue
            pad=max(3,int((y-x)*.28))
            if x<pad or y+pad>=width:continue
            diff=row[x:y].mean()-max(row[x-pad:x].mean(),row[y:y+pad].mean())
            if diff>=32:marks.append(((x+y)/2,y-x,diff))
        if len(marks)<4:continue
        for i in range(len(marks)-3):
            for j in range(i+4,min(i+19,len(marks)+1)):
                x,w,d=np.array(marks[i:j]).T
                gap=np.diff(x);pitch=np.median(gap)
                if not .033*width<=pitch<=.24*width:break
                if gap.max()>1.47*gap.min() or w.max()>1.86*w.min():break
                if min(w)<.17*pitch or max(w)>.68*pitch:continue
                if x[-1]-x[0]<.175*width or np.median(d)<43:continue
                if not (x[0]<.78*width and x[-1]>.22*width):continue
                yield x,float(pitch),float(np.median(d))


def scan(frame):
    """Measure a persistent row pattern. A weak or occluded frame stays unknown."""
    h,w=frame.shape[:2]
    if min(h,w)<300 or not .6<=w/h<=2.25:return None
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    a=cv2.GaussianBlur(gray,(3,3),.75)
    # A central foreground cut rejects most horizon and dashboard features.
    # Also require asphalt contrast above and below to reject long pickets.
    step=max(1,round(w/640))
    previous=[];accepted=[]
    for y in range(int(.87*h),int(.575*h),-step):
        active=[]
        for x,pitch,contrast in _groups(a[y]):
            start=y
            for prior,span,first in previous:
                if abs(span-pitch)>.15*pitch:continue
                aligned=(np.min(abs(x[:,None]-prior),axis=1)<.15*pitch).sum()
                if aligned>=max(4,len(x)-1):start=max(start,first)
            active.append((x,pitch,start))
            if start-y>=max(2*step,.045*pitch) and start-y<=.85*pitch:
                mid=(start+y)//2;span=round(.58*pitch)
                if mid-span<0 or mid+span>=h:continue
                ix=x.astype(int)
                delta=a[mid,ix].astype(float)-np.maximum(a[mid-span,ix],a[mid+span,ix])
                if np.median(delta)<25 or (delta>18).sum()<.55*len(x):continue
                accepted.append((len(x),start-y,contrast,y,x,pitch,start))
        previous=active
    if not accepted:return None
    count,depth,contrast,y,x,pitch,start=max(accepted,key=lambda v:v[:3])
    return dict(pattern='repeated_bright_bars',count=count,row_px=int(y),first_row_px=int(start),
        x_px=[round(float(v),1) for v in x],pitch_px=round(pitch,2),contrast_dn=round(contrast,2))


def _frame(row,manifest,cache,feature_date):
    preview=row['preview']
    key=preview['cache_id']
    require(re.fullmatch('[0-9a-f]{64}',key) is not None,'Invalid cache ID')
    path=cache/(key+'.jpg')
    require(path.is_file() and path.stat().st_size<=8_000_000,'Missing or oversized preview')
    image=path.read_bytes()
    require(sha256(image).hexdigest()==preview['sha256']==manifest['cache_digests'][key],
            'Changed ground evidence')
    pixels=cv2.imdecode(np.frombuffer(image,np.uint8),cv2.IMREAD_COLOR|cv2.IMREAD_IGNORE_ORIENTATION)
    require(pixels is not None and list(pixels.shape[1::-1])==preview['pixels'],'Changed preview dimensions')
    shot=date.fromisoformat(row['shot_date'])
    require(shot<=date.fromisoformat(manifest['as_of']),'Future observation')
    return dict(frame_id=row['id'],sequence_id=row['sequence_id'],locator=row['locator'],
                shot_date=row['shot_date'],image_sha256=preview['sha256'],pixels=preview['pixels'],
                camera_station_ft=row['station_ft'],heading_error_deg=row['heading_error_deg'],
                days_from_laser=(shot-feature_date).days,cue=scan(pixels))


def compare(runs,ground,cache):
    arms={};drives=set();positive=set()
    for site,record in sorted(runs.items()):
        require(re.fullmatch('[a-zA-Z0-9_-]+',site) is not None,'Invalid scene ID')
        manifest=ground/(site+'.json')
        doc=parse(manifest.read_bytes()) if manifest.is_file() else {}
        if doc:
            require(doc['schema']=='sds.ground.v1' and doc['junction_id']==site and
                    doc['provider']=='KartaView' and doc['release_authorized'] is False and
                    set(doc['arms'])=={v['id'] for v in record['arms']},'Unmatched street image receipt')
        for arm in record['arms']:
            key=arm['id'];frames=[]
            metadata=doc.get('arms',{}).get(key,{})
            for r in metadata.get('frames',[]):
                if not r.get('preview'):continue
                frame=_frame(r,doc,cache,date.fromisoformat(record['source']['intensity']['date'][:10]))
                frames.append(frame)
                drives.add(frame['sequence_id'])
            groups=Counter(e['group'] for e in record['entities'] if
                           e['arm']==key and e['family']=='crosswalk_bar' and e['status']!='contradicted')
            present=[g for g,v in groups.items() if v>=3]
            found=sorted({v['sequence_id'] for v in frames if v['cue']})
            positive.update(found)
            status='no_preview' if not frames else 'image_indeterminate'
            if found:status='same_approach_pattern' if present else 'recheck_possible_omission'
            arms[key]=dict(status=status,frames=frames,positive_sequences=found,
                        overhead_groups=present,source_status=metadata.get('status','unavailable'),
                        verified=False,release_authorized=False)
    return dict(arms=arms,summary=dict(approaches=len(arms),
                previews=sum(len(v['frames']) for v in arms.values()),
                cues=sum(bool(f['cue']) for v in arms.values() for f in v['frames']),
                approaches_with_images=sum(bool(v['frames']) for v in arms.values()),
                distinct_sequences=len(drives),sequences_with_cues=len(positive),
                states=dict(Counter(v['status'] for v in arms.values()))),
                attribution='KartaView contributors, CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/',
                limits=['Camera-row evidence only. Near and far crossings may be confounded.',
                        'No metric tie, currentness, lane count, movement, absence or approval inferred.',
                        'Sequence IDs sharing a drive do not count as independent observations.'],
                release_authorized=False)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('output','ground','cache','result'):p.add_argument(k,type=Path)
    a=p.parse_args()
    target=safe_private(a.result,a.output)
    results=compare(records(a.output),a.ground,a.cache)
    with target.open('x') as f:json.dump(results,f,indent=1,sort_keys=True,allow_nan=False)
    print(json.dumps(results['summary'],sort_keys=True))
