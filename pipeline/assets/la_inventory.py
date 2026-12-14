"""Build reproducible LA inventory counts and queue from immutable map inputs, not layer extents.

Coordinates for counting use the entire DPW land polygons in State Plane V.
The compact web outlines are for navigation only. No source feature is moved.
"""
from pathlib import Path
from collections import Counter, defaultdict
from hashlib import sha256
import argparse, gzip, json, math, unicodedata, urllib.request, os
import numpy as np
import pyproj, shapefile, shapely as sh
from shapely.geometry import shape, mapping
import mapbox_vector_tile as mvt
from pmtiles.reader import MmapSource, Reader, all_tiles

EDITION = '152d7d9b48a1587f18ccceaa65608c1c173f821a'
REPO = 'https://raw.githubusercontent.com/StreetDesignStudio/streetdesign-map-data/'+EDITION+'/data/'
DPW = 'https://dpw.gis.lacounty.gov/dpw/rest/services/CityBoundaries/MapServer/'
TIGER = 'https://www2.census.gov/geo/tiger/TIGER2025/PLACE/tl_2025_06_place.zip'
REGIONAL = ['signs','intersection_control','street_lights','parking_meters','street_trees','bus_shelters','transit_stops']
LA,UNINC,SIMI = 'Los Angeles','Unincorporated','Simi Valley'
GEOM = {f'geom{i}.geojson': f'{DPW}{i}/query?where=1%3D1&outFields=*&outSR=2229&f=geojson' for i in (0,1)}
TILES = {'citywide_physical_assets.pmtiles':'basemap/2026-12-06/', 'assets_recon.pmtiles':'basemap/2026-12-08-burpas-r5/'}
URLS = {**GEOM, 'tl_2025_06_place.zip': TIGER, **{n: REPO+p+n for n,p in TILES.items()}}
for k in REGIONAL:
    for ext in ['.geojsonl.gz','.json']:
        filename='socal_'+k+ext
        URLS[filename]=REPO+'downloads/socal-assets-2026-12-08-deduplicated/'+filename
TO_LOCAL=pyproj.Transformer.from_crs(4326,2229,always_xy=True).transform
TO_WORLD=pyproj.Transformer.from_crs(2229,4326,always_xy=True).transform
TIGER_XY=pyproj.Transformer.from_crs(4269,2229,always_xy=True).transform
REVIEW_STATES={'gsv_meta_only','gsv_unconfirmed','gsv_veh_occ'}
NON_CODES={'','SIGN','GUIDE','D-SIGN','SIGN-OBS','SP'}

def dump(path,data):
    path.write_text(json.dumps(data,separators=(',',':'),ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n',encoding='utf8')

def inputs(root,fetch=False):
    root.mkdir(parents=True,exist_ok=True)
    manifest={}
    for name,url in URLS.items():
        f=root/name
        if not f.exists() and fetch:
            print('Reading', name,flush=True)
            tmp=f.with_suffix(f.suffix+'.part')
            urllib.request.urlretrieve(url,tmp)
            tmp.replace(f)
        if not f.is_file() or not f.stat().st_size:
            raise ValueError('Missing or empty input: '+name)
        manifest[name]={'url':url,'sha256':sha256(f.read_bytes()).hexdigest(),'bytes':f.stat().st_size}
    return manifest

def norm(name):
    return unicodedata.normalize('NFKD',name).encode('ascii','ignore').decode().strip().lower()

def borders(cities,lines):
    """Test five actual pairs of opposite land parcels. Polygon vertices need not coincide."""
    names=list(cities)
    tree=sh.STRtree(list(cities.values()))
    sides=defaultdict(list)
    for f in lines:
        p=f['properties']
        if p['BDRY_TYPE'].lower()!='land city': continue
        for line in sh.get_parts(shape(f['geometry'])):
            if not line.length or not cities[LA].intersects(line.buffer(.03)):continue
            votes=Counter()
            for fraction in (.125,.35,.5,.65,.875):
                d=line.length*fraction
                m=line.interpolate(d); a=line.interpolate(max(0,d-.01)); b=line.interpolate(min(line.length,d+.01))
                angle=math.atan2(b.y-a.y,b.x-a.x)
                pair=[]
                for side in (-.5,.5):
                    pt=sh.Point(m.x-side*math.sin(angle),m.y+side*math.cos(angle))
                    owners=tree.query(pt,predicate='within')
                    if len(owners)==1:pair.append(names[owners[0]])
                if len(set(pair))==2 and LA in pair:votes[next(c for c in pair if c!=LA)]+=1
            for neighbor,count in votes.items():
                if count>=4 and neighbor!=UNINC:sides[neighbor].append(p['OBJECTID'])
    return {c:sorted(set(ids)) for c,ids in sides.items()}

def geography(root):
    raw,lines=[json.loads((root/f'geom{i}.geojson').read_text())for i in (1,0)]
    for data in (raw,lines):
        if data.get('exceededTransferLimit') or data.get('crs',{}).get('properties',{}).get('name')!='EPSG:2229':
            raise ValueError('DPW truncated or unexpected CRS')
    groups=defaultdict(list)
    for f in raw['features']:
        if f['properties']['FEAT_TYPE']=='Land':
            groups[f['properties']['CITY_NAME']].append(sh.make_valid(shape(f['geometry'])))
    cities={n:sh.union_all(g) for n,g in sorted(groups.items())}
    if len(cities)!=89 or UNINC not in cities: raise ValueError('Reconcile changed LA County roster')
    sh.prepare(cities[LA])
    land=borders(cities,lines['features'])
    # Independent cross-check against Census, including the one cross-county border.
    places={}; ids={}
    with shapefile.Reader(str(root/'tl_2025_06_place.zip')) as reader:
        for rec in reader.iterShapeRecords():
            if not rec.record['CLASSFP'].startswith('C'):continue
            n=rec.record['NAME']
            ids[norm(n)]=rec.record['GEOID']
            if rec.shape.bbox[0]<-118 and rec.shape.bbox[2]>-119 and rec.shape.bbox[1]<34.6 and rec.shape.bbox[3]>33.5:
                places[n]=shape(rec.shape.__geo_interface__)
    census={n for n,g in places.items() if n!=LA and g.boundary.intersection(places[LA].boundary).length>0}
    # TIGER incorporates parts of the Pacific. Require the DPW coast to be clear of the entire water-only contact.
    if {norm(n)for n in census}-{norm(n)for n in land}!={'malibu','simi valley'} or not {norm(n)for n in land}<={norm(n)for n in census}:
        raise ValueError('Changed land adjacency. Check DPW lines and TIGER together.')
    offshore=sh.transform(places[LA].boundary.intersection(places['Malibu'].boundary),TIGER_XY,interleaved=False)
    coast=[shape(f['geometry']) for f in lines['features'] if f['properties']['BDRY_TYPE']=='coast']
    if min(sh.distance(offshore,coast))<=0:raise ValueError('Check coastal adjacency')
    cities[SIMI]=sh.transform(places[SIMI],TIGER_XY,interleaved=False)
    if cities[SIMI].distance(cities[LA])>5:raise ValueError('Check Ventura border')
    phases={'city':[LA],'neighbors':[LA]+sorted(land)+[SIMI],'county':[LA]+sorted(land)+sorted(set(groups)-set(land)-{UNINC,LA})+[UNINC]}
    geoid={n:ids[norm(n)] if n!=UNINC else '06037-unincorporated' for n in cities}
    return cities,phases,geoid,land

def classify(a):
    k=a.get('asset_type','unknown')
    held=a.get('v') in REVIEW_STATES
    if k in ('mutcd_sign','signpost'):
        if held or a.get('src')=='mly_3d_sign_back' or str(a.get('label') or '') in NON_CODES:return 'sign_review'
        return 'sign_labeled'
    if a.get('asset')=='Signalized intersection':return 'signal_site'
    if held:return k+'_review'
    return k

def tile_points(path,stats):
    """Use one zoom and half-open tile interiors. Explicitly count every reject."""
    with path.open('rb') as fp:
        src=MmapSource(fp); hdr=Reader(src).header(); zoom=hdr['max_zoom']
        stats['max_zoom']=zoom
        for (z,x,y),payload in all_tiles(src):
            if z!=zoom:continue
            layers=mvt.decode(gzip.decompress(payload) if payload[:2]==b'\x1f\x8b' else payload,
                              default_options={'y_coord_down':True})
            for layer in layers.values():
                size=layer['extent']
                for f in layer['features']:
                    g=f['geometry'];p=f['properties']
                    if g['type'] not in ('Point','MultiPoint'):
                        stats['nonpoint_parts']+=1;continue
                    for u,v in ([g['coordinates']] if g['type']=='Point' else g['coordinates']):
                        stats['decoded_points']+=1
                        if not (0<=u<size and 0<=v<size):
                            stats['tile_buffer_copies']+=1;continue
                        lon=(x+u/size)/(2**z)*360-180
                        lat=math.degrees(math.atan(math.sinh(math.pi*(1-2*(y+v/size)/(2**z)))))
                        yield lon,lat,classify(p)

def agency_eligible(key,p):
    """Keep non-operating and evidence-poor rows in a distinct review count."""
    status=p.get('status')
    if key=='signs':
        return status=='ACTIVE' and p.get('sgn_status')=='OPERATING' and str(p.get('sgn_code') or '').strip() not in NON_CODES
    if key=='street_lights':return status=='ACTIVE'
    if key=='intersection_control':
        return status not in {'Future','FUTURE','Approved','Approved N/B FLASHER','INACTIVE','T&L PENDING','Eliminated?'} and p.get('gisstatus')!='Future'
    if key=='parking_meters':return status!='Bagged'
    if key=='bus_shelters':
        return (p.get('add_shelter_status') in {'Existing Non-Ad Shelter','Existing Ad Shelters in Need of Upgrades',
               'Existing Ad Shelters','Existing Ad Shelters with Planned Upgrades'} or
               p.get('existing_amenities') in {'Ad Shelter','Marv. shltr','Stop on Metro property (Metro shelter)'})
    if key=='transit_stops':return p.get('status_code') in (None,'Active')
    if key=='street_trees':return p.get('status_text') in (None,'Active')
    raise ValueError('Unregistered point source: '+key)

def agency_points(root,key,stats):
    src='socal_'+key
    expected=int(json.loads((root/(src+'.json')).read_text())['count'])
    with gzip.open(root/(src+'.geojsonl.gz'),'rt',encoding='utf8') as stream:
        for row in stream:
            f=json.loads(row); stats['source_records']+=1
            if (f.get('geometry') or {}).get('type')!='Point':
                stats['nonpoint_parts']+=1;continue
            x,y=f['geometry']['coordinates'][:2]
            ok=agency_eligible(key,f['properties'])
            stats['eligible' if ok else 'review']+=1
            yield x,y,src if ok else src+'_review'
    if stats['source_records']!=expected:raise ValueError('Source count mismatch: '+src)

def locate(cities,x,y):
    """Assign each interior point once. Never give boundary ties to the first polygon."""
    index=np.full(len(x),-1,dtype=np.int16)
    for i,g in enumerate(cities.values()):
        w,s,e,n=g.bounds
        mask=np.flatnonzero((x>=w)&(y>=s)&(x<=e)&(y<=n))
        if not len(mask):continue
        sh.prepare(g)
        inside=sh.contains_xy(g,x[mask],y[mask])
        hit=mask[inside]
        index[hit]=np.where(index[hit]==-1,i,-2)
        check=mask[~inside]
        boundary=check[sh.intersects_xy(g,x[check],y[check])]
        index[boundary]=-2
    return index

def tally(rows,cities,totals,stats):
    names=list(cities)
    def batch(items):
        X,Y,K=zip(*items)
        x,y=TO_LOCAL(np.asarray(X),np.asarray(Y))
        if not (np.isfinite(x).all() and np.isfinite(y).all()):raise ValueError('Invalid coordinates')
        idx=locate(cities,x,y)
        for (i,k),count in Counter(zip(idx.tolist(),K)).items():
            stats['counted' if i>=0 else 'boundary_or_overlap' if i==-2 else 'outside_land']+=count
            if i>=0:totals[names[i]][k]+=count
    pending=[]
    for rec in rows:
        pending.append(rec)
        if len(pending)>=50000:batch(pending);pending=[]
    if pending:batch(pending)
    check=stats['counted']+stats['outside_land']+stats['boundary_or_overlap']
    if 'decoded_points' in stats: check+=stats['tile_buffer_copies']; target=stats['decoded_points']
    else:check+=stats['nonpoint_parts'];target=stats['source_records']
    if check!=target:raise ValueError('Point conservation failed')

def outline(g):
    # Generalize navigation geometry only. Never used to assign records or clip CAD.
    g=sh.transform(g.simplify(65,preserve_topology=True),TO_WORLD,interleaved=False)
    return json.loads(sh.to_geojson(sh.set_precision(g,1.e-6)))

def build(root,out,fetch=False,lock=None):
    manifest=inputs(root,fetch)
    if lock and json.loads(lock.read_text())!=manifest:raise ValueError('Source drift. Review and pin a new edition.')
    cities,phases,geoid,land=geography(root)
    totals=defaultdict(Counter);checks=defaultdict(Counter)
    for path in TILES:
        stat=checks[path];tally(tile_points(root/path,stat),cities,totals,stat);print(path,stat,flush=True)
    for key in REGIONAL:
        stat=checks[key];tally(agency_points(root,key,stat),cities,totals,stat);print(key,stat,flush=True)
    result={'sourceCommit':EDITION,'schema':1,'areas':{},'scopes':{},'checks':checks,'dpwLines':land}
    for n,g in cities.items():
        result['areas'][geoid[n]]={'name':n,'counts':dict(totals[n]),'county':'111' if n==SIMI else '037'}
    shapes=[]
    for name,areas in phases.items():
        g=sh.union_all([cities[n] for n in areas],grid_size=.01)
        poly=outline(g)
        counts=sum((totals[n] for n in areas),Counter())
        result['scopes'][name]={'ids':[geoid[n]for n in areas],'counts':dict(counts),'bounds':list(shape(poly).bounds)}
        shapes.append({'type':'Feature','properties':{'reach':name},'geometry':poly})
        print(name,len(areas),counts,flush=True)
    out.mkdir(parents=True,exist_ok=True)
    dump(out/'inventory.json',result);dump(out/'source-lock.json',manifest)
    dump(out/'focus.geojson',{'type':'FeatureCollection','features':shapes})

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('inputs',type=Path);a.add_argument('out',type=Path)
    a.add_argument('--fetch',action='store_true');a.add_argument('--lock',type=Path)
    args=a.parse_args();build(args.inputs,args.out,args.fetch,args.lock)
