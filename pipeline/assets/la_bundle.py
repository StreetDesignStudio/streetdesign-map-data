"""Compile immutable public review indexes. All inputs are derived from public map sources.
Private decisions, imagery, reviewer names, operational logs and raw feature properties stay offline.
"""
from collections import Counter
from pathlib import Path
from hashlib import sha256
import argparse, gzip, json, tempfile
from la_inventory import dump, EDITION, REGIONAL

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

def read(path):
    return json.loads(path.read_text(encoding='utf8'))

def check(ok,message):
    if not ok:
        raise ValueError(message)

def curb_rows(curb):
    report=read(curb/'curb-audit.json')
    check(report['edition']==EDITION,'Curb edition mismatch')
    queue=curb/'curb-review.geojsonl.gz'
    check(digest(queue)==report['queue']['sha256'],'Changed curb queue')
    data=[];ids=set(); reasons=Counter()
    files=sorted(report['source_checks'])
    with gzip.open(queue,'rt',encoding='utf8') as lines:
        for line in lines:
            f=json.loads(line); p=f['properties']; x,y=f['geometry']['coordinates']
            key=str(files.index(p['source']))+'-'+str(p['point_ordinal'])
            check(key not in ids and -119<x<-118 and 33<y<35,'Invalid curb task')
            ids.add(key);reasons[p['reason']]+=1
            data.append([key,round(x,7),round(y,7),p['asset_class'],p['reason'],p.get('distance_ft')])
    check(len(ids)==report['queue']['rows'] and reasons==report['queue']['reasons'],'Missing curb tasks')
    return report,files,data

def pilot_rows(pilot,paint):
    audit=read(pilot/'audit.json')
    manifest=read(paint/'review-manifest.json')
    check(manifest['legs_sha256']==digest(pilot/'legs.geojson'),'Paint and corridor networks differ')
    check(audit['cams_content_sha256']=='567bcf87cdaa446280f42218a2ecd0eee4979c49b0b83c5ea6e29c14aa6cca54','CAMS edition mismatch')
    summary=read(paint/'review-summary.json')
    check(summary['snapshot']==EDITION,'Wrong paint edition')
    sites={}
    for feature in read(pilot/'la-corridor-review.geojson')['features']:
        p=feature['properties']; key=p['id']
        check(key not in sites and p['kind'] in ('candidate','junction'),'Duplicate or unclassified node')
        sites[key]=dict(id=key,name=p['corridor']+' × '+p['cross'],xy=feature['geometry']['coordinates'],
                        kind=p['kind'],note=p['note'],legs=[],expected=p['legs'])
    legs={}
    for f in read(pilot/'legs.geojson')['features']:
        p=f['properties']; parent=sites[p['junction_id']]
        check(p['id'] not in legs and p['kind']==parent['kind'],'Ambiguous leg')
        leg=[p['id'],p['street'],p['bearing'],p['length_ft'],p['blank'],[],f['geometry']['coordinates']]
        parent['legs'].append(leg);legs[p['id']]=leg
    kinds=list(sorted(summary['by_kind']));tasks=set();matches=0
    with (paint/'review-queue.jsonl').open(encoding='utf8') as rows:
        for line in rows:
            r=json.loads(line);leg=r['leg_id']; key=r['junction_id'];kind=r['kind']
            check(sites[key]['kind']=='junction' and legs[leg] in sites[key]['legs'] and
                  r['task_id']==leg+'/'+kind and r['task_id'] not in tasks and kind in kinds,'Orphan task')
            tasks.add(r['task_id'])
            if r['records']:
                legs[leg][5].append(kinds.index(kind));matches+=1
    for site in sites.values():
        check(len(site['legs'])==site.pop('expected'),'Missing approach')
        for leg in site['legs']:
            leg[5].sort()
            if site['kind']=='junction':
                check(all(leg[0]+'/'+k in tasks for k in kinds),'Missing negative check')
    check(len(tasks)==summary['tasks'] and matches==summary['with_records'] and
          len(tasks)-matches==summary['without_records'],'Mismatched inspection totals')
    return {'sites':list(sites.values()),'kinds':kinds,'attribution':audit['attribution'],
            'cams':audit['cams'],'cams_content_sha256':audit['cams_content_sha256'],'legs_sha256':manifest['legs_sha256']},summary

def assemble(inventory,curb,pilot,paint,placements,out):
    inv=read(inventory/'inventory.json')
    check(inv['sourceCommit']==EDITION and read(inventory/'source-lock.json')==read(Path(__file__).with_name('la-source-lock.json')),'Unlocked edition')
    report,sources,rows=curb_rows(curb)
    nodes,summary=pilot_rows(pilot,paint)
    placement=read(placements)
    for key,scope in inv['scopes'].items():
        check(set(placement[key])==set(REGIONAL),'Incomplete placement checks')
        for group,scan in placement[key].items():
            counts=scan['counts']
            check(counts['input']==inv['checks'][group]['source_records'],'Source count differs')
            expected=sum(scope['counts'].get('socal_'+group+suffix,0) for suffix in ('','_review'))
            check(expected==counts['input']-counts['outside']-scan['reasons'].get('claimed_inside',0),'Placement geography differs from inventory')
            check(sum(counts.get(k,0) for k in ('outside','review','verified','superseded'))==counts['input'],'Unaccounted observations')
    with tempfile.TemporaryDirectory() as temp:
        staging=Path(temp)
        files={'inventory.json':inv,'source-lock.json':read(inventory/'source-lock.json'),
               'focus.geojson':read(inventory/'focus.geojson'),'checks.json':{
                   'curb':report,'markings':{k:v for k,v in summary.items() if k!='by_junction'},'placement':placement},
               'corridors.json':nodes,'curbs.json':{'sources':sources,'rows':rows}}
        for name,content in files.items():dump(staging/name,content)
        release={'schema':1,'sourceCommit':EDITION,'asOf':summary['as_of'],'files':{n:digest(staging/n) for n in files}}
        dump(staging/'release.json',release)
        out.mkdir(exist_ok=True,parents=True)
        for name in [*files,'release.json']:
            if (out/name).exists() and digest(out/name)!=digest(staging/name):
                raise ValueError('Use a new immutable release directory: '+name)
        for name in [*files,'release.json']:(out/name).write_bytes((staging/name).read_bytes())
    print(len(rows),'curb flags,',len(nodes['sites']),'nodes,',summary['tasks'],'checks,',digest(out/'release.json'))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('inventory','curb','pilot','paint','placements','out'):p.add_argument(k,type=Path)
    assemble(**vars(p.parse_args()))
