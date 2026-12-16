"""Rescreen private scene results and the connecting legs of paired junctions.

Upstream control, movement and road data remain source hypotheses. The private
output is an editable draft. A partial adjacent node never counts as a whole
additional intersection. Source rasters, scales and registrations stay fixed.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import cv2
import shapely as sh
from shapely.geometry import shape
import paint_compare,paint_companion,paint_linked_rows,paint_finish_ties
import paint_stop_cutback,paint_stroke_joint,paint_skew_rows,paint_channel11
import paint_scene,paint_roads,paint_reach,paint_verify,paint_transverse_evidence
import paint_run,paint_flow,paint_transverse_finish,paint_export
from delivery_history import safe_private
from placement import digest,file_digest,require,parse

HERE=Path(__file__).parent
def version():
    base=paint_run.snapshot()
    extra=('paint_companion','paint_linked_rows','paint_finish_ties','paint_skew_rows',
           'paint_stroke_joint','paint_stop_cutback','paint_channel11','paint_compound_scene','paint_export','paint_cadence')
    return dict(upstream=base,revision={k:file_digest(HERE/(k+'.py')) for k in extra})

def _read(p):return parse(p.read_bytes())

def restore(root,key,r,graph):
    src=root/'images'/key
    require(src.is_dir(),'Missing imagery')
    sc=paint_scene.load(key,root,graph,None,root/'grids')
    require(sc['source']==r['source'] and sc['center']==r['center'] and
            sc['registration']==r['registration'],'Mismatched imagery or reference system')
    sc.update(arms=r['arms'],flow=r['flow'])
    roads=root/'roads'
    road=paint_roads.reconstruct(sc,roads)
    sc.update(pavement=road.pop('pavement'),roads=road)
    paint_reach.interior_search(sc,roads)
    paint_reach.expand(sc,roads)
    layers,land,_=paint_roads._load(roads,paint_roads._grid(sc)[2].buffer(105,join_style='mitre'))
    sc.update(raw_road_context=(layers,land),mapped_curb=layers.get('curb',sh.Polygon()))
    paint_scene.calibrate(sc)
    sc['alignment']=r['checks']['alignment']
    return sc

def revise(sc,prior,as_of):
    before=prior['entities']
    require(not prior['release_authorized'] and not any(e['release_authorized'] for e in before),'Private input only')
    footprints={e['id']:e for e in before}
    peers=paint_companion.context(sc)
    extra=[a for peer in peers for a in peer['arms']]
    require(len(extra)==len({a['id'] for a in extra}),'Ambiguous adjacent arms')
    sc=dict(sc,arms=sc['arms']+extra)
    log={}
    es,log['adjacent_stops']=paint_companion.refine(sc,deepcopy(before))
    es,log['adjacent_rows']=paint_linked_rows.refine(sc,es)
    es,log['row_shape']=paint_skew_rows.refine(sc,es)
    es,log['line_contacts']=paint_stroke_joint.refine(sc,es)
    es,log['channelization']=paint_channel11.refine(sc,es)
    es,log['tip_decisions']=paint_finish_ties.refine(sc,es)
    es,log['cutbacks']=paint_stop_cutback.refine(sc,es)
    keep={e['id'] for e in es}
    require(len(keep)==len(es),'Duplicate geometry')
    checks,masks=paint_verify.review(sc,es,as_of)
    require(keep=={e['id'] for e in es} and checks['alignment']==sc['alignment'],'Reference drift')
    if 'search_only' in sc:checks['search_only_ft2']=sc['roads']['search_only_ft2']
    ridges=paint_transverse_evidence.measure(sc,es,checks['alignment'])
    # Recompute each transverse control against the final footprint. Preserve
    # the measured-only response separately from any curb projection.
    measured=[dict(e,id=e['curb_fit']['prior_id'],geometry=e['curb_fit']['prior_geometry'])
              for e in es if e.get('curb_fit') and e['id'] not in footprints]
    independent=paint_transverse_evidence.measure(sc,measured,checks['alignment'])
    for i,e in enumerate(es):
        if e['id'] in ridges:e['transverse_ridge']=ridges[e['id']]
        if e['id'] in footprints:
            old=footprints[e['id']]
            require(old['geometry']==e['geometry'] and e['arm']==old['arm'],'Rekeyed geometry required')
            es[i]=old
        else:
            if e.get('curb_fit'):
                e['curb_fit']['measured_screen']=independent[e['curb_fit']['prior_id']]
            require(not e['release_authorized'] and e['status']=='unresolved','Revised geometry must remain on hold')
            require(shape(e['geometry']).is_valid,'Invalid revision')
    # A revision may split a contact or remove a competing stripe. Preserve
    # all prior footprints, including unselected fragments, for reversibility.
    log['retired']=[e for e in before if e['id'] not in keep]
    log['new_ids']=sorted(keep-footprints.keys())
    log['companion_nodes']=[p['id'] for p in peers]
    log['supplemental_arms']=[a['id'] for a in extra]
    log['release_authorized']=False
    require({e['arm'] for e in before if e['family']=='limit_line'}<=
            {e['arm'] for e in es if e['family']=='limit_line'},'Lost prior limit stripe')
    require(len({e['arm'] for e in es if e['family']=='limit_line'})==sum(e['family']=='limit_line' for e in es),
            'Conflicting limit-line ownership')
    require(all(e['arm'] in {a['id'] for a in sc['arms']} for e in es),'Unassigned geometry')
    tree=sh.STRtree([shape(e['geometry']) for e in es])
    for i,e in enumerate(es):
        if e['id'] in footprints:continue
        g=tree.geometries[i]
        for j in tree.query(g,predicate='intersects'):
            if i!=j:require(g.intersection(tree.geometries[j]).area<.002,'New overlapping paint polygons')
    parent=prior['revision']
    result=dict(prior,arms=sc['arms'],entities=es,checks=checks,compound=log,parent_revision=parent,
        revision=digest([parent,log,es]),release_authorized=False)
    # Keep upstream logs and lane conclusions in their original context.
    result['operation_scope']=[a['id'] for a in prior['arms']]
    result['geometry_only_arms']=log['supplemental_arms']
    result['pattern_hypotheses']=[h for h in prior.get('pattern_hypotheses',[])
        if not tree.query(shape(h['geometry']),predicate='intersects').size]
    return result

def _worker(args):
    root,tag,r,keys,as_of,folder=args
    key=r['id'];cv2.setNumThreads(1)
    graph=_read(root/'graph.json')
    controls=_read(root/'controls.json')['arms']
    hints=paint_flow.bind(root/'graph.json',root/'controls.json',root/'network.json',
                         file_digest(root/'network.json'),as_of)
    sc=restore(root,key,r,graph)
    sc.update(graph=graph,processed=set(keys),companion_controls=controls,companion_hints=hints)
    result=revise(sc,r,as_of)
    paint_run.atomic_json(folder/(key+'.json'),result)
    return key,len(result['compound']['new_ids']),len(result['compound']['retired'])

def run(sources,out,workers):
    out=safe_private(out,sources[0][0])
    require(not out.exists(),'Use an empty new destination')
    out.parent.mkdir(exist_ok=True,parents=True)
    v=version()
    tasks=[];nodes=set();ref=None;inputs=[]
    for root,baseline in sources:
        prev=_read(baseline/'last-run.json')
        s=_read(baseline/prev['batch']/'summary.json')
        require(not prev['failed'] and not s['release_authorized'] and not s['verified_markings'],'Unusable source run')
        require(s['version']==v['upstream'],'Unmatched source producer')
        require(file_digest(root/'graph.json')==s['source_graph_sha256'],'Graph changed')
        require(file_digest(root/'network.json')==s['operating_context_sha256'],'Network changed')
        now=(s['source_graph_sha256'],s['as_of'],file_digest(root/'controls.json'),s['operating_context_sha256'])
        if ref:require(now==ref,'Inconsistent source vintages')
        ref=now
        rs=paint_compare.records(baseline)
        require(not nodes.intersection(rs),'Scene was submitted twice')
        nodes.update(rs)
        inputs.append(dict(batch=prev['batch'],summary_sha256=file_digest(baseline/prev['batch']/'summary.json')))
        tasks.extend((root,prev['batch'],r) for k,r in sorted(rs.items()))
    require(tasks,'Empty scene selection')
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage=Path(tmp);folder=stage/'output';folder.mkdir()
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for k,new,old in pool.map(_worker,[(*row,sorted(nodes),date.fromisoformat(ref[1]),folder) for row in tasks]):
                if new:print(k,new,old,flush=True)
        require(version()==v,'Source changed during batch')
        runs={k:_read(folder/(k+'.json')) for k in sorted(nodes)}
        peers=[n for r in runs.values() for n in r['compound']['companion_nodes']]
        require(not (set(peers)&nodes) and len(peers)==len(set(peers)),'Duplicate linked junction')
        features=[e for r in runs.values() for e in r['entities']]
        output=paint_transverse_finish.pieces(features)
        cad=paint_export.write(output,stage/'CAD')
        report=dict(version=v,inputs=inputs,sites=len(runs),companion_nodes=peers,verified=0,
          release_authorized=False,source=ref,classes=dict(Counter(e['family'] for e in features)),
          status=dict(Counter(e['status'] for e in features)),cad=cad,
          scene_hashes={k:file_digest(folder/(k+'.json')) for k in runs})
        paint_run.atomic_json(stage/'summary.json',report)
        stage.rename(out)
        print('Saved',len(runs),'scenes and',len(output),'private CAD entities')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pair',action='append',nargs=2,required=True,type=Path,metavar=('IMAGERY_ROOT','PRIOR_RUN'))
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--workers',type=int,default=3)
    args=p.parse_args()
    run(args.pair,args.out,args.workers)
