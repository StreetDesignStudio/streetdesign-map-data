"""Complete the R7 candidates once, then rescreen every changed footprint.

The full candidate in the scene is useful for dimensioning. Export the
inferred portions as removable polygons so a drawing cannot silently turn
a gap in the imagery into continuous observed paint.
"""
from collections import Counter
import shapely as sh
from shapely.geometry import shape
from placement import digest,require
import paint_curb_ties
import paint_inbound
import paint_joint_stop
import paint_row_consensus
import paint_stop_crossing
import paint_stop_search
from paint_stop_context import _curb,_frame
import paint_verify
import paint_transverse_evidence


def _check_envelope(sc,e):
    """Flag inconsistent derived pavement separately from a physical curb.

    Retain the original screen. Two positive sensors and six unobstructed
    curb rays warrant review only when the lane envelope is incomplete.
    """
    if 'stop_search' not in e or 'outside_pavement' not in e.get('issues',[]):return
    evidence=e.get('transverse_ridge',{})
    if (evidence.get('status')!='supported' or evidence.get('nonunique_response') or
            e['support']['laser']<.9 or e['support']['aerial']<.7 or
            'partial_curb_coverage' not in sc['roads'].get('flags',[])):return
    layers,land=sc.get('raw_road_context',({},None))
    poly=shape(e['geometry'])
    if land is None or not land.covers(poly) or not all(
            k in layers and poly.disjoint(layers[k]) for k in ('curb','sidewalk','parcel')):return
    arm=next(a for a in sc['arms'] if a['id']==e['arm'])
    frame=_frame(arm,e)
    if not frame:return
    mid,x,y,length,width,*_=frame
    rays=[_curb(sc,mid+y*t,d*x) for d in (-1,1) for t in (-width/2,0,width/2)]
    if any(v is None or v<length/2-.01 for v in rays):return
    e['stop_search']['road_conflict']=dict(derived_coverage=e['support']['on_pavement'],
        original_status=e['status'],clear_curb_rays_ft=[round(v,3) for v in rays],
        release_authorized=False)
    e['issues'].append('partial_mask_disagrees_with_physical_evidence')
    if 'movement_conflict' not in e['issues']:e['status']='unresolved'


def refine(scene,record,as_of,masks):
    require('stop_search_checks' not in record,'Start from the frozen pre-completion geometry')
    sc=dict(scene,flow=record['flow'])
    entities=record['entities']
    stops,log=paint_stop_search.recover(sc,entities)
    updates,ties=paint_curb_ties.refine(sc,entities+stops)
    record.update(stop_search_checks=log,curb_checks=ties)
    final=[updates.get(e['id'],e) for e in entities+stops]
    # Finish existing candidates first so a new proposal can never move
    # a prior stripe or silently cover an inferred tip on an adjacent leg.
    extra,checks_inbound=paint_inbound.recover(sc,final)
    record['inbound_checks']=checks_inbound
    if extra:
        extended,new_ties=paint_curb_ties.refine(sc,final+extra)
        ids={e['id'] for e in extra}
        ties.extend(row for row in new_ties if row['prior_id'] in ids)
        for e in extra:
            item=extended.get(e['id'],e)
            for log in checks_inbound:
                if log.get('id')==e['id']:log['id']=item['id']
            final.append(item)
    final,joint=paint_joint_stop.reconcile(sc,final,checks_inbound)
    final,consensus=paint_row_consensus.refine(sc,final)
    record.update(joint_stop_checks=joint,row_consensus_checks=consensus)
    bars,record['stop_crossing_checks']=paint_stop_crossing.recover(sc,final)
    final=final+bars
    if not (stops or ties or extra or bars or any('id' in c for c in joint+consensus)):
        return record,masks
    occupied=sh.STRtree([shape(e['geometry']) for e in final])
    guesses=record.get('pattern_hypotheses',[])
    blocked={e['id'] for e in guesses if occupied.query(shape(e['geometry']),predicate='intersects').size}
    for item in record.get('crossing_checks',[]):
        if item.get('id') in blocked:item['status']='occupied_after_curb_fit'
    checks,masks=paint_verify.review(sc,final,as_of)
    if 'search_only' in sc:
        masks['search_only']=sc['search_only']
        checks['search_only_ft2']=sc['roads']['search_only_ft2']
    signals=paint_transverse_evidence.measure(sc,final,checks['alignment'])
    for e in final:
        if e['id'] in signals:e['transverse_ridge']=signals[e['id']]
        _check_envelope(sc,e)
        if any(k in e for k in ('stop_search','curb_fit','independent_stop','joint_stop','row_consensus','stop_crossing')):
            require(not e['release_authorized'] and e['status'] in ('unresolved','contradicted'),
                    'Do not certify a fitted transverse candidate')
    record.update(entities=final,checks=checks,pattern_hypotheses=[e for e in guesses if e['id'] not in blocked])
    return record,masks


def pieces(entities):
    """Split candidates on their original end chords. Preserve prior tip IDs."""
    rows=[]
    for e in entities:
        fit=e.get('curb_fit')
        if not fit or not fit['inferred_parts']:
            rows.append(e)
            continue
        prior=shape(fit['prior_geometry'])
        parts=[prior]
        # Keep all endpoint additions separable, including any measured
        # companion tip on the opposite side of a mixed-evidence stripe.
        base=dict(e,id=fit['prior_id'],geometry=fit['prior_geometry'],
                  length_ft=fit['prior_length_ft'],completed_id=e['id'],role='prior_footprint')
        base.pop('curb_fit')
        for key in ('support','transverse_ridge','screening_score'):
            if key in base:base['completed_'+key]=base.pop(key)
        rows.append(base)
        for tip in fit['ends']:
            poly=shape(tip['geometry'])
            parts.append(poly)
            inferred=tip['basis']=='inferred_to_mapped_curb'
            family=('inferred_' if inferred else 'measured_')+e['family']+'_end'
            rows.append(dict(id=digest([e['id'],tip])[:24],arm=e['arm'],group=e['group'],
                        completed_id=e['id'],prior_id=fit['prior_id'],family=family,
                        status='inferred' if inferred else 'unresolved',role=tip['basis'],
                        width_ft=e['width_ft'],length_ft=tip['extension_ft'],geometry=tip['geometry'],
                        color='orange' if inferred else e.get('color','unknown'),
                        confidence=0. if inferred else e['confidence'],evidence=tip,
                        issues=['curb_end_review'],release_authorized=False))
        full=shape(e['geometry']);assembled=sh.union_all(parts)
        require(assembled.symmetric_difference(full).area<.001 and
                abs(sum(p.area for p in parts)-full.area)<.001,'Curb segmentation changed paint footprint')
    return rows


def totals(runs):
    checks=[c for r in runs.values() for c in r.get('stop_search_checks',[])]
    rows=[e for r in runs.values() for e in r['entities']]
    added=[e for e in rows if 'stop_search' in e]
    tied=[e for e in rows if 'curb_fit' in e]
    ends=[t for e in tied for t in e['curb_fit']['ends']]
    inbound=Counter(c['outcome'] for r in runs.values() for c in r.get('inbound_checks',[]))
    return dict(joint_stops=sum('joint_stop' in e for e in rows),
                challenged_arrows=sum(e.get('joint_stop',{}).get('basis')=='continuous_stripe_over_partial_arrow' for e in rows),
                realigned_bars=sum('row_consensus' in e for e in rows),
                bars_from_stops=sum('stop_crossing' in e for e in rows),
                search_from_stop=dict(Counter(c['outcome'] for r in runs.values() for c in r.get('stop_crossing_checks',[]))),
                independent_search=dict(inbound),search=dict(Counter(c['outcome'] for c in checks)),
                new_lines=len(added),legend=dict(Counter(e['stop_search']['legend']['kind'] for e in added)),
                tied_by_family=dict(Counter(e['family'] for e in tied)),
                ends_by_basis=dict(Counter(t['basis'] for t in ends)),
                max_center_gap_ft=max((t['remaining_gap_ft'] for t in ends),default=None),
                release_authorized=False)
