"""Bind browser draft exports to private evidence work items. No path to acceptance."""
from pathlib import Path
from datetime import datetime,date,timezone
import argparse,gzip,json,math,uuid
from placement import parse, encode
from la_bundle import digest,read,check

FIELDS={'Unclear or blocked','Visible at source','Position differs','Possible omission',
        'Possible duplicate','Conflicting evidence','Absent from view'}

def valid(value,length=120):
    return isinstance(value,str) and 0<len(value.strip())<=length and '\0' not in value

def inputs(run):
    root=run/'public'
    expected=Path(__file__).with_name('la-release.sha256').read_text().split()[0]
    check(digest(root/'release.json')==expected,'Unknown review edition')
    release=read(root/'release.json')
    for name,sha in release['files'].items():check(digest(root/name)==sha,'Changed public file '+name)
    corridors=read(root/'corridors.json');curbs=read(root/'curbs.json')
    nodes={s['id']:s for s in corridors['sites']}
    check(digest(run/'curb'/'curb-review.geojsonl.gz')==read(root/'checks.json')['curb']['queue']['sha256'],'Curb queue mismatch')
    with gzip.open(run/'curb'/'curb-review.geojsonl.gz','rt',encoding='utf-8') as f:
        positions={}
        for line in f:
            point=parse(line);p=point['properties']
            key=str(curbs['sources'].index(p['source']))+'-'+str(p['point_ordinal'])
            positions[key]=point
    with (run/'approaches'/'review-queue.jsonl').open(encoding='utf-8') as f:
        tasks={r['task_id']:r['fingerprint'] for r in map(parse,f)}
    check(digest(run/'pilot'/'legs.geojson')==corridors['legs_sha256'],'Changed legs')
    return release,nodes,positions,tasks

def validate(d,release,nodes,positions,tasks,network=None):
    check(set(d)=={'id','edition','release','created','target','finding','note','evidence'},'Unexpected draft fields')
    check(str(uuid.UUID(d['id']))==d['id'] and d['finding'] in FIELDS and valid(d['note'],1000),'Invalid observation')
    check(d['edition']==release['sourceCommit'] and d['release']==release['files'],'Stale draft')
    stamp=datetime.fromisoformat(d['created'])
    check(stamp.utcoffset() is not None and stamp<=datetime.now(timezone.utc),'Future or unzoned draft')
    for role,entry in d['evidence'].items():
        check(role in {'aerial','ground'} and set(entry)=={'reference','date'} and valid(entry['reference'],300),'Bad evidence metadata')
        check(entry['date'] is None or date.fromisoformat(entry['date'])<=stamp.date(),'Bad capture date')
    t=d['target'];kind=t['type'];key=t['id'];xy=t['xy']
    check(isinstance(xy,list) and len(xy)==2 and all(type(v) in (float,int) and math.isfinite(v) for v in xy)
          and -180<=xy[0]<=180 and -90<=xy[1]<=90,'Invalid coordinate')
    fields={'type','id','xy','category'}
    check(valid(key,250) and valid(t['category']),'Target ID and category required')
    result={'state':'pending','draft':d}
    if kind=='curb':
        p=positions[key]
        check(set(t)==fields and p['properties']['asset_class']==t['category'] and
              all(abs(a-b)<.000000051 for a,b in zip(xy,p['geometry']['coordinates'])),'Curb source mismatch')
        result.update(route='position_check',source=p)
    elif kind=='transition':
        from intersection_decisions import validate_transition
        check(network is not None and network['source']==release['sourceCommit'] and
              network['corridors']==release['files']['corridors.json'],'Missing or stale intersection index')
        validate_transition(t,network)
        result.update(route=t['category'])
    elif kind=='corridor':
        node=nodes[key]
        check(set(t)==fields|{'leg'} and node['xy']==xy and t['leg'] in [l[0] for l in node['legs']],'Wrong approach')
        if node['kind']=='candidate':
            check(t['category']=='topology','Unresolved crossing')
            result.update(route='topology')
        else:
            task=t['leg']+'/'+t['category']
            result.update(route='approach',task_id=task,fingerprint=tasks[task])
    elif kind=='observation':
        check(set(t)==fields|{'layer','record'} and valid(t['layer']) and isinstance(t['record'],str) and len(t['record'])<=120,'Unknown reference')
        result.update(route='identify_source_and_jurisdiction')
    else:raise ValueError('Unknown target')
    return result

def intake(run,drafts,out,intersections=None):
    network=None
    if intersections is not None:
        from intersection_decisions import pinned
        network=pinned(intersections)
    snapshot=inputs(run);items={}
    for path in drafts:
        doc=parse(path.read_bytes())
        check(set(doc)=={'schema','kind','drafts'} and doc['schema']==1 and doc['kind']=='sds-inspection-drafts','Wrong format')
        for d in doc['drafts']:
            item=validate(d,*snapshot,network=network)
            check(items.setdefault(d['id'],item)==item,'Conflicting revision for same draft ID')
    check(bool(items),'No drafts')
    with out.open('xb') as sink:
        for k in sorted(items):sink.write(encode(items[k])+b'\n')
    print(len(items),'pending inspections. Zero approvals or geometry writes.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('run',type=Path);p.add_argument('out',type=Path);p.add_argument('drafts',type=Path,nargs='+')
    p.add_argument('--intersections',type=Path,help='Pinned intersections.json for transition drafts')
    intake(**vars(p.parse_args()))
