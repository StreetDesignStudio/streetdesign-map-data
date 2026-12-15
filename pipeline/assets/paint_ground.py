"""Private, bounded KartaView acquisition. No image/metadata passes a review gate.

Run with --index graph.json --junction ID [--junction ID...] --as-of YYYY-MM-DD
--earliest YYYY-MM-DD --cache PRIVATE --out production/ground. Reads local cache
unless --fetch is explicit. --previews verifies one provider JPEG per selected
approach. Retain the cache privately and archive its digest with the run receipt.
"""
import argparse
from collections import defaultdict
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler

from PIL import Image
from pyproj import Geod


API = 'https://api.kartaview.org/2.0/photo/'
GEOD = Geod(ellps='WGS84')
FT = 3937/1200
LIMITS = ['Camera locations are not asset coordinates. Date is as reported by the provider.',
          'One drive can cover multiple sites. Frames from the same sequence are correlated.',
          'Only public active frames looking toward the junction qualify. Direction is approximate.',
          'This forward-looking screen rejects headings inconsistent with the camera track.',
          'Unknown field of view, occlusion and capture age require separate review.',
          'Missing coverage never establishes absence. No image or geometry is approved.']


def _write(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
    Path(f.name).replace(path)


def _validate(raw, preview):
    if preview:
        with Image.open(BytesIO(raw)) as im:
            if im.format != 'JPEG' or min(im.size) < 128:
                raise ValueError('Unusable KartaView preview')
            im.load()
            return list(im.size)
    doc = json.loads(raw)
    result = doc.get('result', {})
    if (doc.get('status',{}).get('httpCode') != 200 or not isinstance(result.get('data'),list)
            or type(result.get('hasMoreData')) is not bool):
        raise ValueError('Invalid KartaView page')
    return result


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Unexpected provider redirect')


class Cache:
    def __init__(self, root, fetch=False, budget=30):
        self.root,self.fetch,self.budget = Path(root),fetch,budget
        self.used = {}

    def read(self, url, preview=False):
        parsed = urlsplit(url)
        if preview:
            if (parsed.scheme!='https' or parsed.netloc!='cdn.kartaview.org' or
                    parsed.query or parsed.fragment or not parsed.path.startswith('/')):
                raise ValueError('Unsafe preview source')
        elif not url.startswith(API+'?'):
            raise ValueError('Unsafe provider source')
        tag = sha256(url.encode()).hexdigest()
        path = self.root/(tag+('.jpg' if preview else '.json'))
        pin = path.with_suffix('.sha256')
        new = not path.exists()
        if new:
            if not self.fetch or self.budget <= 0 or pin.exists():
                raise ValueError('Missing cache entry or exhausted request budget')
            self.budget -= 1
            with build_opener(_NoRedirect).open(url,timeout=25) as response:
                raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise ValueError('Oversized provider response')
        else:
            raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        if not new and (not pin.is_file() or pin.read_text().strip()!=digest):
            raise ValueError('Changed provider cache')
        data = _validate(raw,preview)
        if new:
            _write(path,raw)
            _write(pin,digest.encode())
        self.used[tag] = digest
        return data


def _active(row):
    return (row.get('status')=='active' and row.get('visibility')=='public' and
            all(re.fullmatch('[0-9]{1,18}',str(row.get(k,''))) for k in
                ('id','sequenceId','sequenceIndex')))


def _acquire(cache, xy):
    """Nearby API returns anchors. Expand the sequence windows, including page boundaries."""
    base = API+'?lat=%.6f&lng=%.6f&radius=100'%(xy[1],xy[0])
    anchors = []
    for page in range(1,4):
        response = cache.read(base if page==1 else base+'&page='+str(page))
        anchors.extend(row for row in response['data'] if _active(row))
        if not response['hasMoreData']:
            break
    else:
        raise ValueError('Nearby results exceed query budget')
    pages = set()
    for row in anchors:
        ix = int(row['sequenceIndex'])
        # Neighbouring frames on both sides of the nearest photo, including turns.
        for page in range(max(0,ix-20)//100+1,(ix+20)//100+2):
            pages.add((str(row['sequenceId']),page))
    if len(pages) > 20:
        raise ValueError('Too many sequences for a bounded check')
    rows = {}
    for seq,page in sorted(pages):
        url = API+f'?sequenceId={seq}&itemsPerPage=100&page={page}'
        response = cache.read(url)
        for row in response['data']:
            if str(row.get('sequenceId')) != seq:
                raise ValueError('Sequence identity changed')
            if _active(row):
                key = str(row['id'])
                if key in rows and rows[key] != row:
                    raise ValueError('Conflicting image metadata')
                rows[key] = row
    if not all(str(row['id']) in rows for row in anchors):
        raise ValueError('Missing sequence anchor')
    return rows


def _error(a,b):
    return abs((a-b+180)%360-180)


def classify(row, xy, arms, as_of, earliest):
    """Select an unambiguous inbound arm by angle, side distance and camera aim."""
    if not _active(row):
        return
    try:
        lon,lat,h,accuracy = [float(row[k]) for k in ('lng','lat','heading','gpsAccuracy')]
        shot = datetime.fromisoformat(row['shotDate']).date()
    except (ValueError,TypeError,KeyError):
        return
    if not (-180<=lon<=180 and -90<=lat<=90 and 0<=h<360 and 0<accuracy<=20 and shot<=as_of):
        return
    bearing,toward,distance = GEOD.inv(*xy,lon,lat)
    if not (10<=distance<=110 and _error(h,toward)<=40):
        return
    candidates = []
    for key, arm in arms.items():
        radial = arm['bearing']
        angle = math.radians(bearing-radial)
        along,off = distance*math.cos(angle),distance*math.sin(angle)
        err = _error(h,radial+180)
        if along < 9 or abs(off)>18 or err>35 or _error(bearing,radial)>33:
            continue
        candidates.append((key,along,off,err))
    if len(candidates)!=1:
        return
    key,along,off,err = candidates[0]
    return key,dict(id=str(row['id']),sequence_id=str(row['sequenceId']),
        sequence_index=int(row['sequenceIndex']),shot_date=shot.isoformat(),
        historical=shot<earliest,camera_lonlat=[lon,lat],heading_deg=h,
        reported_accuracy=accuracy,heading_error_deg=round(err,2),target_error_deg=round(_error(h,toward),2),
        station_ft=round(along*FT,2),offset_ft=round(off*FT,2),
        locator=API+str(row['id']),preview=None)


def _track(row, positions):
    """Reject unstable heading metadata at a stopped or slowly moving camera."""
    seq,ix = str(row['sequenceId']),int(row['sequenceIndex'])
    # Use a local baseline long enough that adjacent submeter GPS jitter cannot
    # supply a false 180 degree turn at an otherwise stationary camera.
    start = [positions[(seq,j)] for j in range(ix-6,ix) if (seq,j) in positions]
    end = [positions[(seq,j)] for j in range(ix+1,ix+7) if (seq,j) in positions]
    try:
        a,b = (start or [row])[0],(end or [row])[-1]
        course,_,distance = GEOD.inv(float(a['lng']),float(a['lat']),float(b['lng']),float(b['lat']))
        if 8<=distance<=250 and _error(course,float(row['heading']))<=45:
            return round(course%360,2)
    except (TypeError,ValueError,KeyError):
        pass
    return None


def _select(frames):
    """Retain up to three separated viewing distances per sequence."""
    groups = defaultdict(list)
    for rec in frames:
        group = (rec['sequence_id'],sum(rec['station_ft']>ft for ft in (90,200)))
        groups[group].append(rec)
    def quality(r):
        return (r['target_error_deg']+.2*abs(r['offset_ft']),r['reported_accuracy'],r['id'])
    return sorted((min(g,key=quality) for g in groups.values()),
                  key=lambda r:(r['historical'],-date.fromisoformat(r['shot_date']).toordinal(),
                                abs(r['station_ft']-105),r['id']))


def build(graph, keys, cache, out, as_of, earliest, previews=False):
    if earliest > as_of or not keys or len(keys)!=len(set(keys)):
        raise ValueError('Check the date window and requested junctions')
    records, visits = {},defaultdict(set)
    for key in sorted(keys):
        node = graph['nodes'][key]
        if not re.fullmatch('[a-zA-Z0-9_-]+',key) or node['kind']!='junction':
            raise ValueError('Expected an indexed junction')
        arms = {aid:graph['arms'][aid] for aid in node['legs']}
        if not arms or any(a['node']!=key for a in arms.values()):
            raise ValueError('Invalid arm membership')
        cache.used.clear()
        rows = _acquire(cache,node['xy'])
        positions={(str(row['sequenceId']),int(row['sequenceIndex'])):row for row in rows.values()}
        if len(positions)!=len(rows):
            raise ValueError('Overlapping sequence indices')
        grouped=defaultdict(list)
        unstable=defaultdict(int)
        for row in rows.values():
            found = classify(row,node['xy'],arms,as_of,earliest)
            if found:
                course=_track(row,positions)
                if course is None:
                    unstable[found[0]]+=1
                    continue
                found[1]['track_bearing_deg']=course
                grouped[found[0]].append(found[1])
        index = {}
        for aid in sorted(arms):
            frames = _select(grouped[aid])
            if frames and previews:
                rec=frames[0]
                url=rows[rec['id']]['imageLthUrl']
                dims=cache.read(url,preview=True)
                tag=sha256(url.encode()).hexdigest()
                rec['preview']=dict(cache_id=tag,sha256=cache.used[tag],pixels=dims)
            seqs={f['sequence_id'] for f in frames}
            for seq in seqs:
                visits[seq].add(key)
            status = ('no_match' if not frames else
                      'historical_only' if all(f['historical'] for f in frames) else 'candidate')
            index[aid]=dict(status=status,sequence_count=len(seqs),eligible_frames=len(grouped[aid]),
                            unstable_heading=unstable[aid],frames=frames)
        records[key]=dict(schema='sds.ground.v1',junction_id=key,provider='KartaView',
            attribution='KartaView contributors',license='https://creativecommons.org/licenses/by-sa/4.0/',
            terms='https://kartaview.org/terms',as_of=as_of.isoformat(),earliest=earliest.isoformat(),
            arms=index,limits=LIMITS,cache_digests=dict(cache.used),release_authorized=False)
    for key, record in records.items():
        record['shared_sequences']={k:sorted(v) for k,v in visits.items() if key in v and len(v)>1}
        _write(Path(out)/(key+'.json'),json.dumps(record,sort_keys=True,indent=2,
                                                   allow_nan=False).encode()+b'\n')
    return records


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index',type=Path,required=True)
    parser.add_argument('--junction',action='append',required=True)
    parser.add_argument('--out',type=Path,default=Path('production/ground'))
    parser.add_argument('--cache',type=Path,required=True)
    parser.add_argument('--as-of',type=date.fromisoformat,required=True)
    parser.add_argument('--earliest',type=date.fromisoformat,required=True)
    parser.add_argument('--fetch',action='store_true')
    parser.add_argument('--previews',action='store_true')
    args=parser.parse_args()
    build(json.loads(args.index.read_bytes()),args.junction,Cache(args.cache,args.fetch),
          args.out,args.as_of,args.earliest,args.previews)
