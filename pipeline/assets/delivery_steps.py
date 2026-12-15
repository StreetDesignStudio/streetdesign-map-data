"""Explain the downstream consequence of each measured production step."""
from delivery_history import COLUMNS


def steps_for(s):
    items=[]
    def record(*values):
        items.append(dict(zip(COLUMNS,values,strict=True)))
    stage=s['scopes']['city']
    cross=s['drawing_audit']['crosswalk']
    batch=s['pilots']['Westwood first six']
    bc=batch['drawing_audit']['crosswalk']
    points=cross.get('hull_tests')
    compared=s['pins']['drawing_compare']
    paths=s['paths']
    paint=s['paint']
    pairing=s['asset_comparison']
    output=s['pins']['products']
    live=s['pins']['hosted']
    first=s['next_inspection']
    next_view=(f"Check {first['corridor']} at {first['cross']} using dated, permitted overhead and street views."
               if first else 'Reconcile completed inspections with transition decisions.')
    record('Source integrity','PASS','Verify the input edition.',
           f"{s['source_files']} input files, {s['archives']} archives and the pilot index match their pins.",
           'This fixes the source of each placement and exposes changes between builds.',
           'the pinned release, intersection index, task file and source list','The locked edition is intact.',
           'Rebuild dependent records if a source changes.')
    record('LA City positions','BLOCKED' if stage['held'] else 'PASS','Check agency claims against land boundaries.',
           f"{stage['inside']:,} source observations lie inside LA City. Another {stage['disputed']:,} claim the city from outside.",
           'This isolates disputed locations before assigning a municipal owner to a map or CAD feature.',
           'feed, observation and curb records',
           f"{sum(s['curb_flags'].values()):,} point records need a curb check. The counts overlap other inventories.",
           'Check source identity, dates and curb offsets before adjusting positions.')
    record('Crosswalk source comparison','PASS' if points else 'NOT RUN','Check which city points fall inside each drawn crosswalk envelope.',
           (f"{points.get('one_point_in_hull',0)} of {cross['point_based']} drawings enclose one unique screened point. "
            f"{points.get('ambiguous',0)} are ambiguous and {points.get('no_point_in_hull',0)} contain no screened point."
            if points else f"{cross['point_based']} archived drawings cite a point-only source. No point snapshot supplied."),
           'This detects missing or conflicting source links. The city point cannot establish stripe endpoints.',
           'drawing and point records',
           f"{bc['curb_conflicts']} of {bc['archive']} drawings in the first group intersect an inferred curb. Both geometries need checking.",
           next_view)
    record('Edition comparison','PASS' if compared else 'NOT RUN',
           'Compare individual crosswalk and limit-line records by geometry and attributes.',
           (f"{batch['drawing_audit']['limit_line']['archive_only']} limit-line records at the first six junctions are absent from the draft."
            if compared else 'No second edition supplied.'),
           'A removal can hide a defect while leaving a nearby record in the same class.',
           'each drawing and the pinned draft revision','The draft has no release authority.',
           'Trace each changed record to a replacement or dated evidence of absence.')
    if 'engineering' in s:
        e=s['engineering']
        counts=e.get('crossing_layouts',{})
        conflicts=sum(counts.get(k,0) for k in ('bars_vs_standard','ladder_edges_unseen','crossing_bars_unseen'))
        outcome=('PASS' if paint['checked']==paint['checks'] else 'BLOCKED') if counts else 'NOT RUN'
        record('Crossing pattern evidence',outcome,
               'Compare individual drawn strokes to each uniquely linked municipal crossing style.',
               f"{sum(counts.values())} point-based drawings screened. {conflicts} layout conflicts, "
               f"{counts.get('compatible_layout_only',0)} compatible shapes and "
               f"{counts.get('crossing_link_unresolved',0)+counts.get('crossing_pattern_unresolved',0)} unresolved comparisons.",
               'This isolates a repeated template from observed paint and prevents assigning one type to an entire junction.',
               'drawing stroke profiles, reciprocal point links, agency styles and approach checks',
               'A shape match establishes neither present condition nor position.',
               'Check the actual bars, boundary lines, color and limits separately against dated views.')
        control=e['controls']
        record('Control and section','BLOCKED' if s['tasks']['checked']<s['tasks']['checks'] else 'PASS',
               'Bind directional controls and historical lane sections to individual approaches.',
               f"{control.get('mixed',0)} arms have mixed indications and {control.get('unknown',0)} lack a unique control. "
               f"{e['prior'].get('matched',0)} have a matched model, including {e['no_lane_count']} without an aerial count.",
               'A side-street stop or intersection signal cannot define every movement.',
               'control, prior, legacy_site and check records',
               f"{e['width_conflicts']} historical allocations exceed their modeled curb width.",
               'Check control faces, flow, storage, lane widths and exclusions against the measured cross section.')
        record('Symbols and crossings','PASS' if paint['checked']==paint['checks'] else 'BLOCKED',
               'Compare stock shapes, handedness, archived drawing status and agency crosswalk types.',
               f"{e['matched_shape']} of {e['drawn']} drawn arrows match their declared shape best. "
               f"{e['varied_styles']} search areas contain different agency crossing types.",
               'The correct template can still be in the wrong lane. Check each crossing separately.',
               'arrow, agency_style, site_style and criterion records',
               f"{e['changed_arrows']} drawn arrow directions differ from their earlier labels. "
               f"{e['open_corrections']} measured proposals await a new source edition.",
               'Read and measure the actual marking and resolve changes with an independent checker.')
        record('Continuity and omissions','PASS' if paths['inspect']==paths['named'] else 'BLOCKED',
               'Compare longitudinal line identities in three sections and models at both ends of each path.',
               f"{e['membership_changes']} of {e['patterns']} approaches change record membership. "
               f"{e['comparison_paths'].get('check_transition',0)} paths have different historical profiles.",
               'Locate actual breaks, taper ends and buffer changes before drawing through a block.',
               'pattern and continuity records',
               'A change can be a tile seam or dashed interval. Matching endpoints can conceal midblock changes.',
               'Inspect the full interval between independently verified ends.')
    record('Imagery evidence','PASS' if s['paired_views']==paint['checks'] else 'BLOCKED',
           'Recheck capture dates, permitted use, image files and full approach visibility.',
           f"Of {paint['checks']:,} pavement checks, {s['views']['overhead']:,} have usable overhead evidence, "
           f"{s['views']['street']:,} have street evidence and {s['paired_views']:,} have both.",
           'Two usable views support an inspection. Their counts and locations still have to agree.',
           'the evidence state on each approach check',
           'Provider access and draft references alone cannot confirm a marking.',next_view)
    record('Approach inspection','BLOCKED' if s['tasks']['checked']<s['tasks']['checks'] else 'PASS',
           'Recheck source ownership, supporting views and possible omissions.',
           f"{s['tasks']['checked']:,} of {s['tasks']['checks']:,} checks pass, including {paint['checked']:,} of "
           f"{paint['checks']:,} pavement checks. {s['draft_count']} observations remain drafts.",
           'This prevents a nearby feature, duplicated record or blank search from being taken as proof of the actual paint.',
           'check, source and draft records',
           f"{paint['without_records']:,} pavement checks started with no nearby record. Each requires evidence.",
           'Resolve conflicting observations and omissions before accepting the approach.')
    record('Intersection dependencies','BLOCKED' if paths['inspect']<paths['named'] else 'PASS',
           'Check all arms at both ends before midblock inspection.',
           f"{paths['inspect']} of {paths['named']} corridor paths can advance to inspection. {paths['topology']} have a connection issue.",
           'This keeps unresolved branches, incompatible lane profiles and unmeasured tapers out of the next block.',
           'arm, transition, junction and path records',
           f"{s['candidates']} possible crossings need a connection decision.",
           'Resolve splits and grade separation, then reconcile opposing transition profiles. Inspect intervening conditions separately.')
    record('Public references','PASS' if live else 'NOT RUN','Compare hosted indexes with the locked source files.',
           (f'{len(live)} hosted files match the current edition.' if live else 'No network check requested.'),
           'This verifies the reference data served to the map. It grants no geometry approval.',
           'hosted file digests','These files do not contain an approved paint release.',
           'Check the delivered asset IDs and geometry against the approved edition.')
    record('Map and CAD delivery','BLOCKED' if output else 'NOT RUN',
           'Compare reviewed physical asset IDs, versions and positions in both products.',
           (f"{pairing['reports_agree']} of {pairing['eligible']} reported pairs agree. Independent extraction is outstanding."
            if output else 'No placement and product captures supplied. No new delivery credited.'),
           'Matching reports are diagnostic. Delivery requires direct checks of the public map and reopened CAD geometry.',
           'product receipt and delivery records',
           'The pavement edition is held. Reference exports do not count as verified installations.',
           'Resolve geometry holds, issue approved assets, then compare the published records and reopened CAD output.')
    record('Geographic expansion','BLOCKED','Keep the three geographic scopes separate.',
           'LA City leads. The neighboring and county inventories are baselines for later checks.',
           'This prevents overlap from inflating coverage or making the two pilots stand in for LA City.',
           'feed records by scope','Citywide placement still requires independent evidence.',
           'Extend verified LA City coverage first, then adjacent municipalities, then LA County.')
    return items


def report(s, steps, receipt):
    seal=receipt['seal']
    delta=receipt['delta']
    first=s['next_inspection']
    batch=s['pilots']['Westwood first six']
    lineset=batch['drawing_audit']['limit_line']
    lines=['# SDS production progress', '', '**Goal**  '+s['goal']+'.', '',
           'Assessment date '+s['as_of']+'. The upstream edition is dated '+s['source_date']+'.',
           '', '**Pavement is withheld.** This report is private. It cannot approve or publish any geometry.',
           '', '## Where work resumes','']
    if first:
        lines.append(f"**{first['corridor']} at {first['cross']}** has {first['pending']} open approach checks. "
                     "Use dated aerial and street evidence to measure the curb and markings together, including possible omissions.")
    else:
        lines.append('Check transition decisions for all connected approaches.')
    lines+=['','| First Westwood group | Checks passed | Crosswalk drawings | Curb flags | Limit lines absent from draft |',
            '|---|---:|---:|---:|---:|']
    for row in s['first_group']:
        c=row['drawings']['crosswalk']
        absent=row['drawings']['limit_line'].get('archive_only','—')
        lines.append(f"| {row['cross']} | {row['checks']['checked']} / {row['checks']['checks']} | "
                     f"{c['archive']} | {c['curb_conflicts']} | {absent} |")
    lines+=['','A zero drawing count leaves the field condition unknown. A curb flag indicates a disagreement with an inferred line.']
    if 'same' in lineset:
        lines+=['',f"The unissued version retains {lineset['same']} of {lineset['archive']} limit-line records "
                f"and adds {lineset['draft_only']}. A missing record still requires independent evidence."]
    lines+=['', '## Pilot measurements', '',
           '| Area | Source junctions | Possible crossings | Approaches at source junctions | Paint checks | Without nearby records | Checks passed |',
           '|---|---:|---:|---:|---:|---:|---:|']
    for name,item in s['pilots'].items():
        paint=item['paint']
        lines.append(f"| {name} | {item['source_junctions']} | {item['possible_crossings']} | {item['approaches']} | "
                     f"{paint['checks']:,} | {paint['without_records']:,} | {paint['checked']:,} |")
    lines.extend(['','The first six are a subset of Westwood. A check is one subject on one approach. '
                  'Several checks can reference the same drawing.', '', '## What advances the map and CAD',''])
    for i,t in enumerate(steps,1):
        lines.extend([f"### {i}. {t['step']} · {t['outcome']}",'',
            f"{t['action']} {t['intermediate']} {t['impact']}",'',t['blocker']+' '+t['next_action'],'',
            'Evidence comes from '+t['evidence']+'.',''])
    lines.extend(['## Independent scope counts','',
                  '| Scope | Inside | Disputed | Checked placements in baseline |','|---|---:|---:|---:|'])
    for key,name in [('city','LA City'),('neighbors','City and neighbors'),('county','LA County')]:
        a=s['scopes'][key]
        lines.append(f"| {name} | {a['inside']:,} | {a['disputed']:,} | {a['placement_pass']:,} |")
    lines.extend(['','Scopes overlap. Do not sum them.', '', '## LA City placement work', '',
                  '| Source feed | Inside | Disputed | Held observations |', '|---|---:|---:|---:|'])
    for item in s['city_by_feed'].values():
        lines.append(f"| {item['feed'].replace('_',' ').title()} | {item['inside']:,} | "
                     f"{item['disputed']:,} | {item['held']:,} |")
    lines+=['',f"Each of the {s['city_hold_rows']:,} observations retains a source row, digest and hold reasons. "
            "Multiple observations can describe a single asset.",'',f"## Changes in checkpoint {receipt['run']}",'']
    if receipt['run']==1:
        lines.append('First recorded baseline. No completed work inferred from initial counts.')
    elif not delta:
        lines.append('The run metadata changed. All individual records are unchanged.')
    else:
        lines+=['| Record group | Change | Count |','|---|---|---:|']
        for key,count in sorted(delta.items()):
            kind,change=key.split('/')
            lines.append(f"| {kind.title()} | {change.replace('_',' ')} | {count:,} |")
        lines+=['','Missing records stay unresolved. Passing an inspection grants no publishing authority.']
    lines.extend(['','## Trace','',
                  'Checkpoint `'+seal+'`','','Input revision `'+s['source_commit']+'`',''])
    return '\n'.join(lines)
