"""Private operational hypotheses from geometry. No signal phase, right of way or permission inference."""
from math import cos, radians, sin


def _receivers(arm,arms,roads):
    """Clockwise from inbound travel. Overlapping bins deliberately retain skew alternatives."""
    choices={k:[] for k in ('left','through','right')}
    for other in sorted(arms,key=lambda a:a['id']):
        key=other['id']
        if key==arm['id']:
            continue
        turn=(other['outbound_deg']-arm['outbound_deg'])%360-180
        for kind,target in [('left',-90),('through',0),('right',90)]:
            if abs(turn-target)<=55:
                road=roads.get(key,{})
                choices[kind].append(dict(arm=key,deflection_deg=round(turn,2),
                    width_ft=road.get('width_ft'),open_ft=road.get('open_ft')))
    return choices


def _section(road,s):
    rows=[r for r in road.get('sections',[]) if abs(r['station_ft']-s)<=3]
    return min(rows,key=lambda r:(abs(r['station_ft']-s),r['station_ft']),default={})


def _station(scene,arm,feature):
    geom=feature['geometry']
    coords=geom['coordinates']
    if geom['type']=='Polygon':
        coords=coords[0][:-1]
    x,y=scene['center']
    a=radians(arm['outbound_deg'])
    return sum((u-x)*sin(a)+(v-y)*cos(a) for u,v in coords)/len(coords)


def _arm(scene,arm,ops,features,roads):
    key=arm['id']
    road=roads.get(key,{})
    choices=_receivers(arm,scene['arms'],roads)
    control=arm.get('control','unknown')
    flags=set(ops.get('flags',[]))
    conflicts=set()
    alternatives=set()
    bars=[_station(scene,arm,e) for e in features if e['family']=='limit_line']
    crossings=[_station(scene,arm,e) for e in features if e['family'] in ('crosswalk_edge','crosswalk_bar')]
    at=max(bars or crossings,default=None)
    face=_section(road,at) if at is not None else {}
    if not face:
        flags.add('throat_width_unresolved')
    if len(bars)>1 or (bars and crossings and min(bars)<min(crossings)):
        conflicts.add('transverse_order_or_multiple_stops')
        alternatives.update(['staggered_stop_positions','separately_controlled_channel','wrong_stripe_class'])
    if control in (None,'unknown','mixed','signal_context'):
        flags.add('movement_control_unresolved')
    if control in ('stop','signal_context') and not bars:
        flags.add('limit_line_search_open')
    if control=='yield' and bars:
        conflicts.add('yield_and_limit_line')
        alternatives.update(['separate_yield_movement','different_control_edition'])
    if ops.get('channelization'):
        alternatives.add('channelized_turn_or_painted_island')
    if 'divided_section' in road.get('flags',[]):
        alternatives.add('split_carriageway')
    # Throat and control conflicts cannot yet be scoped to a specific movement.
    # Never reuse the growing arm summary as an individual arrow's input.
    shared_conflicts=conflicts.copy()
    shared_alternatives=alternatives.copy()
    assignments={}
    arrows=[]
    for e in sorted((e for e in features if e['family']=='arrow'),key=lambda e:e['group']):
        s,q=e['station_ft'],e['offset_ft']
        kinds=set(e['arrow_kind'].split('-'))
        cues=set(e.get('flags',[]))
        issues=shared_conflicts.copy()
        options=shared_alternatives.copy()
        if 'outbound_heading' in cues:
            issues.add('outbound_arrow_on_inbound_search')
            options.add('outbound_or_reversible_lane')
        if 'line_overlap' in cues:
            issues.add('glyph_crosses_delineation')
        if 'movement_conflict' in cues:
            issues.add('movement_context_disagrees')
        section=_section(road,s)
        if not section:
            cues.add('section_unresolved')
        elif not any(a<=q<=b for a,b in section['intervals_ft']):
            issues.add('arrow_outside_open_pavement')
        lanes=[row['groups'] for row in ops.get('lane_bands',[])
               if row['station_ft'][0]<=s<=row['station_ft'][1]
               and abs(row['offset_ft']-q)<.33*row['width_ft']]
        if 'lane_groups' in e and sorted(e['lane_groups'])!=sorted(lanes):
            issues.add('lane_assignment_disagrees')
        if len(lanes)!=1:
            cues.add('unresolved_lane')
            if lanes:
                issues.add('multiple_lane_assignments')
        pocket=any(p['groups'] in lanes and p['station_ft'][0]<=s<=p['station_ft'][1]
                   for p in ops.get('pockets',[]))
        if pocket and 'through' in kinds:
            issues.add('through_arrow_in_converging_band')
            options.update(['shared_turn_lane','lane_transition','auxiliary_lane'])
        if 'outbound_heading' not in cues:
            for kind in sorted(kinds):
                legs=choices.get(kind,[])
                if not legs:
                    issues.add(kind+'_receiver_missing')
                    options.update(['offset_leg_or_driveway','unmapped_connection','glyph_class_error'])
                elif len(legs)>1:
                    cues.add(kind+'_receiver_ambiguous')
                    options.add('split_or_skewed_receiver')
                elif not legs[0]['width_ft']:
                    cues.add(kind+'_receiver_width_unknown')
                elif 35<=abs(legs[0]['deflection_deg'])<=55:
                    cues.add('skewed_receiver')
            if len(lanes)==1:
                assignments.setdefault(tuple(lanes[0]),set()).add(e['arrow_kind'])
        arrows.append(dict(group=e['group'],kind=e['arrow_kind'],lane_groups=lanes,
            pocket_overlap=pocket,flags=sorted(cues),conflicts=issues,alternatives=options))
    disputed={lane for lane,kinds in assignments.items() if len(kinds)>1}
    for row in arrows:
        if any(tuple(lane) in disputed for lane in row['lane_groups']):
            row['conflicts'].add('same_lane_different_arrows')
            row['alternatives'].update(['movement_change_along_lane','shared_or_time_specific_lane','glyph_class_error'])
        conflicts.update(row['conflicts'])
        alternatives.update(row['alternatives'])
        row['conflicts']=sorted(row['conflicts'])
        row['alternatives']=sorted(row['alternatives'])
    if ops.get('pockets') and not any(e['pocket_overlap'] for e in arrows):
        flags.add('pocket_without_linked_arrow')
        alternatives.update(['unmarked_turn_storage','merge_or_drop','painted_buffer'])
    if not arrows:
        flags.add('arrow_search_unresolved')
    throat=dict(limit_stations_ft=sorted(round(v,2) for v in bars),crossing_strokes=len(crossings),
        sample_station_ft=face.get('station_ft'),width_ft=face.get('width_ft'),open_ft=face.get('open_ft'),
        pocket_candidates=len(ops.get('pockets',[])),taper_candidates=len(ops.get('tapers',[])))
    return dict(control=control,receiving_legs=choices,throat=throat,arrows=arrows,flags=sorted(flags),
        shared_conflicts=sorted(shared_conflicts),conflicts=sorted(conflicts),alternatives=sorted(alternatives),
        permissions=None,release_authorized=False)


def arrow_context(arm,entity):
    """Use a unique glyph match. An old or ambiguous report cannot safely narrow a hold."""
    rows=[r for r in arm.get('arrows',[]) if r['group']==entity['group']]
    flags=set(entity.get('flags',[]))
    if len(rows)==1 and rows[0]['kind']==entity['arrow_kind'] and 'shared_conflicts' in arm:
        report=rows[0]
        flags.update(report['flags'])
    else:
        report=arm
        flags.update(['movement_scope_unresolved','unresolved_lane'])
    if report['conflicts']:
        flags.update(report['conflicts'])
        flags.add('movement_conflict')
    return dict(flags=sorted(flags),alternatives=list(report['alternatives']))


def interpret(scene,operations,entities):
    """Join only within an arm. Missing geometry stays unresolved even at a controlled junction."""
    roads=scene.get('roads',{}).get('arms',{})
    return {a['id']:_arm(scene,a,operations.get(a['id'],{}),
            [e for e in entities if e['arm']==a['id']],roads)
            for a in sorted(scene['arms'],key=lambda row:row['id'])}
