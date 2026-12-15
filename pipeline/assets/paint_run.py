"""Private batch reconstruction from co-registered USGS intensity and USDA aerial imagery."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory, NamedTemporaryFile
from time import perf_counter
import sys
import cv2
import numpy as np
import pyproj
import scipy
import shapely
from delivery_history import safe_private
from placement import day, digest, encode, parse, file_digest, require
import engineering_controls
import paint_arrows
import paint_crossings
import paint_export
import paint_movements
import paint_lines
import paint_reach
import paint_roads
import paint_scene
import paint_verify
import paint_thin
import paint_storage
import paint_carriageway
import paint_sides
import paint_fit
import paint_direction
import paint_bar_recovery
import paint_pattern
import paint_joint
import paint_transverse_finish
import paint_endfill
import paint_skew
import paint_bar_ends
import paint_row_fit
import paint_fullrow
import paint_flow
import paint_intervals
import paint_tracks
import paint_limits
import paint_limit_recovery
import paint_arrow_recovery
import paint_residual_crossings

HERE=Path(__file__).parent
MODULES=('engineering','paint_movements','paint_scene','paint_crossings','paint_lines','paint_arrows','paint_roads','paint_reach',
         'paint_thin','paint_storage','paint_carriageway','paint_sides',
         'paint_arrow_recovery','paint_limit_recovery','paint_transverse_evidence',
         'paint_inbound','paint_joint_stop','paint_row_consensus','paint_stop_crossing','paint_stop_search','paint_stop_legend','paint_curb_ties','paint_transverse_finish',
         'paint_pattern','paint_joint','paint_row_datum','paint_row_completion','paint_stop_context',
         'paint_skew','paint_endfill','paint_bar_ends','paint_row_fit','paint_fullrow',
         'paint_fit','paint_bar_recovery','paint_direction','paint_flow','paint_limits','paint_tracks','paint_residual_crossings','paint_verify','paint_run','engineering_controls','engineering_arrows')


def snapshot():
    return dict(code={k:file_digest(HERE/(k+'.py')) for k in MODULES},
                templates=file_digest(HERE/'engineering_arrow_templates.json'),
                runtime=[sys.version.split()[0],cv2.__version__,np.__version__,
                         scipy.__version__,shapely.__version__,pyproj.__version__])


def atomic_json(path, data):
    path=Path(path)
    with NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(encode(data)+b'\n')
    Path(f.name).replace(path)


def connection_checks(graph, runs):
    """Compare actual end sections. Never extend endpoints across unobserved pavement."""
    records={}
    for key,path in graph['paths'].items():
        if not path.get('route'):
            continue
        ends=path['ends']
        stations=[]
        for arm in ends:
            if arm is None:continue
            node=graph['arms'][arm]['node']
            if node not in runs:continue
            rec=runs[node]
            op=rec['operations'][arm]
            sections=op['sections']
            stations.append(dict(arm=arm,source_revision=rec['revision'],
                curb_ft=rec['roads']['arms'][arm].get('width_ft'),
                last_band_section=sections[-1] if sections else None,
                tapers=op['tapers']))
        if not stations:continue
        reasons=['intervening_pavement_unverified','end_approvals_missing']
        if len(stations)!=2:
            reasons.append('missing_end')
        elif not all(r['last_band_section'] for r in stations):
            reasons.append('missing_section')
        else:
            a,b=[r['last_band_section'] for r in stations]
            if a['bounded_bands']!=b['bounded_bands']:
                reasons.append('change_in_observed_bands')
        records[key]=dict(ends=stations,extent_ft=path['ft'],holds=reasons,
                          connections_drawn=0,release_authorized=False)
    return records


def infer(scene, as_of):
    # The complete road mask is retained for the omission audit, including sensor gaps.
    calibration=paint_scene.calibrate(scene)
    patterns=[]
    crossings=paint_crossings.detect(scene)
    lines,ops=paint_lines.detect(scene,crossings)
    extra=paint_residual_crossings.detect(scene,crossings) if 'intensity' in scene else []
    if 'intensity' in scene:
        extra.extend(paint_bar_recovery.detect(scene,crossings+extra))
        extra.extend(paint_fullrow.detect(scene,crossings+extra))
        paint_pattern.identify(scene,crossings+extra)
        additions,patterns=paint_pattern.search(scene,crossings+extra,scene.get('mapped_curb',shapely.Polygon()))
        extra.extend(additions)
    conflicts=paint_residual_crossings.competing(lines,extra)
    if conflicts:
        # Re-measure from the pixels before constructing tracks. A former lane
        # stripe continuing beyond a crossing may still have usable support.
        lines,ops=paint_lines.detect(scene,crossings+extra)
        require(not paint_residual_crossings.competing(lines,extra),'Residual paint double assignment')
    if 'intensity' in scene:paint_fit.regularize(scene,lines,crossings+extra)
    # Orphan strokes remain available to the verifier and candidate export.
    # They cannot support a lane, block an arrow, or claim a traffic use.
    tied=[e for e in lines if 'isolated_stroke' not in e.get('flags',[])]
    arrows=paint_arrows.detect(scene,tied,ops)
    entities=crossings+tied+arrows
    traces=paint_tracks.track(scene,ops,entities)
    movement=paint_movements.interpret(scene,ops,entities)
    for e in entities:
        if e['family']=='arrow':
            e.update(paint_movements.arrow_context(movement[e['arm']],e))
    # Suppress duplicated strokes. Secondary classes cannot create a directed lane.
    if 'intensity' in scene:
        entities.extend(extra)
        entities.extend(paint_limits.detect(scene,entities,traces))
        entities.extend(e for e in lines if 'isolated_stroke' in e.get('flags',[]))
        # Additional shapes can explain a residual, never establish lane use.
        entities.extend(paint_limit_recovery.recover(scene,entities,traces))
        entities.extend(paint_arrow_recovery.recover(scene,entities,ops))
        paint_pattern.identify(scene,entities)
        revised=paint_endfill.refine(scene,entities)
        entities=[revised.get(e['id'],e) for e in entities]
        skewed=paint_skew.refine(scene,entities)
        entities=[skewed.get(e['id'],e) for e in entities]
        longer=paint_bar_ends.refine(scene,entities)
        entities=[longer.get(e['id'],e) for e in entities]
        # Freeze the unregularized footprint ID before the row changes it.
        paint_pattern.identify(scene,entities)
        aligned=paint_row_fit.refine(scene,entities)
        entities=[aligned.get(e['id'],e) for e in entities]
    checks,masks=paint_verify.review(scene,entities,as_of)
    if 'search_only' in scene:
        masks['search_only']=scene['search_only']
        checks['search_only_ft2']=scene['roads']['search_only_ft2']
    # A length change must not imply an extra permitted movement.
    quarantined={'isolated_stroke','arrow_recovery','limit_recovery','observed_endfill',
                 'observed_bar_endfill','measured_skew_extension','whole_row_recovery','measured_pattern_fill'}
    context=[e for e in entities if not quarantined.intersection(e.get('flags',[]))]
    flow=paint_flow.resolve(scene,traces,movement,context)
    if 'intensity' in scene:
        thin=paint_thin.check(scene,entities,checks['alignment'])
        for e in entities:
            if e['id'] in thin:e['thin']=thin[e['id']]
        paint_sides.attach(scene,flow,context)
        separators=paint_carriageway.analyze(scene,context,flow)
        storage=paint_storage.analyze(scene,context,flow)
        for k,arm in flow.items():
            arm['carriageway']=separators[k]
            arm['storage']=storage[k]
        directions=paint_direction.analyze(scene,context,flow)
        for k,arm in flow.items():arm['directions']=directions[k]
    record=dict(entities=entities,operations=ops,checks=checks,calibration=calibration,
                movement=movement,flow=flow,patterns=patterns,competing_line_fits=conflicts)
    if 'intensity' in scene:
        record,masks=paint_joint.refine(scene,record,as_of)
        return paint_transverse_finish.refine(scene,record,as_of,masks)
    return record,masks


def run_one(scene, root, out, as_of, version, ground):
    road=paint_roads.reconstruct(scene,root/'roads')
    scene.update(pavement=road.pop('pavement'),roads=road)
    paint_reach.interior_search(scene,root/'roads')
    require(scene['pavement'].any(),'unresolved_road_boundary')
    paint_reach.expand(scene,root/'roads')
    # The road snapshot includes only relevant source pages and the fitted road envelope.
    revision=digest([scene['id'],version,str(as_of),scene['node'],scene['arms'],scene['source'],
                     scene['registration'],road,ground])
    folder=out/'cache'/revision
    if not folder.exists():
        # Use the original municipal curb, never a clipped analysis boundary.
        frame=paint_roads._grid(scene)[2].buffer(105,join_style='mitre')
        layers,land,_=paint_roads._load(root/'roads',frame)
        scene['raw_road_context']=(layers,land)
        scene['mapped_curb']=layers.get('curb',shapely.Polygon())
        result,masks=infer(scene,as_of)
        result.update(id=scene['id'],center=scene['center'],arms=scene['arms'],roads=road,
                      source=scene['source'],registration=scene['registration'],ground=ground,
                      release_authorized=False,revision=revision)
        with TemporaryDirectory(dir=out/'cache') as tmp:
            work=Path(tmp)/'record'
            work.mkdir()
            np.savez_compressed(work/'coverage.npz',**masks)
            atomic_json(work/'result.json',result)
            atomic_json(work/'hashes.json',{n:file_digest(work/n) for n in ('result.json','coverage.npz')})
            work.rename(folder)
        cached=False
    else:
        cached=True
    hashes=parse((folder/'hashes.json').read_bytes())
    require(hashes=={n:file_digest(folder/n) for n in ('result.json','coverage.npz')},
            'Changed cached output')
    result=parse((folder/'result.json').read_bytes())
    require(result['revision']==revision and result['id']==scene['id'] and
            result['release_authorized'] is False,'Incorrect scene cache identity')
    return result,cached


def score(runs,ref):
    """Reader labels describe visible repeated bands on an arm, not survey ground truth."""
    counts=Counter()
    offsets=[]
    predictions={}
    for site,sha in ref['sources'].items():
        record=runs.get(site)
        if not record:continue
        require(record['source']['intensity']['sha256']==sha,'Label image changed')
        for a in record['arms']:
            k=a['id']
            bars=[e for e in record['entities'] if e['family']=='crosswalk_bar' and e['arm']==k]
            predictions[k]=bool(bars)
            label=ref['arms'][k]
            if label['visible_bands'] is None:
                counts['unknown']+=1
                continue
            counts[{(True,True):'tp',(True,False):'fn',(False,True):'fp',(False,False):'tn'}
                   [label['visible_bands'],bool(bars)]]+=1
            if bars and label.get('visual_center_px'):
                pos=np.asarray(label['visual_center_px'])
                ref_center=np.asarray(record['center'])+((pos+.5)/ref['size']-.5)*801*.4*[1,-1]
                found=np.mean([shapely.geometry.shape(e['geometry']).centroid.coords[0] for e in bars],axis=0)
                offsets.append(float(np.linalg.norm(found-ref_center)))
    counts['missing']=len(set(ref['arms'])-set(predictions))
    def rate(n):return counts['tp']/n if n else None
    # Entire unprocessed legs stay visible as missing, even on a no-detection run.
    return dict(counts={k:counts[k] for k in ('tp','fp','fn','tn','unknown','missing')},
        predictions=predictions,precision=rate(counts['tp']+counts['fp']),
        recall=rate(counts['tp']+counts['fn']),median_visual_center_error_ft=
        round(float(np.median(offsets)),2) if offsets else None,center_pairs=len(offsets),
        target='visible repeated-bar group by leg in the reference intensity image')


def run(args):
    graph=parse(args.graph.read_bytes())
    controls={}
    if args.controls or args.controls_sha256:
        require(args.controls and args.controls_sha256 and not args.cache and not args.run and
                file_digest(args.controls)==args.controls_sha256,'Unpinned or competing control data')
        snapshot_controls=parse(args.controls.read_bytes())
        require(snapshot_controls['graph']==file_digest(args.graph),'Controls belong to a different graph')
        controls=snapshot_controls['arms']
        require(set(controls)==set(graph['arms']),'Mismatched approach controls')
    elif args.run or args.cache:
        require(args.run and args.cache,'Provide the matching baseline run and cache')
        controls=engineering_controls.audit(args.cache,args.run,graph)
    hints=paint_flow.bind(args.graph,args.controls,args.context,args.context_sha256,args.as_of)
    out=safe_private(args.out,args.root)
    (out/'cache').mkdir(parents=True,mode=0o700,exist_ok=True)
    cv2.setNumThreads(1)
    keys=sorted(args.junction or [p.name for p in (args.root/'images').iterdir() if p.is_dir()])
    require(keys and len(keys)==len(set(keys)),'Empty or duplicate request')
    version=snapshot()
    started=perf_counter()
    runs={};failed={};elapsed={};reused=[]
    for key in keys:
        t=perf_counter()
        try:
            require(graph['nodes'][key]['kind']=='junction','Topology must be resolved first')
            scene=paint_scene.load(key,args.root,graph,controls,args.grids)
            for arm in scene['arms']:arm.update(hints.get(arm['id'],{}))
            ground=args.root/'ground'/(key+'.json')
            evidence=parse(ground.read_bytes()) if ground.exists() else None
            if evidence:
                require(evidence['junction_id']==key and evidence['release_authorized'] is False,
                        'Wrong ground coverage')
            result,cached=run_one(scene,args.root,out,args.as_of,version,evidence)
            runs[key]=result
            if cached:reused.append(key)
            print(key,'reused' if cached else 'reconstructed',len(result['entities']),flush=True)
        except (OSError,ValueError,KeyError,cv2.error) as exc:
            failed[key]=str(exc)[:200]
            print(key,'held',failed[key],flush=True)
        elapsed[key]=round(perf_counter()-t,3)
    require(snapshot()==version,'Producer code changed during reconstruction. Re-run.')
    records=[e for r in runs.values() for e in r['entities']]
    connections=connection_checks(graph,runs)
    candidate_arms={e['arm'] for e in records}
    evaluated_arms={a['id'] for r in runs.values() for a in r['arms']}
    ground_counts=Counter(((r['ground'] or {}).get('arms',{}).get(a['id'],{}).get('status','not_available'))
                          for r in runs.values() for a in r['arms'])
    intervals=paint_intervals.collection(runs)
    suggested=paint_joint.inference(runs)
    # Keep operating intervals in a sidecar, outside the paint exchange set.
    summary=dict(patterns=paint_pattern.totals(runs),joint=paint_joint.totals(runs),
        transverse=paint_transverse_finish.totals(runs),inferred_digest=digest(suggested),
        lane_intervals=dict(polygons=len(intervals['features']),digest=digest(intervals),
                 exporter=file_digest(HERE/'paint_intervals.py')),approaches_with_candidates=len(evaluated_arms & candidate_arms),ground_counts=dict(ground_counts),
        requested=len(keys),processed=len(runs),failed=failed,
        graph_junctions=sum(n['kind']=='junction' for n in graph['nodes'].values()),
        version=version,as_of=str(args.as_of),source_graph_sha256=file_digest(args.graph),
        sites={k:r['revision'] for k,r in runs.items()},approaches=sum(len(r['arms']) for r in runs.values()),
        classes=dict(Counter(r['family'] for r in records)),states=dict(Counter(r['status'] for r in records)),
        flags=dict(Counter(reason for r in records for reason in r['issues'])),
        coverage_ft2={key:round(sum(r['checks'][key] for r in runs.values()),2) for key in
                      ('pavement_ft2','paired_examined_ft2','aerial_examined_ft2','unknown_ft2','aerial_residual_ft2','aerial_tentative_only_ft2')},
        residual_clusters={role:sum(len(r['checks']['unexplained_'+role]) for r in runs.values())
                           for role in ('aerial','laser')},
        competing_line_fits=sum(len(r['competing_line_fits']) for r in runs.values()),
        operating_context_sha256=args.context_sha256,
        search_only_ft2=round(sum(r['checks'].get('search_only_ft2',0) for r in runs.values()),2),
        scenes_without_curb_pairs=sorted(k for k,v in runs.items()
                                         if 'image_search_only' in v['roads'].get('flags',[])),
        fits=paint_fit.totals(records),
        direction_hypotheses=paint_direction.totals(v['directions'] for r in runs.values()
                                                    for v in r['flow'].values() if 'directions' in v),
        sides=paint_sides.totals(runs),
        separation=paint_carriageway.totals(v['carriageway'] for rec in runs.values()
                                      for v in rec['flow'].values() if 'carriageway' in v),
        storage={k:sum(len(v['storage'][k]) for r in runs.values() for v in r['flow'].values()
                      if 'storage' in v) for k in ('open_turn_bands','pockets','tapers')},
        flow=paint_flow.totals(v for rec in runs.values() for v in rec['flow'].values()),
        operational={key:sum(len(op[key]) for r in runs.values() for op in r['operations'].values())
                     for key in ('lane_bands','tapers','pockets','channelization')},
        named_connections=len(connections),verified_markings=0,release_authorized=False,
        release_holds=['unsettled_geometric_accuracy','requires_independent_review','coverage_not_complete'])
    if args.reference:
        summary.update(reference_sha256=file_digest(args.reference),evaluation=score(runs,parse(args.reference.read_bytes())))
    import paint_inferred_bars
    stamp=digest([file_digest(HERE/'paint_inferred_bars.py'),summary,connections,file_digest(HERE/'paint_export.py'),file_digest(HERE/'paint_cadence.py')])
    target=out/stamp
    if records:
        exchange=paint_transverse_finish.pieces(records)
        if not target.exists():
            with TemporaryDirectory(dir=out) as tmp:
                draft=Path(tmp)/'export'
                draft.mkdir()
                summary['cad']=paint_export.write(exchange,draft)
                summary['inferred_cad']=paint_inferred_bars.write(runs,draft)
                atomic_json(draft/'lane-intervals.geojson',intervals)
                atomic_json(draft/'inferred-slots.geojson',suggested)
                atomic_json(draft/'connections.json',connections)
                atomic_json(draft/'summary.json',summary)
                draft.rename(target)
        else:
            summary['cad']=paint_export.verify(exchange,target)
            summary['inferred_cad']=paint_inferred_bars.verify(runs,target)
            require(digest(parse((target/'inferred-slots.geojson').read_bytes()))==digest(suggested) and
                    digest(parse((target/'lane-intervals.geojson').read_bytes()))==digest(intervals) and
                    parse((target/'connections.json').read_bytes())==connections and
                    parse((target/'summary.json').read_bytes())==summary,'Changed batch')
    log=dict(batch=stamp if records else None,wall_seconds=round(perf_counter()-started,3),
             reused=reused,scene_seconds=elapsed,failed=failed,release_authorized=False)
    atomic_json(out/'last-run.json',log)
    print('Private results',target if records else 'no geometry',flush=True)
    return summary,log


def arguments(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('graph','root','out'):p.add_argument(k,type=Path)
    p.add_argument('--controls-sha256')
    p.add_argument('--context-sha256')
    for k in ('cache','run','reference','controls','context'):p.add_argument('--'+k,type=Path)
    p.add_argument('--grids',type=Path)
    p.add_argument('--junction',action='append')
    p.add_argument('--as-of',required=True,type=day)
    return p.parse_args(argv)


if __name__=='__main__':
    summary,log=run(arguments())
    if summary['failed'] or not log['batch']:sys.exit(2)
