# OSM carriageways (Overpass JSON with node coords) to chip pixels. to_px(lon, lat) -> (px, py)
HW = {'trunk', 'primary', 'secondary', 'tertiary', 'unclassified', 'residential', 'primary_link', 'secondary_link', 'tertiary_link'}
def ways(osm, to_px):
    N = {e['id']: (e['lon'], e['lat']) for e in osm['elements'] if e['type'] == 'node'}
    out = []
    for e in osm['elements']:
        t = e.get('tags', {})
        if e['type'] == 'way' and t.get('highway') in HW and ('geometry' in e or all(n in N for n in e['nodes'])):
            g = [(q['lon'], q['lat']) for q in e['geometry']] if 'geometry' in e else [N[n] for n in e['nodes']]
            out.append({'xy': [list(to_px(*q)) for q in g], 'oneway': t.get('oneway') == 'yes', 'lanes': t.get('lanes'), 'name': t.get('name')})
    return out
