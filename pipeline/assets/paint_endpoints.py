"""Image-only endpoint check for fitted transverse rectangular features.

Follow the proposed axis past each endpoint. A supported edge requires a
unique transition, visible pavement on both sides and contrast on the inward
side. The two sensors are never independently snapped to the candidate.
Offsets are diagnostic, never edits. Positive values mean apparent overrun.
"""
import argparse
from pathlib import Path
import cv2
import numpy as np
from collections import Counter
from paint_transverse_evidence import axis,FAMILIES
from paint_thin import _raster
from placement import parse,encode,require
from delivery_history import safe_private


def edge(contrast,visible,step,threshold):
    """Require a single sustained exit from the stripe to darker pavement."""
    v=np.asarray(visible,bool)
    a=np.asarray(contrast,float)
    n=len(v)//2
    require(len(a)==len(v)==2*n and n>=3 and step>0,'Invalid endpoint profile')
    # A hole through the profile can hide an arbitrary continuation.
    if not v.all() or not np.isfinite(a).all():return dict(reason='obscured')
    interior=float(np.median(a[:3]));exterior=float(np.median(a[-3:]))
    if interior<threshold or exterior>threshold*.6 or interior-exterior<threshold:
        return dict(reason='weak_or_continuing')
    level=(interior+max(0.,exterior))/2
    high=a>=level
    if np.count_nonzero(high[1:]!=high[:-1])!=1:return dict(reason='competing_edges')
    i=int(np.count_nonzero(high))
    if not 2<=i<=len(v)-2:return dict(reason='outside_range')
    return dict(offset_ft=round((i-n)*step,3),contrast=round(interior-exterior,3))


def measure(scene,record):
    native=scene['source']['aerial']['pixel_m']*3937/1200
    align=record['checks']['alignment']
    delta=np.array([align['suggested_dx_ft'],align['suggested_dy_ft']])
    uncertain=align['uncertain'] or np.linalg.norm(delta)>2*native
    gray,valid,roof,road=_raster(scene,native)
    d=scene['step']
    masks=[(scene['intensity'],scene['valid']&road,np.zeros(2),.18),
           (gray,valid&~roof,delta,9.)]
    origin=(np.array(road.shape[::-1])-1)/2
    def read(layer,pts):
        pts=(pts-scene['center'])*[1/d,-1/d]+origin
        return cv2.remap(layer.astype('f',copy=False),pts.astype('f'),None,cv2.INTER_LINEAR)
    masks=[(img.astype('f'),mask.astype('f'),off,cut) for img,mask,off,cut in masks]
    road=road.astype('f')
    out={}
    for e in record['entities']:
        if e['family'] not in FAMILIES:continue
        row=out[e['id']]=dict(family=e['family'],arm=e['arm'],release_authorized=False,ends=[])
        a=axis(e)
        if a is None or a[1]>2*native:
            row['reason']='unsupported_shape'
            continue
        pts,width=a
        length=np.linalg.norm(pts[1]-pts[0])
        step=native/2
        if length<6*step:
            row['reason']='insufficient_length'
            continue
        for end in (0,1):
            u=(pts[end]-pts[1-end])/length
            base=pts[end]+(np.arange(-5,5)+.5)[:,None]*step*u
            v=np.array([u[1],-u[0]])
            flank=max(1.5*native,width/2+native)
            xy=base[:,None,:]+np.outer([-flank,-.2*width,0,.2*width,flank],v)
            result={}
            for label,(img,mask,off,cut) in zip(('laser','aerial'),masks):
                if label=='aerial' and uncertain:
                    result[label]=dict(reason='registration_indeterminate')
                    continue
                values=read(img,xy+off)
                visible=(read(mask,xy+off)>.999)&(read(road,xy)>.999)
                profile=values[:,1:4].mean(axis=1)-np.maximum(values[:,0],values[:,-1])
                result[label]=edge(profile,visible.all(axis=1),step,cut)
            row['ends'].append(result)
        row['paired']=sum(all('offset_ft' in v for v in r.values()) for r in row['ends'])
        row['within_native_cell']=sum(all(abs(v.get('offset_ft',1e6))<=native+.001
                                          for v in r.values()) for r in row['ends'])
    return out


def run(root):
    from paint_scene import load,calibrate
    import paint_roads,paint_reach
    from paint_compare import records
    graph=parse((root/'graph.json').read_bytes())
    rows={}
    for k,r in records(root/'output').items():
        scene=load(k,root,graph,grids=root/'grids')
        require(r['source']==scene['source'],'Changed endpoint evidence')
        scene['arms']=r['arms']
        road=paint_roads.reconstruct(scene,root/'roads')
        scene.update(pavement=road.pop('pavement'),roads=road)
        paint_reach.interior_search(scene,root/'roads')
        paint_reach.expand(scene,root/'roads')
        require(encode(road)==encode(r['roads']),'Changed roadway evidence')
        require(encode(calibrate(scene))==encode(r['calibration']),'Changed intensity calibration')
        found=measure(scene,r)
        require(not rows.keys()&found.keys(),'Duplicate endpoint feature')
        rows.update(found)
    counts={}
    for fam in FAMILIES:
        subset=[r for r in rows.values() if r['family']==fam]
        counts[fam]=dict(entities=len(subset),ends=2*len(subset),
            paired=sum(r.get('paired',0) for r in subset),
            both_ends_within_cell=sum(r.get('within_native_cell',0)==2 for r in subset),
            aerial_reasons=dict(Counter(item['aerial'].get('reason','transition')
                           for r in subset for item in r['ends'])))
    return dict(counts=counts,features=rows,release_authorized=False)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('batch',type=Path)
    p.add_argument('out',type=Path)
    a=p.parse_args()
    dest=safe_private(a.out,a.batch)
    data=run(a.batch)
    with dest.open('xb') as f:f.write(encode(data))
    print(data['counts'])
