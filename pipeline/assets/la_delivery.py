"""Record what the LA production pipeline actually established, outside the site."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from tempfile import NamedTemporaryFile
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

import crosswalk_audit as crossings
import delivery_inputs as inputs
import delivery_products as products
import marking_review as paint
import engineering
import engineering_prior
import engineering_work
import engineering_corrections
import engineering_crossings
from delivery_history import checkpoint, safe_private
from delivery_steps import steps_for, report
from la_inventory import inputs as inventory_files
from placement import SCOPES, day, digest, encode, file_digest, parse, require

DIR=Path(__file__).resolve().parent
GOAL='Verified existing conditions in the street map and corresponding CAD export'
CODE=('la_delivery','delivery_inputs','delivery_history','delivery_products','delivery_steps',
      'crosswalk_audit','marking_review','intersection_decisions','placement','review_inbox',
      'la_rebuild','placement_summary','intersection_network','la_inventory',
      'engineering','engineering_work','engineering_prior','engineering_arrows','engineering_controls',
      'engineering_crossings','engineering_patterns','engineering_corrections')


def check_site(release, index_digest):
    """Read only the eight public reference files. This is not asset verification."""
    base='https://streetdesignstudio.github.io/data/'
    name=release['asOf'].replace('-','')
    files={**release['files'],'release.json':(DIR/'la-release.sha256').read_text().split()[0]}
    pins={f'la-review/{name}/'+k:v for k,v in files.items()}
    pins[f'intersection-review/{name}/intersections.json']=index_digest
    for k,pin in pins.items():
        with urlopen(base+k,timeout=35) as response:
            require(response.geturl()==base+k and sha256(response.read()).hexdigest()==pin,
                    'Hosted reference bytes differ for '+k)
    return pins


def totals(tasks):
    return dict(checks=len(tasks), checked=sum(not t['holds'] for t in tasks),
                with_records=sum(bool(t['records']) for t in tasks),
                without_records=sum(not t['records'] for t in tasks))


def sector(nodes, graph, tasks, paths, audit):
    rows=[t for t in tasks if t['junction_id'] in nodes]
    markings=[t for t in rows if t['kind'] in graph['subjects']]
    todo={t['junction_id'] for t in rows if t['holds']}
    primary={k for k in nodes if graph['nodes'][k]['kind']=='junction'}
    links=[v for k,v in paths.items() if len(v['ends'])==2 and set(v['ends'])<=nodes]
    return dict(source_junctions=len(primary), possible_crossings=len(nodes)-len(primary),
        checks_complete_at=len(primary-todo), approaches=len({r['leg_id'] for r in rows}),
        checks=totals(rows), paint=totals(markings), paired_paths=len(links),
        paired_paths_for_inspection=sum(p['complete'] for p in links),
        drawing_audit=crossings.counts(audit,nodes))


def evidence_inputs(args, graph, tasks, refs, release):
    when=args.as_of or day(release['asOf'])
    require(day(release['asOf'])<=when<=datetime.now(timezone.utc).date(), 'Invalid assessment date')
    drafts=inputs.drafts(args.drafts or [],args.run,graph,when)
    inspections=inputs.checked_rows(args.reviews,args.reviews_sha256)
    decisions=inputs.checked_rows(args.decisions,args.decisions_sha256)
    return when,drafts,inspections,decisions


def priorities(graph, tasks, audit):
    """Select current unresolved work by source junction, retaining every subject and leg."""
    nodes=graph['nodes']
    order=list(crossings.FIRST)
    order.extend(k for k in sorted(nodes,key=lambda n:(nodes[n]['corridor']!='Westwood Blvd',n))
                 if nodes[k]['kind']=='junction' and k not in crossings.FIRST)
    by_node={k:[] for k in order}
    for t in tasks:
        by_node[t['junction_id']].append(t)
    batch=[]
    first=None
    for n in order:
        rows=by_node[n]
        blocked=sorted((r for r in rows if r['holds']),key=engineering.order)
        if blocked and not first:
            first=dict(node=n,corridor=nodes[n]['corridor'],cross=nodes[n]['cross'],
                       pending=len(blocked),tasks=[r['task_id'] for r in blocked],
                       work=[dict(task=r['task_id'],**r['interpretation']) for r in blocked
                             if 'interpretation' in r])
        if n in crossings.FIRST:
            batch.append(dict(node=n,cross=nodes[n]['cross'],checks=totals(rows),
                              drawings=crossings.counts(audit,{n})))
    return first,batch


def bind_corrections(tasks,proposals):
    """Also hold every check that can claim a record under replacement."""
    pending={}
    replaced={}
    for key,row in sorted(proposals.items()):
        pending.setdefault(row['task_id'],{})[key]=row['version']
        if row['replacement_sha256']:
            replaced.setdefault(row['replacement_sha256'],{})[key]=row['version']
    for t in tasks:
        affected=pending.get(t['task_id'],{}).copy()
        if replaced:
            for rid in t['records']:
                affected.update(replaced.get(digest(rid),{}))
        if affected:
            t['pending_corrections']=affected


def build(args):
    cache,run=args.cache,args.run
    release,graph,checks,inv,tasks,refs=inputs.baseline(run)
    index_pin=file_digest(run/'intersections/intersections.json')
    locks=parse((run/'public/source-lock.json').read_bytes())
    require(inventory_files(cache/'inputs')==locks, 'Regional source cache differs')
    archives=dict(paint.sources(cache/'archive'))
    when,drafts,reviews,decisions=evidence_inputs(args,graph,tasks,refs,release)
    groups=inputs.feeds(checks,inv)
    city=inputs.city_records(run,groups)
    comparisons=products.reconcile(args.products,args.products_sha256,release,locks,inv,when)
    drawing_date=None
    points=None
    if args.points:
        points,drawing_date=crossings.read_points(graph,args.points,args.points_sha256)
        stamp=datetime.fromisoformat(drawing_date)
        require(stamp.utcoffset() is not None and stamp.date()<=when,'Invalid retrieval date')
    else:
        require(not args.points_sha256,'Missing city point file')
    audit=crossings.geometry_audit(cache,run,graph,tasks,refs,points=points,compare=args.compare)
    styles={}
    if args.styles:
        require(points is not None,'Crossing types require the matching city point snapshot')
        styles=engineering_crossings.audit(graph,audit,args.styles,args.styles_sha256,points)
        stamp=datetime.fromisoformat(parse(inputs.checked(args.styles,args.styles_sha256))['retrieved'])
        require(stamp.utcoffset() is not None and stamp.date()<=when,'Invalid style snapshot date')
    else:
        require(not args.styles_sha256,'Missing crossing type file')
    extra,context=engineering.assemble(cache,run,graph,tasks,refs,audit,styles)
    rows=inputs.checked_rows(args.corrections,args.corrections_sha256)
    proposals=(engineering_corrections.assess(rows,tasks,graph,args.evidence,args.earliest,when)
               if rows else {})
    extra['correction']=proposals
    context['open_corrections']=len(proposals)
    bind_corrections(tasks,proposals)
    paths=inputs.assess(tasks,refs,graph,reviews,decisions,
                        as_of=when, evidence=args.evidence, earliest=args.earliest,
                        offset=args.offset_ft, heading=args.heading_deg)
    hosted=check_site(release,index_pin) if args.live else {}
    summary=dict(schema=2,engineering=context,goal=GOAL,as_of=str(when),source_date=release['asOf'],
        source_commit=release['sourceCommit'],source_files=len(locks),archives=len(archives),
        tracker=digest({n:file_digest(DIR/(n+'.py')) for n in CODE}),
        pins=dict(corrections=args.corrections_sha256,priors=engineering_prior.PINS if context['legacy_sites'] else {},
            templates=engineering.engineering_arrows.TEMPLATE_SHA,styles=args.styles_sha256,release=file_digest(run/'public/release.json'),index=index_pin,
            queue=inputs.QUEUE, sources=inputs.SOURCES, city_rows=inputs.CITY_ROWS, points=args.points_sha256,
            drawing_compare=audit.get('draft_commit'), reviews=args.reviews_sha256,
            transitions=args.decisions_sha256, products=args.products_sha256, hosted=hosted),
        assumptions=dict(earliest=str(args.earliest) if args.earliest else None,
                         offset_ft=args.offset_ft,heading_deg=args.heading_deg),
        point_snapshot_utc=drawing_date, release_authorized=False)
    facts={}
    fact_groups={**extra,'feed':groups, 'path':paths, 'drawing':audit['records'], 'draft':drafts,
                 'point':audit.get('points',{}), 'delivery':comparisons, 'observation':city}
    for category, items in fact_groups.items():
        for k,v in items.items():
            facts[category,k]=v
    for k,p in graph['nodes'].items():
        facts['junction',k]=dict(pilot=p['corridor'],cross=p['cross'],kind=p['kind'],xy=p['xy'],
                                  issues=p['issues'],legs=p['legs'])
    for k, arm in graph['arms'].items():
        facts['arm',k]=dict(node=arm['node'],version=arm['version'],street=arm['street'],paths=arm['paths'])
    for k,v in refs.items():
        facts['source',k]=dict(subject=v['subject'], flags=v['flags'], archive=v['archive'],
            independent_geometry=paint.needs_independent_geometry(v),
            conflicts=v.get('check_against',{}),version=digest(v))
    for k,x,y,kind,reason,ft in parse((run/'public/curbs.json').read_bytes())['rows']:
        facts['curb',k]=dict(kind=kind,reason=reason,distance_ft=ft,version=digest([x,y,kind]))
    draft_counts=Counter(d['task'] for d in drafts.values() if d['task'])
    for task in tasks:
        k=task['task_id']
        facts['check',k]=dict(version=task['fingerprint'],node=task['junction_id'],
            kind=task['kind'], arm=task['leg_id'], records=task['records'],
            **({'corrections':task['pending_corrections']} if task.get('pending_corrections') else {}),
            complete=not task['holds'], holds=task['holds'], views=task['views'], pending=draft_counts[k],
            evidence=task['evidence_sha256'],interpretation=task['interpretation'],judgment=task['judgment'])
    for decision in decisions:
        t=decision['target']
        facts['transition',t['leg']]=dict(version=t['version'],evidence=digest(decision))
    markings=[r for r in tasks if r['kind'] in graph['subjects']]
    primary={t['junction_id'] for t in tasks}
    done=primary-{t['junction_id'] for t in tasks if t['holds']}
    primary_legs={t['leg_id'] for t in tasks}
    completed=primary_legs-{t['leg_id'] for t in tasks if t['holds']}
    sets={c:{k for k,v in graph['nodes'].items() if v['corridor']==c} for c in graph['order']}
    require(set(crossings.FIRST)<=sets['Westwood Blvd'], 'Westwood group changed')
    sets['Westwood first six']=set(crossings.FIRST)
    scopes={}
    for scope in SCOPES:
        items=[v for v in groups.values() if v['scope']==scope]
        scopes[scope]={k:sum(v[k] for v in items) for k in ('inside','disputed','held','placement_pass')}
    first,batch=priorities(graph,tasks,audit)
    summary.update(scopes=scopes, curb_flags=checks['curb']['queue']['reasons'],
        next_inspection=first, first_group=batch, city_hold_rows=len(city),
        city_by_feed={k:v for k,v in groups.items() if v['scope']=='city'},
        tasks=totals(tasks), paint=totals(markings), nodes=len(primary),
        views={k:sum(k in t['views'] for t in markings) for k in ('overhead','street')},
        paired_views=sum(len(t['views'])==2 for t in markings),
        candidates=len(graph['nodes'])-len(primary), junction_checks_complete=len(done),
        approaches=len(primary_legs), all_subjects_complete=len(completed),
        approaches_at_candidates=len(graph['arms'])-len(primary_legs),
        draft_count=len(drafts), draft_routes=dict(Counter(d['route'] for d in drafts.values())),
        distinct_draft_tasks=len(draft_counts), inspections_submitted=len(reviews),
        decisions_submitted=len(decisions), inspection_blocks=dict(Counter(v for r in tasks for v in r['holds'])),
        archive_ids=len(refs), drawing_audit=crossings.counts(audit),
        pilots={label:sector(nodes,graph,tasks,paths,audit) for label,nodes in sets.items()},
        paint_subjects={k:totals([t for t in markings if t['kind']==k]) for k in graph['subjects']},
        paths=dict(named=len(paths), inspect=sum(v['complete'] for v in paths.values()),
                   topology=sum('topology' in v['holds'] for v in paths.values())),
        asset_comparison=dict(eligible=len(comparisons),paired=sum(v['complete'] for v in comparisons.values()),
            reports_agree=sum(v['reports_agree'] for v in comparisons.values()),
            map_matches=sum(v['map']=='matched' for v in comparisons.values()),
            cad_matches=sum(v['cad']=='matched' for v in comparisons.values())))
    return summary,steps_for(summary),facts


def use_cache(args):
    """Opt into fixed local inputs, never retrieve credentials or infer reviewer authority."""
    root=args.cache/'delivery'
    config=root/'inputs.json'
    if not config.is_file():
        return
    spec=parse(config.read_bytes())
    allow={'as_of','drafts','points_sha256','styles_sha256','compare_r4','reviews_sha256','decisions_sha256','corrections_sha256',
           'products_sha256','earliest','offset_ft','heading_deg'}
    require(set(spec)<=allow,'Unexpected private delivery configuration')
    require(all(type(spec[k]) is bool for k in ('drafts','compare_r4') if k in spec),
            'Expected boolean selection')
    if spec.get('compare_r4') is True and not args.compare:
        args.compare=args.cache/'r4'
    for k in ('points','styles','reviews','decisions','products','corrections'):
        key=k+'_sha256'
        if key in spec and getattr(args,k) is None:
            require(not getattr(args,key),'Supply both file and pin to override cached inputs')
            ext='.json' if k in ('points','styles','products') else '.jsonl'
            setattr(args,k,root/(k+ext))
            setattr(args,key,spec[key])
    if spec.get('drafts') is True and not args.drafts:
        args.drafts=sorted((root/'drafts').glob('*.json'))
        require(args.drafts,'Configured private draft folder is empty')
    for key in ('as_of','earliest','offset_ft','heading_deg'):
        if key in spec and getattr(args,key) is None:
            setattr(args,key,day(spec[key]) if key in ('as_of','earliest') else spec[key])
    if not args.evidence:
        args.evidence=root/'evidence'


def track(args):
    safe_private(args.cache/'delivery',args.run)
    if args.cached:
        use_cache(args)
    history=safe_private(args.history or args.cache/'delivery/history.sqlite',args.run)
    directory=safe_private(args.run/'private-delivery',args.run)
    summary,steps,records=build(args)
    sheets=engineering_work.files(records)
    receipt=checkpoint(history,summary,steps,records)
    out=safe_private(directory/receipt['seal'],args.run)
    out.mkdir(parents=True,mode=0o700,exist_ok=True)
    for name,content in [('outcomes.json',encode(dict(summary=summary,steps=steps,
                                  checkpoint=receipt['seal'],run=receipt['run'],delta=receipt['delta']))+b'\n'),
                         ('outcomes.md',report(summary,steps,receipt).encode()),*sheets]:
        target=out/name
        if target.exists():
            require(target.read_bytes()==content,'Changed checkpoint report')
        else:
            with target.open('xb') as f:
                f.write(content)
    with NamedTemporaryFile(dir=directory,delete=False) as f:
        f.write(encode(dict(checkpoint=receipt['seal'],run=receipt['run']))+b'\n')
    Path(f.name).replace(directory/'checkpoint.json')
    print('Current private checkpoint',receipt['seal'], 'unchanged' if receipt['repeated'] else 'recorded')
    for step in steps:
        print(step['action'],step['intermediate'],step['impact'])
    return summary,receipt


def arguments(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('cache','run'):
        p.add_argument(name,type=Path)
    p.add_argument('--history',type=Path)
    p.add_argument('--cached',action='store_true',help='Use private cache/delivery/inputs.json when present')
    p.add_argument('--as-of',type=day)
    p.add_argument('--drafts',nargs='+',type=Path)
    p.add_argument('--compare',type=Path,help='Unissued R4 folder for changes only')
    for name in ('points','styles','reviews','decisions','products','corrections'):
        p.add_argument('--'+name,type=Path)
        p.add_argument('--'+name+'-sha256')
    p.add_argument('--evidence',type=Path)
    p.add_argument('--earliest',type=day)
    p.add_argument('--offset-ft',type=float)
    p.add_argument('--heading-deg',type=float)
    p.add_argument('--live',action='store_true',help='Compare eight public reference files only')
    return p.parse_args(argv)


if __name__=='__main__':
    track(arguments())
