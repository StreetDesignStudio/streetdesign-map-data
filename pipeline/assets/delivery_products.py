"""Diagnose differences between LA placements and reported product rows.

Inputs are detached, operator-pinned private receipts. There is no publication
API here. This comparison does not apply to paint or to control sites. A pair
of normalized assertions cannot stand in for reading the map or a DWG.
"""
import re
import gzip
from collections import Counter

from placement import VERSION, PAINT, SHA, CITY, day, digest, file_digest, geometry, known, parse, require
from la_inventory import REGIONAL
from delivery_inputs import checked


def local(root, child):
    p=(root/child).resolve(strict=True)
    require(p.is_relative_to(root.resolve()) and p.is_file(), 'Expected local proof file')
    return p


def approved(root, feed, spec, locks, roster, when):
    path=local(root,spec['manifest'])
    man=parse(checked(path,spec['sha256']))
    require(man['version']==VERSION and man['scope']=='city' and day(man['as_of'])==when
            and man['inputs']['source']==locks['socal_'+feed+'.geojsonl.gz']['sha256']
            and man['inputs']['boundaries']==locks['geom1.geojson']['sha256']
            and man['release_ready'] is True and not man['reasons'], 'Unready placement edition')
    counts=man['counts']
    require(counts['review']==0 and counts['verified']>0 and
            counts['input']==roster['checks'][feed]['source_records'] and
            all(type(n) is int and n>=0 for n in counts.values()) and
            counts['input']==sum(counts[k] for k in ('verified','outside','superseded')),
            'Incomplete placement inventory')
    outputs={}
    for name in ('verified.geojsonl.gz','review.jsonl.gz','history.jsonl.gz'):
        file=local(root,path.parent/name)
        require(file_digest(file)==man['outputs'][name], 'Changed placement output')
        outputs[name]=file
    with gzip.open(outputs['verified.geojsonl.gz'],'rb') as f:
        features=[parse(line) for line in f]
    require(len(features)==counts['verified'], 'Unaccounted placement records')
    with gzip.open(outputs['review.jsonl.gz'],'rb') as f:
        require(not f.read(1),'Outstanding placement review')
    seen=set()
    history=Counter()
    with gzip.open(outputs['history.jsonl.gz'],'rb') as f:
        for line in f:
            row=parse(line)
            require(row['status'] in ('verified','superseded') and row['jurisdiction']==CITY and
                    1<=row['row']<=counts['input'] and row['row'] not in seen and
                    digest(row['source'])==row['observation_sha256'] and SHA.fullmatch(row['review_sha256']),
                    'Broken placement history')
            seen.add(row['row'])
            if row['status']=='verified':
                history[row['observation_sha256'],row['review_sha256']]+=1
    issued=Counter((r['properties']['observation_sha256'],r['properties']['review_sha256']) for r in features)
    require(history==issued and len(seen)==counts['verified']+counts['superseded'] and
            len({k[0] for k in issued})==len(features),'Inconsistent placement ledger')
    return features


def identities(features, when):
    result={}
    for f in features:
        p=f['properties']
        geometry(f['geometry'])
        require(f['type']=='Feature' and p['jurisdiction']==CITY and
                p['verification']=='placement_reviewed' and day(p['reviewed_on'])<=when<=day(p['valid_through'])
                and SHA.fullmatch(p['review_sha256']) and SHA.fullmatch(p['observation_sha256']),
                'Unverified or expired position')
        if p['geometry_role']=='control_site':
            continue
        key=p['asset_id']
        require(p['geometry_role']=='reviewed_asset' and known(key) and key not in result and
                p['asset_type'] not in PAINT and known(p['asset_type']), 'Duplicate, paint or unsupported identity')
        result[key]=dict(asset_type=p['asset_type'],geometry=f['geometry'],
                         review_sha256=p['review_sha256'], observation_sha256=p['observation_sha256'])
    return result


def match(assets, products):
    """Record diagnostics only. Never issue a pass based on detached assertions."""
    require(set(products)=={'map','cad'}, 'Need separate map and CAD captures')
    seen={}
    for role, records in products.items():
        require(isinstance(records,list),'Expected per-asset assertions')
        by_id={row['asset_id']:row for row in records}
        require(len(by_id)==len(records) and set(by_id)<=set(assets), 'Unmatched or repeated product ID')
        seen[role]=by_id
    result={}
    for key, auth in assets.items():
        state={'version':digest(auth),'asset_type':auth['asset_type'],'complete':False,
               'holds':['independent_product_extraction_required']}
        for role in ('map','cad'):
            r=seen[role].get(key)
            state[role] = ('absent' if r is None else
                           'matched' if set(r)==set(auth)|{'asset_id','layer_id','verified'}
                           and known(r['layer_id']) and r['verified'] is True and
                           all(digest(r[k])==digest(v) for k,v in auth.items()) else 'mismatch')
        state['reports_agree']=(state['cad']==state['map']=='matched' and
            seen['map'][key]['layer_id']==seen['cad'][key]['layer_id'])
        result[key]=state
    return result


def reconcile(file, pin, release, locks, roster, when):
    if not file:
        require(not pin,'Missing product receipt')
        return {}
    receipt=parse(checked(file,pin))
    require(receipt['schema']=='sds.placement-comparison.v1' and
            receipt['source_commit']==release['sourceCommit'] and
            re.fullmatch('[0-9a-f]{40}',receipt['site_commit']) and
            day(receipt['as_of'])==when and receipt['placements'] and
            set(receipt['placements'])<=set(REGIONAL), 'Wrong product edition')
    root=file.resolve().parent
    features=[]
    for feed,spec in receipt['placements'].items():
        features.extend(approved(root,feed,spec,locks,roster,when))
    assets=identities(features,when)
    require(assets, 'No eligible physical assets')
    products={}
    captures=set()
    for role in ('map','cad'):
        src=receipt[role]
        require(src['site_commit']==receipt['site_commit'] and src['role']==role and
                src['raw_sha256'] not in captures and
                file_digest(local(root,src['raw']))==src['raw_sha256'], 'Wrong or reused release capture')
        captures.add(src['raw_sha256'])
        products[role]=parse(checked(local(root,src['normalized']),src['normalized_sha256']))
    return match(assets,products)
