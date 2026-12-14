"""Reconcile LADOT crosswalk attributes against NavigateLA. Neither feed measures paint.

Acquire privately with engineering_crossings.py INDEX NEW_FILE. Replays use
the acquisition digest separately from the NavigateLA point snapshot pin.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from math import hypot

import crosswalk_audit as base
from delivery_history import safe_private
from intersection_decisions import pinned
from placement import digest, encode, file_digest, parse, require

LAYER = 'https://maps.lacity.org/lahub/rest/services/LADOT/MapServer/4'
EXTRA = ('CrosswalkColorCodeDesc', 'ControlTypeDesc', 'MarkingTypeDesc')
FIELDS = base.FIELDS + ',' + ','.join(EXTRA)


def schema(meta):
    require(meta['id']==4 and meta['name']=='Crosswalks' and meta['geometryType']=='esriGeometryPoint'
            and [f['name'] for f in meta['fields'] if f['type']=='esriFieldTypeOID']==['ID']
            and set(FIELDS.split(','))<={f['name'] for f in meta['fields']},
            'Unexpected LADOT crosswalk schema')


def read_page(entry):
    page,ids,box=entry['page'],entry['ids'],entry['box']
    require(entry['sha256']==digest([box,ids,page]), 'Changed LADOT page')
    items=base.read_page(page,ids,box)
    for v in items.values():
        require(all(k in v['attributes'] and
                    (v['attributes'][k] is None or isinstance(v['attributes'][k],str))
                    for k in EXTRA),'Missing LADOT attributes')
    return items


def collect(box):
    args=dict(where='1=1',geometry=','.join(map(str,box)),inSR=2229,
              geometryType='esriGeometryEnvelope',spatialRel='esriSpatialRelIntersects')
    ids=base.request(LAYER+'/query',**args,returnIdsOnly='true')['objectIds']
    page=base.request(LAYER+'/query',**args,outFields=FIELDS,returnGeometry='true',
                      orderByFields='ID',outSR=2229)
    entry=dict(box=box,ids=ids,page=page,sha256=digest([box,ids,page]))
    read_page(entry)
    return entry


def unpack(graph, obj):
    schema(obj['metadata'])
    stamp=datetime.fromisoformat(obj['retrieved'])
    require(stamp.utcoffset() is not None and stamp<=datetime.now(timezone.utc),
            'Invalid LADOT retrieval time')
    require(obj['source']==LAYER and obj['queryFields']==FIELDS and
            [r['box'] for r in obj['pages']]==obj['windows']==base.windows(graph),
            'Incorrect LADOT pilot coverage')
    points={}
    for entry in obj['pages']:
        for oid,row in read_page(entry).items():
            require(points.setdefault(oid,row)==row,'LADOT record changed across windows')
    require(points,'No LADOT points')
    return points


def acquire(graph, output):
    output=safe_private(output,output.parent)
    require(not output.exists(),'Keep each LADOT snapshot immutable')
    meta=base.request(LAYER)
    schema(meta)
    windows=base.windows(graph)
    with ThreadPoolExecutor(max_workers=3) as workers:
        pages=list(workers.map(collect,windows))
    obj=dict(source=LAYER,queryFields=FIELDS,windows=windows,pages=pages,
             retrieved=datetime.now(timezone.utc).isoformat(),metadata=meta)
    points=unpack(graph,obj)
    output.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with output.open('xb') as f:
        f.write(encode(obj)+b'\n')
    print(len(pages),'pilot windows,',len(points),'unique points. Snapshot SHA-256',file_digest(output))


def compare(scoped, raw_points, styles):
    """Keep the same agency's two views as one observation, never two votes."""
    require(raw_points and scoped and set(scoped)<={str(k) for k in raw_points},
            'Unknown NavigateLA ID')
    result={}
    patterns=defaultdict(set)
    for key,owner in scoped.items():
        original=raw_points[int(key)]
        require(owner['version']==digest(original),'Different NavigateLA edition')
        row=styles.get(int(key))
        reasons=[]
        mismatch=[]
        offset=None
        pattern=None
        if row is None:
            reasons.append('missing_ladot_point')
        else:
            a,b=original['attributes'],row['attributes']
            mismatch=[k for k in base.FIELDS.split(',') if a[k]!=b[k]]
            dx=original['geometry']['x']-row['geometry']['x']
            dy=original['geometry']['y']-row['geometry']['y']
            offset=hypot(dx,dy)
            if mismatch:
                reasons.append('source_attributes_disagree')
            if offset:
                reasons.append('source_position_disagrees')
            if not reasons:
                pattern=b['MarkingTypeDesc']
                if not pattern or pattern.strip().casefold() in ('unknown','none','n/a',''):
                    pattern=None
                    reasons.append('pattern_unresolved')
        if original['attributes'].get('Date_') is None:
            reasons.append('source_date_unset')
        if len(owner['junctions'])!=1:
            reasons.append('junction_ambiguous')
        elif pattern:
            patterns[owner['junctions'][0]].add(pattern)
        result[key]=dict(complete=False,flags=reasons,pattern=pattern,
                         reported={k:row['attributes'][k] for k in EXTRA} if row else None,
                         source_date=original['attributes']['Date_'],offset_ft=offset,
                         differences=mismatch,point_sha256=digest(original),
                         ladot_sha256=digest(row) if row else None,
                         junctions=sorted(owner['junctions']),drawings=sorted(owner['drawings']))
    for item in result.values():
        if len(item['junctions'])==1 and item['pattern'] and len(patterns[item['junctions'][0]])>1:
            item['flags'].append('mixed_pattern_at_junction')
        item['flags'].sort()
        item['version']=digest(item)
    # Preserve all unmatched source IDs without treating envelope-only records
    # as approach observations. Their original coordinates stay in the raw snapshots.
    return result,dict(only_ladot=sorted(styles.keys()-raw_points.keys()),
                       only_navigatela=sorted(raw_points.keys()-styles.keys()))


def audit(graph, audit, file, pin, raw_points, envelope=None):
    raw=Path(file).read_bytes()
    require(sha256(raw).hexdigest()==pin,'Changed LADOT pattern snapshot')
    obj=parse(raw)
    styles=unpack(graph,obj)
    rows,delta=compare(audit['points'],raw_points,styles)
    if envelope is not None:
        envelope.update(delta, source=LAYER, retrieved=obj["retrieved"], records=len(styles))
    elif any(delta.values()):
        # Cannot assign new envelope hits to a scoped approach on the old mask.
        # Rebuild both snapshots. Preserve the full ID differences in the exception.
        raise ValueError('Reconcile LADOT and NavigateLA envelopes before credit. '+str(delta))
    return rows


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('index',type=Path)
    parser.add_argument('new_snapshot',type=Path)
    args=parser.parse_args()
    acquire(pinned(args.index),args.new_snapshot)
