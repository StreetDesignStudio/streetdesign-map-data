"""Search only. Never infer a curb, roadway width or confirmed paint from this mask.

When a few paired cuts survive a broken municipal surface, use their measured
pavement texture to search the adjoining interior of the SAME road component.
No parcel, walk, island, jurisdiction gap, masked return or unbounded expansion.
"""
import numpy as np
import shapely as sh
from scipy import ndimage as nd
import paint_roads as roads


def _connected(raw,valid,anchor,inside,step):
    def cells(ft):return max(1,round(ft/step))
    reliable=anchor & valid & np.isfinite(raw)
    if reliable.sum()*step**2<300:return np.zeros_like(valid)
    # Estimate the local road tone over 4 ft. A bright marking can still be
    # included if surrounded by compatible pavement. Avoid training on voids.
    support=valid & inside & np.isfinite(raw)
    k=2*cells(2)+1
    den=nd.uniform_filter(support.astype('f'),k,mode='constant')
    z=nd.uniform_filter(np.where(support,raw,0).astype('f'),k,mode='constant')/np.maximum(den,.01)
    base=z[reliable & (den>.85)]
    if len(base)<100:return np.zeros_like(valid)
    lo,hi=np.percentile(base,[5,95])
    allowance=max(1800.,.45*(hi-lo))
    match=support & (den>.72) & (z>=lo-allowance)&(z<=hi+allowance)
    # Do not flood through sub-lane cracks or disconnected lots.
    core=nd.minimum_filter(match,size=2*cells(1.6)+1)
    if not np.any(core&reliable):return np.zeros_like(valid)
    body=nd.binary_propagation(core&reliable,mask=core)
    reach=nd.maximum_filter(body,size=2*cells(3.2)+1)
    return reach & support & ~anchor


def expand(scene,cache):
    anchor=scene['pavement']
    if 'paired_cuts_only' not in scene['roads']['flags']:return
    x,y,view=roads._grid(scene)
    frame=view.buffer(105,join_style='mitre')
    layers,land,_=roads._load(cache,frame)
    faces=roads._components(layers,frame)
    origins=sh.geometry.shape(scene['roads']['geometry'])
    keep=[g for g in faces if g.intersection(origins).area>=300]
    if not keep:return
    road=sh.union_all(keep).intersection(land)
    missing=road.boundary.intersection(view).difference(layers['curb'].buffer(.12,quad_segs=2))
    inner=road.difference(missing.buffer(8)).intersection(view)
    if inner.is_empty or inner.area>.75*view.area:return
    sh.prepare(inner)
    interior=sh.contains_xy(inner,x[None,:],y[:,None])
    extra=_connected(scene['raw'],scene['valid'],anchor,interior,scene['step'])
    if not extra.any():return
    scene['pavement']=anchor|extra
    scene['search_only']=extra
    scene['roads']['search_only_ft2']=round(float(extra.sum()*scene['step']**2),2)
    scene['roads']['flags'].append('texture_search_only')


def _anchors(trial):
    # Two observed physical bands on distinct arms, each spanning at least
    # 14 ft of real stripe pairs. Never use inferred gaps between dashes.
    import paint_lines,paint_tracks,paint_scene
    paint_scene.calibrate(trial)
    lines,ops=paint_lines.detect(trial,[])
    strong=[e for e in lines if e['family']=='longitudinal' and e['contrast']>.24 and 'isolated_stroke' not in e.get('flags',[])]
    traces=paint_tracks.track(trial,ops,strong)
    return sorted(k for k,v in traces.items() if any(t['observed_band_ft']>=14
                  and t['station_ft'][1]>=60 for t in v['tracks']))


def interior_search(scene,cache):
    """Last resort for missing curb pairs. No measured width or issued road."""
    if scene['roads']['flags']!=['no_paired_edges'] or scene['pavement'].any():return
    x,y,view=roads._grid(scene)
    frame=view.buffer(105,join_style='mitre')
    layers,land,_=roads._load(cache,frame)
    curb=layers['curb']
    near=sh.Point(scene['center'])
    keep=[g for g in roads._components(layers,frame) if g.distance(near)<28
          and g.intersection(view).area>1500 and
          g.boundary.intersection(view).intersection(curb.buffer(.12)).length>60]
    if not keep:return
    area=sh.union_all(keep).intersection(land)
    if area.intersection(view).area>.75*view.area:return
    missing=area.boundary.intersection(view).difference(curb.buffer(.12))
    inner=area.difference(missing.buffer(8)).intersection(view)
    sh.prepare(inner)
    inside=sh.contains_xy(inner,x[None,:],y[:,None]) & scene['valid']
    if inside.sum()*scene['step']**2<1200:return
    keys=_anchors(dict(scene,pavement=inside))
    if len(keys)<2:return
    scene.update(pavement=inside,search_only=inside)
    scene['roads'].update(search_only_ft2=round(float(inside.sum()*scene['step']**2),2),
                        anchor_arms=keys)
    scene['roads']['flags'].append('image_search_only')
