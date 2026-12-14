"""Recompute outcomes from producer inputs. Do not trust a previous status export."""
from collections import Counter, defaultdict
from engineering import judgment
import gzip
from hashlib import sha256
from pathlib import Path
from datetime import datetime

import marking_review as paint
import intersection_decisions as transitions
import review_inbox
from la_inventory import REGIONAL
from placement import CITY, SCOPES, SHA, digest, parse, require

QUEUE = '5a07c29a67ea7cca011b40cd5a8e655fd9b8eada93180f07b55dc3c6de45f45e'
SOURCES = '0071d2e633628bbb0306c00eae4d6878bf23582b8db8a60c47d37ba996875c23'

# SHA-256 of the uncompressed hold records for this immutable release.
CITY_ROWS={
    'signs':'b54e547187333726e36139762d47f80dc22fc6108b5480459a06489fa3a833ca',
    'intersection_control':'0762ef0e784a2a7b1f383c5794e32bca81eec879f27d81f7a1df5c8ba8fbb48c',
    'street_lights':'34d78750a694015397690e29dc3f953efcce0a27005d43b2a9a49fa409410d23',
    'parking_meters':'bed2211514d2b443c67a5c6a9d2b6c56e22e3d2c70fcba732b37b2fd4f338fd5',
    'street_trees':'4b19c65c3f8858e32e55d3e8f162f4e6f86bf4a56b18a7d3670516e26ca0d615',
    'bus_shelters':'f3cf0be5eb7c8ec6ba0efd0544d7c2490c297cfb7fa06922ccb10f20ba3adaa8',
    'transit_stops':'99790bec88b96b393250029910f292973338800c4b122479a95ccf2b5f5f1178',
}


def checked(file, expected):
    raw = file.read_bytes()
    require(sha256(raw).hexdigest() == expected, 'Wrong edition of '+file.name)
    return raw


def checked_rows(file, expected):
    if not file:
        require(not expected, 'Digest without an input')
        return []
    rows = [parse(x) for x in checked(file,expected).splitlines() if x.strip()]
    require(len(rows)>0, 'Empty evidence ledger')
    return rows


def baseline(run):
    release = parse(checked(run/'public/release.json',
                           Path(__file__).with_name('la-release.sha256').read_text().split()[0]))
    for name, pin in release['files'].items():
        checked(run/'public'/name,pin)
    network = transitions.pinned(run/'intersections/intersections.json')
    require(network['source']==release['sourceCommit'] and
            network['corridors']==release['files']['corridors.json'], 'Mixed pilot editions')
    checks = parse((run/'public/checks.json').read_bytes())
    checked(run/'curb/curb-review.geojsonl.gz',checks['curb']['queue']['sha256'])
    checked(run/'pilot/legs.geojson',parse((run/'public/corridors.json').read_bytes())['legs_sha256'])
    inv = parse((run/'public/inventory.json').read_bytes())
    tasks = [parse(s) for s in checked(run/'approaches/review-queue.jsonl',QUEUE).splitlines()]
    refs = parse(checked(run/'approaches/review-sources.json',SOURCES))
    return release, network, checks, inv, tasks, refs


def drafts(files, run, network, as_of):
    if not files:
        return {}
    bundle = review_inbox.inputs(run)
    items = {}
    for file in files:
        incoming = parse(file.read_bytes())
        require(set(incoming)=={'kind','schema','drafts'} and incoming['kind']=='sds-inspection-drafts'
                and incoming['schema']==1 and incoming['drafts'], 'Expected nonempty raw draft export')
        for d in incoming['drafts']:
            item = review_inbox.validate(d,*bundle,network=network)
            require(datetime.fromisoformat(d['created']).date()<=as_of, 'Future draft')
            t=d['target']
            # Only retain a content digest and pinned identifiers. Never copy
            # private narratives, names, links or photos into progress reports.
            safe = dict(version=digest(d),route=item['route'],target=t['id'],arm=t.get('leg'),
                        task=item.get('task_id'), category=t['category'], state='pending')
            if t['type']=='observation':
                safe.update(target=digest(t['id']),category=digest(t['category']))
            require(items.setdefault(d['id'],safe)==safe,'Conflicting draft ID')
    return items


def assess(tasks, refs, graph, observations, decisions, *, as_of, evidence=None,
           earliest=None, offset=None, heading=None):
    if observations or decisions:
        require(evidence and evidence.is_dir() and earliest and earliest <= as_of,
                'Capture files and permitted date range required')
    reviews = {r['task_id']:r for r in observations}
    require(len(reviews)==len(observations),'Repeated inspection')
    by_arm=defaultdict(set)
    for t in tasks:
        a, kind = t['leg_id'], t['kind']
        require(t['task_id']==a+'/'+kind and kind not in by_arm[a] and
                graph['arms'][a]['node']==t['junction_id'], 'Ambiguous task')
        by_arm[a].add(kind)
    eligible={a for a,r in graph['arms'].items() if graph['nodes'][r['node']]['kind']=='junction'}
    require(set(by_arm)==eligible and all(v==set(paint.SUBJECTS) for v in by_arm.values()),
            'Incomplete inspection denominator')
    paint.checked_image.cache_clear()
    def check_context(t,review):
        # Owner holds must invalidate dependent referrals, including chains.
        if t.get('pending_corrections'):
            t['holds'].append('pending_measured_correction')
        if 'interpretation' in t:
            t['judgment']=judgment(t,review)
            if t['judgment']!='documented':
                t['holds'].append('engineering_'+t['judgment'])
    paint.assess(tasks,refs,reviews,evidence,earliest,as_of,context=check_context)
    for t in tasks:
        key=t['task_id']
        t['evidence_sha256']=digest(reviews[key]) if key in reviews else None
        t['views']=usable_views(t['holds'])
    raw = transitions.queue(graph,decisions,as_of=as_of,root=evidence,earliest=earliest,
                            offset=offset,heading=heading)
    return join_ends(tasks,graph,raw)


def usable_views(holds):
    """Availability of evidence is separate from agreement and geometry review."""
    early={'not_inspected','changed_input','missing_review_record','invalid_review_date','repeated_image'}
    if early.intersection(holds):
        return []
    return [role for role in ('overhead','street')
            if not {'incomplete_'+role,'unusable_'+role}.intersection(holds)]


def join_ends(tasks, graph, raw):
    """Even an accepted profile cannot replace missing subject checks on a side arm."""
    holds = defaultdict(set)
    path_states = {}
    required = {a for n in graph['nodes'].values() if n['kind']=='junction' for a in n['legs']}
    expected = {a+'/'+k for a in required for k in paint.SUBJECTS}
    require(len(tasks)==len(expected) and {t['task_id'] for t in tasks}==expected,
            'Missing or duplicated check')
    observed=defaultdict(list)
    for t in tasks:
        n=graph['arms'][t['leg_id']]['node']
        require(n==t['junction_id'] and t['task_id']==t['leg_id']+'/'+t['kind'], 'Wrong arm')
        if t['holds']:
            holds[n].add(t['leg_id'])
        observed[n].append((t['task_id'],t['fingerprint'],t.get('evidence_sha256'),
                            t.get('interpretation',{}).get('version'),t.get('pending_corrections'),t['holds']))
    versions = {n:digest(sorted(rows)) for n,rows in observed.items()}
    require(set(raw['paths'])=={p for p,v in graph['paths'].items() if v['route']},
            'Changed path denominator')
    for key, info in raw['paths'].items():
        endpoints = [graph['arms'][a]['node'] for a in graph['paths'][key]['ends'] if a]
        reasons = set(info['holds'])
        if len(set(endpoints))!=2 or any(n not in versions for n in endpoints):
            reasons.add('topology')
        if any(holds[n] for n in endpoints):
            reasons.add('approach_checks')
        if info['state']!='inspect_midblock' and not reasons:
            reasons.add('unresolved')
        path_states[key] = dict(ends=endpoints, holds=sorted(reasons), complete=not reasons,
            state='held' if reasons else 'inspect_midblock',
            version=digest([info['version'],[versions.get(n) for n in endpoints]]))
    return path_states


def feeds(checks, inv):
    groups={}
    for scope in SCOPES:
        incoming = checks['placement'][scope]
        require(set(incoming)==set(REGIONAL),'Incomplete regional feeds')
        for feed,info in incoming.items():
            counts, reasons = info['counts'],info['reasons']
            inside = sum(inv['scopes'][scope]['counts'].get('socal_'+feed+s,0) for s in ('','_review'))
            disputed = reasons.get('claimed_inside',0)
            require(counts['input']==inv['checks'][feed]['source_records'] and
                    counts['review']==inside+disputed and
                    counts['review']+counts['outside']==counts['input'] and
                    counts['verified']==counts['superseded']==0,
                    'Verify updated private placement streams before taking credit')
            groups[scope+'/'+feed]=dict(scope=scope,feed=feed,inside=inside,disputed=disputed,
                held=counts['review'], placement_pass=counts['verified'], reasons=reasons)
    return groups


def city_records(run, groups):
    """Keep repeated observations distinct by feed and ordinal in the pinned edition."""
    records={}
    require(set(CITY_ROWS)==set(REGIONAL),'Unknown city feed set')
    for feed,pin in CITY_ROWS.items():
        expected=groups['city/'+feed]
        source=run/'private-placement'/(feed+'.jsonl.gz')
        raw=gzip.decompress(source.read_bytes())
        require(sha256(raw).hexdigest()==pin,'Changed private city hold stream for '+feed)
        reasons=Counter()
        n=0
        for line in raw.splitlines():
            row=parse(line)
            n+=1
            i=row['row']
            key=feed+'/'+str(i)
            disputed='claimed_inside' in row['reasons']
            require(type(i) is int and i>0 and key not in records and
                    SHA.fullmatch(row['observation_sha256']) and
                    row['jurisdiction']==(None if disputed else CITY) and
                    (disputed or 'unreviewed' in row['reasons']),'Invalid city hold')
            reasons.update(row['reasons'])
            records[key]=dict(version=row['observation_sha256'],holds=row['reasons'],
                              disputed=disputed,complete=False)
        require(n==expected['held'] and dict(reasons)==expected['reasons'],'Lost city records')
    return records
