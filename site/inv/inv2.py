import json, urllib.request, urllib.parse, sys
def raw(u, t=30):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=t) as r: return r.status, r.read()[:3000].decode('utf8', 'replace')
    except Exception as e: return getattr(e, 'code', None), str(e)[:200]
out = {'items': [], 'probes': {}}
for q in ['owner:lacounty_isd Aerial', 'owner:lacounty_isd Imagery', 'title:"LA County Aerial"', 'LARIAC7 2023 imagery', 'Pasadena aerial imagery 2023', 'Burbank aerial 2023 imagery']:
    st, b = raw('https://www.arcgis.com/sharing/rest/search?' + urllib.parse.urlencode({'q': q, 'f': 'json', 'num': 50}))
    try: res = json.loads(b + '' if b.strip().endswith('}') else b)['results']
    except Exception:
        st, b = raw('https://www.arcgis.com/sharing/rest/search?' + urllib.parse.urlencode({'q': q, 'f': 'json', 'num': 50}), 60)
        try: res = json.loads(b)['results']
        except Exception: res = []
    for r in res:
        if r.get('type') in ('WMTS', 'Image Service', 'Map Service', 'WMS', 'Web Map'):
            out['items'].append({'q': q, 'id': r['id'], 'title': r['title'], 'type': r['type'], 'url': r.get('url'), 'owner': r['owner'], 'access': r.get('access'), 'licenseInfo': (r.get('licenseInfo') or '')[:400], 'accessInformation': (r.get('accessInformation') or '')[:200], 'snippet': (r.get('snippet') or '')[:200]})
for it in out['items']:
    if it['url'] and it['type'] in ('WMTS', 'Image Service', 'Map Service', 'WMS'):
        u = it['url'] + ('?f=json' if 'rest/services' in it['url'] else '')
        st, b = raw(u); out['probes'][it['url']] = {'status': st, 'head': b[:600]}
json.dump(out, open(sys.argv[1], 'w'), indent=1); print(len(out['items']))
