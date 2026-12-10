import sys, json, numpy as np, shapely
from shapely.geometry import shape
from PIL import Image, ImageDraw
from pyproj import Transformer
Image.MAX_IMAGE_PIXELS=None
site,out=sys.argv[1],sys.argv[2]; D='/tmp/wf/site/out'; meta=json.load(open(f'{D}/{site}_aerial.json')); Z=meta['z']
TO=Transformer.from_crs(2229,4326,always_xy=True)
def px(xs,ys):
    lon,lat=TO.transform(xs,ys); lat=np.radians(lat); k=2**Z
    return (np.asarray(lon)+180)/360*k*256-meta['px0'], (1-np.log(np.tan(lat)+1/np.cos(lat))/np.pi)/2*k*256-meta['py0']
im=Image.open(f'{D}/{site}_aerial.jpg').convert('RGB')
F=json.load(open(f'{site}_city.geojson'))['features']; qa=[r for r in json.load(open(f'{site}_rows.json')) if r.get('status')=='qa'][0]
tiles=[]
for x,y in qa['missed_xy']:
    X0,Y0=px(x-25,y+25); X1,Y1=px(x+25,y-25); X0,Y0=int(X0),int(Y0)
    c=im.crop((X0,Y0,int(X1),int(Y1))).resize((400,400)); s=400/(int(X1)-X0); d=ImageDraw.Draw(c)
    for f in F:
        g=shape(f['geometry'])
        if g.distance(shapely.Point(x,y))>40: continue
        cs=np.array(g.exterior.coords if g.geom_type=='Polygon' else g.coords); a,b=px(cs[:,0],cs[:,1])
        d.line([((p-X0)*s,(q-Y0)*s) for p,q in zip(a,b)],fill=(255,0,255),width=1)
    d.ellipse((195,195,205,205),outline=(0,255,0)); tiles.append(c)
S=Image.new('RGB',(410*min(4,len(tiles)),410*((len(tiles)+3)//4)),'white')
for i,t in enumerate(tiles): S.paste(t,((i%4)*410,(i//4)*410))
S.save(out,quality=85); print(len(tiles))
