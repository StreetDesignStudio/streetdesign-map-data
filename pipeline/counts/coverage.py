"""Coverage of the combined count and speed layer against Census TIGER 2025 roads.

Usage: python3 coverage.py COMBINED_GEOJSON TIGER_DIR OUT_DIR
Denominator: TIGER/Line 2025 all-roads edges for the 7 SoCal counties, MTFCC
S1100 (primary), S1200 (secondary) and S1400 (local neighborhood road, city street);
ramps, service drives, alleys, private roads, trails and paths are excluded.
Edges are cut into pieces of at most 400 m (1/4 mile), so one count on a long rural
or freeway edge does not mark miles of road as covered. A piece counts as covered
when any count or speed feature lies within 30 m of it. Miles are measured in EPSG:3310 (CA Albers).
Outputs coverage_by_county.csv, coverage_by_city.csv and coverage.json.
"""
import json, pathlib, sys
import geopandas as gpd, pandas as pd

COUNTIES = {'06025': 'Imperial', '06037': 'Los Angeles', '06059': 'Orange', '06065': 'Riverside',
            '06071': 'San Bernardino', '06073': 'San Diego', '06111': 'Ventura'}
CLASS = {'S1100': 'Freeway / primary', 'S1200': 'Highway / secondary', 'S1400': 'City and county streets'}
src, tiger, out = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]); out.mkdir(parents=True, exist_ok=True)
pts = gpd.read_file(src).to_crs(3310)
roads = []
for fips, name in COUNTIES.items():
    r = gpd.read_file(tiger / f'tl_2025_{fips}_roads.zip')
    r = r[r.MTFCC.isin(CLASS)].to_crs(3310); r['county'] = name; roads.append(r[['LINEARID', 'MTFCC', 'county', 'geometry']])
roads = gpd.GeoDataFrame(pd.concat(roads, ignore_index=True), crs=3310).explode(index_parts=False).reset_index(drop=True)
from shapely.ops import substring
def pieces(g, step=400.0):
    n = max(1, int(-(-g.length // step)))
    return [substring(g, i * g.length / n, (i + 1) * g.length / n) for i in range(n)]
roads['geometry'] = roads.geometry.map(pieces)
roads = gpd.GeoDataFrame(roads.explode('geometry', ignore_index=True), geometry='geometry', crs=3310)
roads['miles'] = roads.length / 1609.344
places = gpd.read_file(tiger / 'tl_2025_06_place.zip').to_crs(3310)
places = places[places.CLASSFP.isin(['C1'])][['NAME', 'geometry']]  # incorporated cities
roads['rid'] = range(len(roads))
mid = roads.copy(); mid['geometry'] = roads.interpolate(0.5, normalized=True)
city = gpd.sjoin(mid, places, how='left', predicate='within')[['rid', 'NAME']].drop_duplicates('rid')
roads = roads.merge(city, on='rid', how='left').rename(columns={'NAME': 'city'})
roads['city'] = roads['city'].fillna('Unincorporated')
for k in ['count', 'speed', 'any']:
    sel = pts if k == 'any' else pts[pts['volume'].notna()] if k == 'count' else pts[pts['p85_mph'].notna()]
    hit = gpd.sjoin(roads[['rid', 'geometry']], gpd.GeoDataFrame(geometry=sel.buffer(30), crs=3310), how='inner', predicate='intersects')
    roads['cov_' + k] = roads.rid.isin(set(hit.rid))

def table(by):
    g = roads.groupby(by)
    t = pd.DataFrame({'road_miles': g.miles.sum().round(1)})
    for k in ['any', 'count', 'speed']:
        t[f'{k}_miles'] = roads[roads['cov_' + k]].groupby(by).miles.sum().reindex(t.index).fillna(0).round(1)
        t[f'{k}_pct'] = (100 * t[f'{k}_miles'] / t.road_miles).round(2)
    return t.reset_index()

by_county = table(['county']); by_cc = table(['county', 'MTFCC']); by_city = table(['county', 'city'])
pts_city = gpd.sjoin(pts, places, how='left', predicate='within').groupby('NAME').size()
by_city['features'] = by_city.city.map(pts_city).fillna(0).astype(int)
by_county.to_csv(out / 'coverage_by_county.csv', index=False); by_city.to_csv(out / 'coverage_by_city.csv', index=False)
by_cc.to_csv(out / 'coverage_by_county_class.csv', index=False)
tot = {k: round(float(roads[roads['cov_' + k]].miles.sum()), 1) for k in ['any', 'count', 'speed']}
summary = {'denominator': 'TIGER/Line 2025 roads, MTFCC S1100+S1200+S1400, 7 SoCal counties', 'road_miles': round(float(roads.miles.sum()), 1),
           'covered_miles': tot, 'covered_pct': {k: round(100 * v / roads.miles.sum(), 2) for k, v in tot.items()},
           'by_class': {CLASS[m]: {'miles': round(float(roads[roads.MTFCC == m].miles.sum()), 1),
                                    'pct_any': round(100 * float(roads[(roads.MTFCC == m) & roads.cov_any].miles.sum()) / float(roads[roads.MTFCC == m].miles.sum()), 2)} for m in CLASS},
           'piece_max_m': 400, 'buffer_m': 30, 'cities_total': int((by_city.city != 'Unincorporated').sum()),
           'cities_with_any_data': int(((by_city.city != 'Unincorporated') & (by_city.any_miles > 0)).sum())}
(out / 'coverage.json').write_text(json.dumps(summary, indent=1))
print(json.dumps(summary, indent=1)); print(by_county.to_string()); print(by_cc.to_string())
