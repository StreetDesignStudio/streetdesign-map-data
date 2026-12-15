"""Private, dated source rasters for intersection marking analysis in Los Angeles.

python paint_imagery.py --index intersections.json --out images --cache cache --all --limit 8

The reference folder contains source receipts and native TIFFs from the independent
NAIP / USGS 2025 review. Additional sites come from USDA NAIP via Planetary Computer
and USGS 3DEP Entwine Point Tiles. Only the latter path needs laspy, lazrs, scipy.
Use --offline to require cached public inputs. No credentials or publishing.
For a graph-defined batch use --all, --bbox WEST SOUTH EAST NORTH or --junction ID.
Reference rasters are optional. With --sunset N they add the historical reference
set. With geographic filters they substitute only for the selected IDs.
Optional acquisition dependencies: laspy[lazrs], scipy. Requires Pillow and pyproj.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
from PIL import Image, TiffImagePlugin
from pyproj import Transformer


USDA = 'https://apps.geo.fpac.usda.gov/geo-imagery/rest/services/naip/conus_naip/ImageServer'
MPC = 'https://planetarycomputer.microsoft.com/api/'
EPT = 'https://usgs-lidar-public.s3.amazonaws.com/CA_LosAngeles_1_B23/'
RES = 0.12
SIDE = 800
NO_RELEASE = {'releaseAuthorized': False, 'status': 'historical_observation_only'}
UTC = dt.timezone.utc


def check(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def select(nodes, count=6):
    """One centrally ranked, unsplit junction per west-to-east stratum."""
    eligible = sorted(
        ((k, v) for k, v in nodes.items()
         if k.startswith('SUN-') and v['kind'] == 'junction'
         and len(v['legs']) in (3, 4) and not v['issues']),
        key=lambda pair: (pair[1]['xy'][0], pair[0]))
    check(0 <= count <= len(eligible), 'requested more sites than available')
    chosen = []
    for i in range(count):
        group = eligible[i*len(eligible)//count:(i+1)*len(eligible)//count]
        legs = 3 if i % 3 == 1 else 4
        _, pair = min(enumerate(group), key=lambda row: (
            len(row[1][1]['legs']) != legs, abs(2*row[0]-len(group)), row[0]))
        chosen.append(pair[0])
    return chosen


def graph_ids(nodes, *, bbox=None, ids=None, limit=None):
    """Use WGS84 junction coordinates. Keep complex approaches for private review."""
    if limit is not None:
        check(limit > 0, '--limit must be positive')
    if bbox is not None:
        west, south, east, north = bbox
        check(-180 <= west < east <= 180 and -90 <= south < north <= 90,
              'invalid WGS84 west south east north')
    selected = []
    for key in (sorted(nodes) if ids is None else dict.fromkeys(ids)):
        node = nodes.get(key)
        if not node or node.get('kind') != 'junction' or not node.get('legs'):
            check(ids is None, 'unknown, empty, or unresolved junction '+key)
            continue
        lon, lat = node['xy']
        check(math.isfinite(lon) and math.isfinite(lat), 'invalid junction coordinates')
        if bbox is None or (west <= lon <= east and south <= lat <= north):
            selected.append(key)
    return selected[:limit]


def location(node, epsg):
    lon, lat = node['xy']
    check(-119.1 < lon < -117 and 32 < lat < 35, 'outside LA project')
    return Transformer.from_crs(4326, epsg, always_xy=True).transform(lon, lat)


def geotiff(path, epsg, size, step, center):
    """Read back GeoTIFF tags, layout, and support. Reject shifted or empty tiles."""
    with Image.open(path) as im:
        check(im.size == (size, size), 'unexpected dimensions')
        keys = im.tag_v2[34735]
        refs = {keys[i]: keys[i+3] for i in range(4, len(keys), 4)
                if keys[i+1:i+3] == (0, 1)}
        check(refs.get(3072) == epsg and refs.get(1025, 1) == 1, 'wrong CRS or grid')
        sx, sy, _ = im.tag_v2[33550]
        col, row, _, x, y, _ = im.tag_v2[33922]
        check(col == row == 0 and abs(sx-step) < 1e-6 and abs(sy-step) < 1e-6,
              'wrong pixel spacing or corner')
        check(math.hypot(x+sx*size/2-center[0], y-sy*size/2-center[1]) < 3,
              'raster centered away from junction')
        a = np.asarray(im)
        if size == 400:
            check(im.mode == 'RGB', 'NAIP needs RGB bands 1 through 3')
            covered = np.any(a > 0, axis=2)
        else:
            check(a.ndim == 2 and a.dtype == np.uint16, 'intensity must be UInt16')
            covered = a > 0
        core = covered[size//3:2*size//3, size//3:2*size//3]
        check(covered.mean() >= .65 and core.mean() >= .65, 'insufficient raster support')
        p10, p90 = np.percentile(a[covered], [10, 90])
        check(p90 > p10, 'no contrast')
    return {'epsg': epsg, 'affine_gdal': [x, sx, 0., y, 0., -sy],
            'size': [size, size], 'pixel_m': step, 'sha256': sha(path),
            'quality': {'valid_fraction': round(float(covered.mean()), 7),
                        'central_fraction': round(float(core.mean()), 7),
                        'p10': float(p10), 'p90': float(p90),
                        'coverage_basis': 'nonzero all surfaces, including objects and vegetation'}}


def pack(out, key, node, aerial, intensity, selection):
    check(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}', key), 'invalid junction ID')
    dest = Path(out)/key
    dest.parent.mkdir(parents=True, exist_ok=True)
    receipt = dict(NO_RELEASE, junction_id=key, corridor=node['corridor'],
                   cross=node['cross'], xy=node['xy'], selection=selection)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        for role, (file, meta), n, step in [('aerial', aerial, 400, .6),
                                            ('intensity', intensity, SIDE, RES)]:
            target = Path(tmp)/(role+'.tif')
            shutil.copyfile(file, target)
            dt.date.fromisoformat(meta['date'])
            details = geotiff(target, meta['epsg'], n, step, location(node, meta['epsg']))
            check(meta.get('sha256', details['sha256']) == details['sha256'], 'hash mismatch')
            receipt[role] = {**meta, **details}
        source = Path(tmp)/'source.json'
        source.write_text(json.dumps(receipt, sort_keys=True, indent=2)+'\n')
        dest.mkdir(exist_ok=True)
        (dest/'source.json').unlink(missing_ok=True)
        for name in ('aerial.tif', 'intensity.tif', 'source.json'):
            os.replace(Path(tmp)/name, dest/name)
    return receipt


def import_reference(root, nodes, out, keys=None):
    root = Path(root)
    tile = read(root/'USGS_receipt.json')
    records = {row['name']: row for row in tile['sites']}
    for a in sorted(root.glob('USDA_NAIP_*_*.json')):
        data = read(a)
        key = data['approach_junction']
        if keys is not None and key not in keys:
            continue
        r = records[a.name.split('_')[2]]
        check(Path(r['tiff']).name == r['tiff'], 'expected a local reference tile')
        first, last = r['first_return_utc_in_window'], r['last_return_utc_in_window']
        check(first[:10] == last[:10], 'multiple dates in USGS reference')
        aerial = (a.with_suffix('.tif'), dict(date=data['date'], source=data['source_org'],
                  epsg=data['epsg'], sha256=data['sha256'], reproducibility=data))
        laser = (root/r['tiff'], dict(date=first[:10], source=tile['credit'], epsg=6340,
                 sha256=r['tiff_sha256'], reproducibility={
                     **{k: v for k, v in tile.items() if k != 'sites'}, 'site': r,
                     'grid_method': 'Last non-withheld returns excluding classes 7/18. '
                     'Three nearest within 0.42 m. Weight 1/(d^2+0.04^2). Zero is nodata.'}))
        pack(out, key, nodes[key], aerial, laser, 'existing reference site')
        yield key


def day_utc(stamp):
    return dt.datetime.fromtimestamp(stamp/1000, UTC).date().isoformat()


def catalog_crop(item, xy):
    prop = item['properties']
    check(prop['proj:code'] == 'EPSG:26911', 'unexpected NAIP CRS')
    p, rot, x0, rot2, dy, y0 = prop['proj:transform'][:6]
    check(p == .6 and dy == -.6 and rot == rot2 == 0, 'unsupported NAIP grid')
    x, y = xy
    h, w = prop['proj:shape']
    c, r = round((x-x0)/p)-200, round((y0-y)/p)-200
    if c < 0 or r < 0 or c+400 > w or r+400 > h:
        return None
    bounds = [x0+p*c, y0-p*(r+400), x0+p*(c+400), y0-p*r]
    bbox = ','.join(str(round(v, 1)) for v in bounds)
    query = urlencode(dict(collection='naip', item=item['id'], assets='image',
                           asset_bidx='image|1,2,3', coord_crs='EPSG:26911',
                           dst_crs='EPSG:26911', resampling='nearest', reproject='nearest',
                           return_mask='false'))
    return MPC+'data/v1/item/bbox/'+bbox+'/400x400.tif?'+query


def acquire_naip(node, cache):
    center = location(node, 26911)
    params = dict(where='1=1', geometryType='esriGeometryPoint',
                  geometry=','.join(map(str, node['xy'])), inSR=4326,
                  spatialRel='esriSpatialRelIntersects', outFields='*',
                  returnGeometry='false', f='json')
    query = USDA+'/query?'+urlencode(params)
    data = cache.json(query)
    rows = [v['attributes'] for v in data['features']]
    for row in sorted(rows, key=lambda a: a['Name']):
        if row['year_ts'] != 2024 or row['ST'] != 'CA' or row['Category'] != 1:
            continue
        item_id = 'ca_'+row['Name']
        check(re.fullmatch('ca_m_[0-9]+_[a-z]+_11_060_2024[0-9]{4}', item_id),
              'unexpected California USDA item')
        stac = MPC+'stac/v1/collections/naip/items/'+item_id
        item = cache.json(stac)
        when = day_utc(row['QQDATE'])
        check(item['id'] == item_id and item['properties']['datetime'][:10] == when
              and item_id.endswith(when.replace('-', '')), 'NAIP date mismatch')
        crop = catalog_crop(item, center)
        if crop:
            return cache.fetch(crop, '.tif'), dict(
                date=when, source='USDA FPAC-BC Geospatial Enterprise Operations Branch, NAIP',
                epsg=26911, reproducibility=dict(
                    item=item_id, catalog=USDA+'/'+str(row['OBJECTID'])+'?f=pjson',
                    stac=stac, original=item['assets']['image']['href'], locator=crop,
                    bands='RGB 1,2,3, native grid, nearest'))
    raise ValueError('no single 2024 NAIP tile contains full crop')


def covering_sources(manifest, x, y, radius):
    def covers(bounds):
        return (bounds[0] <= x+radius and bounds[3] >= x-radius and
                bounds[1] <= y+radius and bounds[4] >= y-radius)
    hits = [s for s in manifest if s['inserted'] and covers(s['bounds'])]
    check(hits, 'no USGS source coverage')
    return hits


def ept_nodes(bounds, x, y, radius, low, high, hierarchy):
    """Intersect actual Entwine cubes, descending referenced hierarchy pages."""
    x0, y0, z0, x1, _, _ = bounds
    visited = set()

    def descend(page):
        check(page not in visited, 'recursive EPT index')
        visited.add(page)
        for k, n in hierarchy(page).items():
            d, a, b, c = map(int, k.split('-'))
            check(0 <= d <= 24 and min(a, b, c) >= 0, 'invalid EPT address')
            s = (x1-x0)/2**d
            if (x0+a*s > x+radius or x0+(a+1)*s < x-radius or
                    y0+b*s > y+radius or y0+(b+1)*s < y-radius or
                    z0+c*s > high or z0+(c+1)*s < low):
                continue
            if n == -1:
                yield from descend(k)
            elif d >= 5 and n > 0:
                yield k, n

    return dict(descend('0-0-0-0'))


def gps_utc(adjusted):
    # Original LAS global encoding bit 0 set. 18 GPS–UTC leap seconds in 2023.
    check(350_000_000 < adjusted < 430_000_000, 'invalid adjusted GPS timestamp')
    return dt.datetime(1980, 1, 6, tzinfo=UTC)+dt.timedelta(
        seconds=float(adjusted)+1_000_000_000-18)


def one_day(pts, x, y):
    """Maximize distinct occupied 1 m cells, then point count and recency."""
    days = np.floor((pts[:, 3]+1_000_000_000-18)/86400).astype(int)
    scores = {}
    rows = {}
    for day in np.unique(days):
        q = pts[days == day]
        date = gps_utc(q[0, 3]).date().isoformat()
        ix, iy = np.floor(q[:, 0]-x), np.floor(q[:, 1]-y)
        occupied = len(np.unique(100*ix+iy))
        scores[date] = {'occupied_m2': occupied, 'returns': len(q)}
        rows[date] = q
    selected = max(scores, key=lambda d: (scores[d]['occupied_m2'], scores[d]['returns'], d))
    return rows[selected], scores


def ept_points(path, expected, transform, x, y):
    import laspy
    a = laspy.read(path)
    check(len(a) == expected, 'EPT node count mismatch')
    east, north = transform.transform(a.x, a.y)
    mask = ((abs(east-x) < 49) & (abs(north-y) < 49) &
            (a.return_number == a.number_of_returns) & (a.withheld == 0) &
            (a.classification != 7) & (a.classification != 18))
    return np.column_stack((east[mask], north[mask], a.intensity[mask],
                            a.gps_time[mask], a.point_source_id[mask]))


def surface(points, x, y, side=SIDE):
    from scipy.spatial import cKDTree
    check(len(points) > 0, 'no usable lidar returns')
    tree = cKDTree(points[:, :2])
    axis = (np.arange(side)+.5-side/2)*RES
    raw = np.zeros((side, side), dtype=np.uint16)
    values = np.append(points[:, 2], 0)
    for start in range(0, side, 80):
        xx, yy = np.meshgrid(x+axis, y-axis[start:start+80])
        d, ids = tree.query(np.column_stack([xx.ravel(), yy.ravel()]), k=3,
                            distance_upper_bound=.42)
        weights = 1/(d*d+.04**2)
        total = weights.sum(axis=1)
        numerator = (weights*values[ids]).sum(axis=1)
        z = np.divide(numerator, total, out=np.zeros_like(total), where=total > 0)
        raw[start:start+80] = np.rint(z.reshape(xx.shape)).astype(np.uint16)
    return raw


def write_intensity(path, array, x, y):
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    tags[33550] = (RES, RES, 0.)
    tags[33922] = (0., 0., 0., x-48., y+48., 0.)
    tags[34735] = (1, 1, 0, 4, 1024, 0, 1, 1, 1025, 0, 1, 1,
                   3072, 0, 1, 26911, 3076, 0, 1, 9001)
    tags[42113] = '0'
    Image.fromarray(array).save(path, format='TIFF', tiffinfo=tags)


def acquire_ept(node, cache, output, workers=3):
    meta = cache.json(EPT+'ept.json')
    check(meta['srs']['horizontal'] == '3857' and meta['dataType'] == 'laszip',
          'unsupported point cloud coordinate system or format')
    mx, my = location(node, 3857)
    x, y = map(round, location(node, 26911))
    # 49 m window including IDW halo and center rounding, scaled to Web Mercator.
    radius = math.ceil(50/math.cos(math.radians(node['xy'][1])))
    hits = covering_sources(cache.json(EPT+'ept-sources/manifest.json'), mx, my, radius)
    originals = []
    for item in hits:
        name = item['metadataPath']
        check(re.fullmatch(r'[A-Za-z_0-9.-]+\.json', name), 'invalid source path')
        url = EPT+'ept-sources/'+name
        record = cache.json(url)
        source = record['metadata']['readers.las']
        check(source['global_encoding'] & 1 and source['comp_spatialreference'].startswith(
            'COMPD_CS["NAD83(2011) / UTM zone 11N'), 'unresolved LAS time or projection')
        check(record['pipeline'][1:] == [{'out_srs': 'EPSG:3857', 'type': 'filters.reprojection'}],
              'unexpected USGS EPT processing')
        originals.append(dict(metadata=url, global_encoding=source['global_encoding'],
                              sha256=sha(cache.fetch(url, '.json'))))
    spans = ept_nodes(meta['bounds'], mx, my, radius, min(s['bounds'][2] for s in hits),
                      max(s['bounds'][5] for s in hits),
                      lambda key: cache.json(EPT+'ept-hierarchy/'+key+'.json'))
    check(spans and len(spans) <= 256, 'missing or unexpectedly large EPT selection')
    transformer = Transformer.from_crs(3857, 26911, always_xy=True)

    def read_node(k):
        path = cache.fetch(EPT+'ept-data/'+k+'.laz', '.laz')
        return dict(node=k, sha256=sha(path), count=spans[k]), ept_points(
            path, spans[k], transformer, x, y)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        receipts, arrays = zip(*pool.map(read_node, sorted(spans)))
    pts = np.vstack(arrays)
    check(len(pts) > 0, 'empty point window')
    pts, by_day = one_day(pts, x, y)
    first, last = (gps_utc(t) for t in (pts[:, 3].min(), pts[:, 3].max()))
    check(first.year in (2023, 2024) and first.date() == last.date(), 'mixed or unexpected flight dates')
    write_intensity(output, surface(pts, x, y), x, y)
    ids, ns = np.unique(pts[:, 4], return_counts=True)
    receipt = dict(project=EPT+'ept.json', nodes_base=EPT+'ept-data/', nodes=list(receipts),
                   sources=originals, available_utc_days=by_day, source_crs='EPSG:6340', intermediate_crs='EPSG:3857',
                   first_utc=first.isoformat(), last_utc=last.isoformat(),
                   clock='Original LAS header, adjusted GPS seconds minus 18 s. '
                         'The derivative EPT node time flag can be inconsistent.',
                   returns_by_flight={str(int(k)): int(n) for k, n in zip(ids, ns)},
                   method='Highest 1 m cell support on a single UTC day. Depth >=5, 98 m window, last returns excluding withheld and classes '
                          '7/18, 3 nearest within 0.42 m, 1/(d²+0.04²), zero is nodata. '
                          'Native survey reprojected via Web Mercator. Check registration.')
    return output, dict(date=first.date().isoformat(), source='USGS 3DEP CA_LosAngeles_1_B23',
                        epsg=26911, reproducibility=receipt)


class Cache:
    """Content receipts identify every node. URL caching avoids repeat public requests."""
    def __init__(self, root, offline=False):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.offline = offline

    def fetch(self, url, suffix):
        check(url.startswith((USDA+'/', MPC, EPT)), 'unsupported imagery source')
        check(suffix in ('.tif', '.laz', '.json'), 'unsupported cache type')
        dst = self.root/(hashlib.sha256(url.encode()).hexdigest()+suffix)
        if dst.exists():
            return dst
        if self.offline:
            raise FileNotFoundError(url)
        for attempt in range(3):
            try:
                with urlopen(url, timeout=60) as response:
                    data = response.read(32*1024*1024+1)
                check(0 < len(data) <= 32*1024*1024, 'unexpected response length')
                if suffix == '.json':
                    parsed = json.loads(data)
                    check(not isinstance(parsed, dict) or 'error' not in parsed,
                          'provider returned an error')
                elif suffix == '.laz':
                    check(data[:4] == b'LASF', 'unexpected point cloud type')
                else:
                    check(data[:2] in (b'II', b'MM'), 'unexpected TIFF type')
                with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as tmp:
                    tmp.write(data)
                os.replace(tmp.name, dst)
                return dst
            except OSError as exc:
                if attempt == 2 or getattr(exc, 'code', 0) in (400, 401, 403, 404):
                    raise
                time.sleep((15 if getattr(exc, 'code', 0) == 429 else 2)*2**attempt)

    def json(self, url):
        return read(self.fetch(url, '.json'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--workers', type=int, choices=range(1, 7), default=3)
    parser.add_argument('--limit', type=int, help='maximum number of selected junctions')
    sites = parser.add_mutually_exclusive_group()
    sites.add_argument('--junction', action='append', help='explicit ID, repeatable')
    sites.add_argument('--selection', type=Path, help='ordered JSON list of graph junction IDs')
    sites.add_argument('--all', action='store_true', help='all graph junctions in ID order')
    sites.add_argument('--bbox', type=float, nargs=4, metavar=('WEST', 'SOUTH', 'EAST', 'NORTH'),
                       help='inclusive WGS84 bounds')
    sites.add_argument('--sunset', type=int, help='explicit stratified validation sample')
    args = parser.parse_args(argv)
    nodes = read(args.index)['nodes']
    cache = Cache(args.cache, args.offline)
    if args.selection:
        args.junction = read(args.selection)
        if (not isinstance(args.junction, list) or not args.junction or
                not all(isinstance(k, str) and k for k in args.junction) or
                len(args.junction) != len(set(args.junction))):
            parser.error('--selection requires a nonempty list of unique junction IDs')
    if args.limit is not None and args.limit <= 0:
        parser.error('--limit must be positive')
    if args.sunset is not None:
        ids = graph_ids(nodes, ids=select(nodes, args.sunset), limit=args.limit)
        label = f'Sunset {args.sunset} longitude strata, repeating 4/3/4 leg preference'
    elif args.all or args.bbox or args.junction:
        ids = graph_ids(nodes, bbox=args.bbox, ids=args.junction, limit=args.limit)
        label = ('explicit inventory selection' if args.junction else
                 'WGS84 bounds '+str(args.bbox) if args.bbox else 'all graph junctions')
    elif args.reference:
        refs = sorted(read(p)['approach_junction'] for p in args.reference.glob('USDA_NAIP_*_*.json'))
        ids = graph_ids(nodes, ids=refs, limit=args.limit)
        label = 'reference'
    else:
        parser.error('select --all, --bbox, --junction, --sunset or --reference')
    if args.reference:
        keys = None if args.sunset is not None else set(ids)
        for key in import_reference(args.reference, nodes, args.out, keys):
            print('reference', key, flush=True)
            if key in ids:
                ids.remove(key)
    failed = []
    for key in ids:
        try:
            node = nodes[key]
            check(node['kind'] == 'junction', 'grade or junction unresolved')
            aerial = acquire_naip(node, cache)
            with tempfile.TemporaryDirectory(dir=cache.root) as work:
                intensity = acquire_ept(node, cache, Path(work)/'raw.tif', args.workers)
                result = pack(args.out, key, node, aerial, intensity, label)
            print('acquired', key, result['intensity']['date'], result['aerial']['date'],
                  flush=True)
        except Exception as exc:
            failed.append(key)
            print('held', key, repr(exc), flush=True)
    if failed:
        raise SystemExit('Imagery acquisition incomplete for '+', '.join(failed))


if __name__ == '__main__':
    main()
