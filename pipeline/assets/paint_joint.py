"""Final geometric pass, after the lane and direction hypotheses are frozen.

Revisions never vote for the operating context that was used to fit them.
Refresh both aerial and laser checks on the actual exchanged footprints.
"""
from collections import Counter
import shapely as sh
from placement import TO_LL, require
import paint_pattern
import paint_row_datum
import paint_row_completion
import paint_stop_context
import paint_verify
import paint_transverse_evidence


def refine(scene,record,as_of):
    require('crossing_checks' not in record,'Recompute from the pre-joint detector')
    original=record['entities']
    revised=paint_row_datum.refine(scene,original)
    entities=[revised.get(e['id'],e) for e in original]
    paint_pattern.identify(scene,entities)
    extra,guesses,log=paint_row_completion.recover(scene,entities)
    entities.extend(extra)
    updates,stop_checks=paint_stop_context.refine(dict(scene,flow=record['flow']),
                [dict(e,status='contradicted') if e.get('crossing_fit',{}).get('mask_conflict') else e
                 for e in entities])
    entities=[updates.get(e['id'],e) for e in entities]
    # Suppress a spacing-only hypothesis if the final stop line or another
    # mark occupies it. These shapes cannot explain residual paint.
    occupied=sh.STRtree([sh.geometry.shape(e['geometry']) for e in entities])
    blocked={e['id'] for e in guesses if occupied.query(
        sh.geometry.shape(e['geometry']),predicate='intersects').size}
    for item in log:
        if item.get('id') in blocked:item['status']='occupied_after_stop_fit'
    guesses=[e for e in guesses if e['id'] not in blocked]
    checks,masks=paint_verify.review(scene,entities,as_of)
    if 'search_only' in scene:
        masks['search_only']=scene['search_only']
        checks['search_only_ft2']=scene['roads']['search_only_ft2']
    for e in entities:e.pop('transverse_ridge',None)
    signals=paint_transverse_evidence.measure(scene,entities,checks['alignment'])
    for e in entities:
        if e['id'] in signals:e['transverse_ridge']=signals[e['id']]
    record.update(entities=entities,checks=checks,crossing_checks=log,stop_checks=stop_checks,
                  pattern_hypotheses=guesses)
    return record,masks


def inference(runs):
    """Keep the legacy sidecar current, including only remaining hypotheses."""
    features=[]
    for site,rec in sorted(runs.items()):
        if 'pattern_hypotheses' not in rec:
            features.extend(paint_pattern.inference({site:rec})['features'])
            continue
        for e in rec['pattern_hypotheses']:
            poly=sh.geometry.shape(e['geometry'])
            geo=sh.transform(sh.orient_polygons(poly),TO_LL,interleaved=False)
            props={k:e[k] for k in ('arm','group','family','status','pitch_ft','release_authorized')}
            props.update(site=site,anchors=e['crossing_fit']['anchors'],basis='interior_spacing_only',
                         conflict='insufficient_direct_support')
            features.append(dict(type='Feature',geometry=sh.geometry.mapping(geo),
                                 id=e['id'],properties=props))
    return dict(type='FeatureCollection',features=features,release_authorized=False)


def totals(runs):
    stops=[a for r in runs.values() for a in r.get('stop_checks',[])]
    rows=[e for r in runs.values() for e in r['entities'] if 'datum_fit' in e]
    return dict(completion=paint_row_completion.totals(runs),datum_bars=len(rows),
                datum_groups=len({(e['arm'],e['group']) for e in rows}),
                stop_outcomes=dict(Counter(a['outcome'] for a in stops)),
                near_crossing=sum(bool(s.get('crossing')) for s in stops),
                release_authorized=False)
