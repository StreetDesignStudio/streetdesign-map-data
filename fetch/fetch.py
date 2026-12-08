import json, urllib.request, urllib.parse, sys, os
def q(url, fields, geo=None):
    out=[]; off=0
    while True:
        p={'where':'1=1','outFields':fields,'outSR':'4326','f':'json','resultRecordCount':'1000','resultOffset':str(off)}
        if geo: p.update({'geometry':geo,'geometryType':'esriGeometryEnvelope','inSR':'4326'})
        d=json.load(urllib.request.urlopen(url+'/query?'+urllib.parse.urlencode(p),timeout=120))
        f=d.get('features',[]); out+=f; off+=len(f)
        if not f or not d.get('exceededTransferLimit'): break
    meta=json.load(urllib.request.urlopen(url+'?f=json',timeout=60))
    return {'url':url,'name':meta.get('name'),'editingInfo':meta.get('editingInfo'),'features':out}
os.makedirs('out',exist_ok=True)
J={'pas_signals_city':('https://services2.arcgis.com/zNjnZafDYCAJAbN0/ArcGIS/rest/services/Traffic_Signals/FeatureServer/0','*',None),
   'county_signals_burpas':('https://services.arcgis.com/RmCCgQtiZLDCtblq/ArcGIS/rest/services/Traffic_Signal/FeatureServer/0','*','-118.40,34.11,-118.05,34.26'),
   'pas_parking_signs':('https://services2.arcgis.com/zNjnZafDYCAJAbN0/ArcGIS/rest/services/Parking_Signs/FeatureServer/0','*',None)}
for k,(u,f,g) in J.items():
    try: json.dump(q(u,f,g),open(f'out/{k}.json','w')); print(k,'ok')
    except Exception as e: print(k,'FAIL',e)
