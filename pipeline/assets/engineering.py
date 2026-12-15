"""Private interpretation of LA existing conditions, upstream of inspection completion.

Priors direct searches. Never authorize paint, convert an occlusion to absence,
or infer a facility owner from the municipal polygon.
"""
from collections import Counter, defaultdict

import engineering_arrows
import engineering_controls
import engineering_patterns
import engineering_prior
from marking_review import filled
from placement import digest, require, known

# Subject-specific lookup, not a legal determination. See ENGINEERING.md for editions.
RULES={
    'curb': ('G3 G6 I5','Check both curb faces, median breaks, return tangencies and actual edge.'),
    'driveway': ('D1 G6','Trace each apron and its throat, sidewalk continuity and curb cuts.'),
    'ramp': ('I3 G6','Match each ramp and landing to the crossing it serves. Check paired and diagonal ramps.'),
    'red_curb': ('P2 S3','Trace changes in curb color separately from parking signs and effective hours.'),
    'crosswalk': ('I3 I4 I5','Measure individual landings, alignments, patterns, bar extents and colors. Compare opposite ends.'),
    'limit_line': ('I1 I2 I5','Identify the controlled lanes. Measure the actual bar, skew and crossing clearance.'),
    'lane_line': ('M4 M6 M9 I4','Resolve lane transitions and distinguish a stripe ending from a broken interval.'),
    'centerline': ('M4 M5 M6','Check flow directions, median openings and pairs through turn pockets and changes in line type.'),
    'arrow': ('M7 M8 I5','Resolve lane movement, direction, hand, repeat locations and footprint relative to the taper.'),
    'legend': ('M7 M8','Read exact words and direction, then associate each marking with its controlled movement.'),
    'bike_paint': ('M3 M7 M8','Separate a designated route from actual bike symbols, arrows, buffers and conflict paint.'),
    'bus_paint': ('M3 M8 P2','Check lane use, hours, legends and actual color extents separately from transit service.'),
    'yield_line': ('I5 M3','Distinguish yield triangles from stop lines and check slip-lane control.'),
    'hatching': ('M3 M9','Check painted limits, hatch direction and spacing at gores, medians and buffers.'),
    'other_paint': ('M3 I5','Inspect remaining pavement including school, railroad, loading and parking markings.'),
}
SHEETS={
    'limit_line':['CA 2026 3B.19','LADOT S-493.0'],
    'yield_line':['CA 2026 3B.19'],
    'arrow':['CA 2026 3B.23','CA 2026 Fig 3B-21(CA)','LADOT S-456.0'],
    'crosswalk':['LADOT S-481.0','LADOT S-481.1','LADOT S-490.0','LADOT S-493.0'],
}
OBSERVED={'limit_line':'has_stop_bar_observed','crosswalk':'has_crosswalk_observed',
          'centerline':'has_dycl_observed'}


def references(kind):
    codes,search=RULES[kind]
    return dict(profile=codes.split(),lookups=SHEETS.get(kind,[]),search=search,
                applicability='check_owner_and_edition',purpose='existing_conditions')


def acquisition(kind, control, model):
    """Order the next observations. Never combine correlated inputs into votes."""
    control_sensitive=kind in {'limit_line','yield_line','legend','arrow','crosswalk'}
    lane_sensitive=kind in {'centerline','lane_line','arrow','bike_paint','bus_paint','hatching'}
    w=model['aerial_effective_weight'] if model and lane_sensitive else None
    if control_sensitive and control['control'] in ('unknown','signal_context','mixed'):
        action='identify_controlled_movement'
    elif lane_sensitive and (not model or not model['aerial_observed_lanes']):
        action='obtain_lane_count'
    elif lane_sensitive and model['width_residual_ft']<0:
        action='remeasure_section'
    elif lane_sensitive and w < .65:
        # The pinned corridor model used .65 for the lane prior. With lower
        # effective image weight recheck from a different date/viewpoint first.
        action='replace_obscured_view'
    else:
        action='measure_in_both_views'
    return dict(action=action,inbound_deg=control['inbound_deg'],control=control['control'],
                lane_image_weight=w,source='historical_model' if model else 'no_unique_model')


def order(t):
    e=t.get('interpretation',{})
    q=e.get('acquisition',{})
    weight=q.get('lane_image_weight')
    # Work through each site in engineering dependency order, then investigate
    # contradictions and weakest image support within the same group.
    groups=(('curb','ramp','driveway'),('limit_line','yield_line','crosswalk'),
            ('centerline','lane_line'),('arrow','legend','hatching'),
            ('bike_paint','bus_paint','red_curb','other_paint'))
    return (next((i for i,g in enumerate(groups) if t.get('kind') in g),len(groups)),
            e.get('priority')!='reconcile',weight if weight is not None else -1,t['task_id'])


def compare_prior(t, prior, control, refs):
    """Treat historical detections and historical design expectations as distinct."""
    flags=set()
    kind=t['kind']
    if prior is None:
        return ['no_unique_prior']
    c=control['control']
    old=prior['approach_control']
    if c in ('stop','yield') and c!=old:
        flags.add('changed_control_hypothesis')
    if c=='signal_context' and old not in ('signal','ped_signal'):
        flags.add('check_separate_movements')
    if kind in OBSERVED:
        comparable=any(kind!='centerline' or refs[k]['attributes']['pattern']=='double_yellow'
                       for k in t['records'])
        if prior[OBSERVED[kind]] and not comparable:
            flags.add('old_detection_without_current_candidate')
        if comparable and not prior[OBSERVED[kind]]:
            flags.add('candidate_without_old_detection')
        if not prior[OBSERVED[kind]] and prior['occlusion_fraction']>0:
            flags.add('occlusion_limits_negative')
    if kind in ('lane_line','centerline','arrow','bike_paint','bus_paint','hatching'):
        if prior['width_residual_ft']<0:
            flags.add('model_overruns_width')
        if not prior['aerial_observed_lanes']:
            flags.add('no_aerial_lane_count')
        elif prior['aerial_observed_lanes']!=prior['fused_lanes']:
            flags.add('lane_counts_differ')
        if prior['one_way'] and kind=='centerline' and t['records']:
            flags.add('check_one_way_or_separation')
        if kind=='arrow' and prior['left_turn_pocket'] and not t['records']:
            flags.add('inspect_full_pocket_for_omission')
    return sorted(flags)


def adjacent_patterns(graph, prior):
    """Use neighboring approaches as change detectors, never as a source of paint."""
    result={}
    for key,p in graph['paths'].items():
        if not p['route']:
            continue
        a,b=p['ends']
        arms=graph['arms']
        models=[prior.get(x,{}).get('model') for x in (a,b)]
        eligible=(all(models) and not p['issues'] and arms[a]['node']!=arms[b]['node']
                  and all(arms[x]['paths']==[key] and engineering_controls.agrees(arms[x]['street'],p['route'])
                          and not graph['nodes'][arms[x]['node']]['issues'] for x in (a,b)))
        changes=[]
        if eligible:
            for field in ('one_way','divided_carriageway','bike_lane_sides','parking_lane_sides',
                          'fused_lanes','has_dycl_observed','curb_to_curb_ft'):
                if models[0][field]!=models[1][field]:
                    changes.append(field)
        result[key]=dict(arms=p['ends'],differences=changes,complete=False,
            state=('check_transition' if changes else 'check_intervening_changes') if eligible else 'unresolved',
            version=digest([p,models]),basis='historical_models_only')
    return result


def pattern_review(row,styles):
    """Only compare a single, reciprocal point link. A match grants no credit."""
    if not row.get('stroke_profile'):
        return None
    ids=row['agency_ids']
    if row['point_test']!='one_point_in_hull' or len(ids)!=1:
        return 'crossing_link_unresolved'
    pattern=styles.get(str(ids[0]),{}).get('pattern')
    layout=row['stroke_profile']['layout']
    if pattern not in {'Standard','Continental','Ladder'} or layout=='unresolved':
        return 'crossing_pattern_unresolved'
    if layout=='bars_only' and pattern=='Standard':
        return 'bars_vs_standard'
    if layout=='bars_only' and pattern=='Ladder':
        return 'ladder_edges_unseen'
    if layout=='pair_only' and pattern in {'Continental','Ladder'}:
        return 'crossing_bars_unseen'
    if (layout,pattern) in {('bars_only','Continental'),('pair_only','Standard')}:
        return 'compatible_layout_only'
    return 'crossing_pattern_unresolved'


def interpret(t, control, prior, lines, arrows, crossings, styles, changes, shared, refs):
    kind=t['kind']
    model=prior['model']
    code=control['control']
    lookup=references(kind)
    flags=set(compare_prior(t,model,control,refs))
    flags.update(t['flags'])
    if not t['records']:
        flags.add('check_omissions')
    if any(n in shared for n in t['records']):
        flags.add('assign_to_movement')
    if code=='mixed':
        flags.add('control_disagreement_or_separate_movement')
    if kind in ('limit_line','yield_line','legend','arrow','crosswalk'):
        if code=='unknown':
            flags.add('control_unresolved')
        if code=='signal_context':
            flags.add('signal_movement_unconfirmed')
        if code in ('stop','signal_context') and kind=='limit_line' and not t['records']:
            flags.add('inspect_stopping_location')
        if code=='yield' and kind=='limit_line' and t['records']:
            flags.add('check_yield_approach_conflict')
        if kind=='yield_line' and code in ('yield','mixed'):
            flags.add('inspect_yield_movement')
    related=[]
    for key in t['records']:
        if kind=='arrow':
            row=arrows[key]
            flags.update(row['flags'])
            related.append(row['version'])
        if kind in ('crosswalk','limit_line'):
            row=crossings['records'][key]
            if row['comparison']=='archive_only':
                flags.add('missing_from_comparison')
            if row['point_basis']:
                flags.add('measure_footprint')
            if row.get('pattern_review') not in (None,'compatible_layout_only'):
                flags.add(row['pattern_review'])
            related.append(row)
    if kind in ('centerline','lane_line','arrow','hatching','bike_paint','bus_paint'):
        flags.update(lines['flags'])
        if any(p['differences'] for p in changes):
            flags.add('verify_transition_before_extension')
        related.extend([lines['version'],changes])
    if kind in ('limit_line','crosswalk','ramp'):
        related.append(styles)
        if len(styles['types'])>1:
            flags.add('different_crossing_types_at_site')
    # Separate sources of information, not an uncalibrated average. No release score.
    priority='reconcile' if flags.intersection({
        'bars_vs_standard','ladder_edges_unseen','crossing_bars_unseen',
        'control_disagreement_or_separate_movement','missing_from_comparison',
        'changed_control_hypothesis','old_detection_without_current_candidate','inspect_stopping_location',
        'check_yield_approach_conflict','inspect_yield_movement','arrow_direction_changed',
        'crosses_curb_reference','shape_class_conflict','different_crossing_types_at_site',
        'model_overruns_width','check_one_way_or_separation','inspect_full_pocket_for_omission',
        'overlapping_records','verify_transition_before_extension'}) else 'inspect'
    acquire=acquisition(kind,control,model)
    return dict(flags=sorted(flags),priority=priority,acquisition=acquire,
        version=digest([t['fingerprint'],lookup,control['version'],prior['version'],
                        related,sorted(flags),priority,acquire]),rule=kind)


def judgment(t, review):
    """A disposition must address the current conflicts and alternatives with evidence."""
    e=t['interpretation']
    if not review:
        return 'no_decision'
    j=review.get('engineering')
    if not isinstance(j,dict) or j.get('version')!=e['version']:
        return 'stale_or_missing_context'
    fields=('owner','authority_basis','observed','alternative','reason','movement','checker')
    if not all(known(j.get(k)) and filled(j.get(k)) for k in fields) or not filled(review.get('reviewer')):
        return 'missing_basis'
    def label(value):
        return ' '.join(value.casefold().split())
    if (label(j['checker'])==label(review['reviewer'])
        or label(j['alternative'])==label(j['observed'])):
        return 'independent_check_required'
    reasons=j.get('addressed')
    if not isinstance(reasons,dict) or set(reasons)!=set(e['flags']) or not all(known(v) and filled(v) for v in reasons.values()):
        return 'unresolved_findings'
    if j.get('basis') not in ('field','dated_views','as_built_and_dated_views'):
        return 'unsupported_inference'
    if not isinstance(review.get('decisions'),dict):
        return 'missing_decisions'
    required='present' if 'confirm' in review['decisions'].values() else 'absent_on_arm'
    if j.get('finding')!=required:
        return 'finding_conflict'
    return 'documented'


def site_context(keys,crossings,styles):
    points={i:crossings['points'][i]['version'] for i in sorted(keys)}
    seen={i:styles[i] for i in points if i in styles}
    types=sorted({p['pattern'] for p in seen.values() if p['pattern'] and len(p['junctions'])==1})
    return dict(types=types,points=sorted(points),version=digest([points,seen]))


def assemble(cache,run,graph,tasks,refs,crossings,styles):
    comparisons=Counter()
    for row in crossings['records'].values():
        if row['kind']=='crosswalk':
            outcome=pattern_review(row,styles)
            if outcome:
                row['pattern_review']=outcome
                comparisons[outcome]+=1
    reports=engineering_prior.load(cache)
    prior,old=engineering_prior.bind(graph,reports)
    control=engineering_controls.audit(cache,run,graph)
    arrows=engineering_arrows.audit(cache,run,graph,tasks,refs)
    lines=engineering_patterns.audit(cache,run,graph,tasks,refs)
    paths=adjacent_patterns(graph,prior)
    near=defaultdict(list)
    for key,row in paths.items():
        for leg in row['arms']:
            if leg:
                near[leg].append(row)
    ids=defaultdict(list)
    for key,pt in crossings.get('points',{}).items():
        for site in pt['junctions']:
            ids[site].append(key)
    site_styles={}
    for n in graph['nodes']:
        site_styles[n]=site_context(ids[n],crossings,styles)
    use=Counter(k for t in tasks for k in t['records'])
    shared={k for k,n in use.items() if n>1}
    for t in tasks:
        a=t['leg_id']
        t['interpretation']=interpret(t,control[a],prior[a],lines[a],arrows,crossings,
                                       site_styles[t['junction_id']],near[a],shared,refs)
    require(len(lines)==len({t['leg_id'] for t in tasks}) and set(control)==set(graph['arms']),
            'Incomplete approach analysis')
    streams=dict(control=control,prior=prior,legacy_site=old,arrow=arrows,pattern=lines,
                 site_style=site_styles,agency_style=styles,continuity=paths,
                 criterion={k:references(k) for k in RULES})
    summary=dict(controls=dict(Counter(v['control'] for v in control.values())),
        prior=dict(Counter(v['status'] for v in prior.values())),legacy_sites=len(old),
        weights={k:r['source_weights'] for k,r in reports.items()},
        width_conflicts=sum(bool(v['model'] and v['model']['width_residual_ft']<0) for v in prior.values()),
        patterns=len(lines),three_hits=sum(bool(v['continuous_ids']) for v in lines.values()),
        membership_changes=sum('section_membership_change' in v['flags'] for v in lines.values()),
        crossing_layouts=dict(comparisons),
        styles=dict(Counter(v['pattern'] for v in styles.values() if v['pattern'])),
        comparison_paths=dict(Counter(v['state'] for v in paths.values())),
        arrows=len(arrows),drawn=sum(v['fit'] is not None for v in arrows.values()),
        changed_arrows=sum('arrow_direction_changed' in v['flags'] for v in arrows.values()),
        matched_shape=sum(bool(v['fit'] and v['fit']['best_kind']==v['arrow_kind']) for v in arrows.values()),
        style_count=sum(bool(v['pattern']) for v in styles.values()),
        varied_styles=sum(len(row['types'])>1 for row in site_styles.values()),
        next_actions=dict(Counter(t['interpretation']['acquisition']['action'] for t in tasks)),
        no_lane_count=sum(bool(v['model'] and not v['model']['aerial_observed_lanes']) for v in prior.values()),
        priorities=dict(Counter(t['interpretation']['priority'] for t in tasks)),
        issues=dict(Counter(k for t in tasks for k in t['interpretation']['flags'])),
        rules={k:references(k) for k in RULES})
    return streams,summary
