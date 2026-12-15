"""Co-register source pixels to a local grid in NAD83 California V US survey feet."""
from functools import lru_cache
from pathlib import Path
import cv2
import numpy as np
import pyproj
from pyproj.transformer import TransformerGroup
from placement import file_digest, parse, require

STEP = .4
RADIUS = 400


@lru_cache(maxsize=6)
def transform(epsg, grids):
    if grids and Path(grids).is_dir():
        pyproj.datadir.append_data_dir(str(Path(grids).resolve()))
    if epsg==6340:
        candidates=TransformerGroup(2229,6340,always_xy=True)
        tr=candidates.transformers[0]
        require(0<=tr.accuracy<=.2 and 'nadcon' in tr.definition.lower(),
                'Missing NADCON5 grids. Do not fall back to an approximate transformation.')
        return tr
    require(epsg in {26911,2229,3857},'Unsupported raster reference')
    return pyproj.Transformer.from_crs(2229,epsg,always_xy=True)


def sample(file, meta, center, grids):
    require(meta['sha256']==file_digest(file),'Changed raster bytes')
    raw=cv2.imread(str(file),cv2.IMREAD_UNCHANGED)
    require(raw is not None and raw.ndim in (2,3),'Unreadable grid')
    x0,sx,rx,y0,ry,sy=meta['affine_gdal']
    require(rx==ry==0 and sx>0>sy,'Need a north-up raster')
    tr=transform(int(meta['epsg']),grids)
    def pixels(x,y):
        u,v=tr.transform(center[0]+STEP*x,center[1]-STEP*y)
        return (u-x0)/sx-.5,(v-y0)/sy-.5
    # Approximate the transformation only within this patch. Check the error at corners.
    u,v=pixels(0.,0.)
    a,b=pixels(1.,0.)
    c,d=pixels(0.,1.)
    M=np.array([[a-u,c-u],[b-v,d-v]])
    corners=np.array([[-1,-1],[-1,1],[1,1],[1,-1]])*RADIUS
    residual=max(np.linalg.norm(M@p+[u,v]-pixels(*p)) for p in corners)
    require(residual<.05,'Local projection error exceeds 0.05 source pixels')
    out=np.column_stack((M,[u,v]-M@[RADIUS,RADIUS]))
    grid=cv2.warpAffine(raw,out,(2*RADIUS+1,)*2,flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)
    return grid,dict(source_pixels=out.tolist(),max_linearization_px=float(residual),
                     operation=tr.description,accuracy_m=tr.accuracy)


@lru_cache(maxsize=2)
def graph_at(path):
    return parse(Path(path).read_bytes())


def load(key, root=Path('production'), graph=None, controls=None, grids=Path('orthos/grids')):
    root=Path(root)
    if graph is None:
        graph=graph_at('replay/run/intersections/intersections.json')
    node=graph['nodes'][key]
    require(Path(key).name==key and key not in {'.','..'},'Unsafe junction id')
    folder=root/'images'/key
    source=parse((folder/'source.json').read_bytes())
    center=pyproj.Transformer.from_crs(4326,2229,always_xy=True).transform(*node['xy'])
    intensity,li=sample(folder/'intensity.tif',source['intensity'],center,grids)
    rgb,na=sample(folder/'aerial.tif',source['aerial'],center,grids)
    require(intensity.ndim==2 and rgb.ndim==3 and rgb.shape[2]==3,'Bad sensor bands')
    valid=intensity>0
    rgb=rgb[:,:,::-1].copy()
    # Fixed reflectance stretch for these USGS intensity products. Preserve raw values.
    norm=np.clip((intensity.astype(np.float32)-26000)/21000,0,1)
    arms=[]
    for aid in node['legs']:
        record=graph['arms'][aid]
        control=(controls or {}).get(aid,{})
        arms.append(dict(id=aid,outbound_deg=record['bearing'],street=record['street'],
                         control=control.get('control','unknown'),context=control))
    return dict(id=key,center=list(center),step=STEP,arms=arms,intensity=norm,raw=intensity,
                valid=valid,aerial=rgb,pavement=valid.copy(),roads={},source=source,
                registration=dict(intensity=li,aerial=na),node=node)


def calibrate(scene):
    """Rescale clipped sensors on supported pavement. Preserve the unscaled input.

    A bright flight can saturate whole crossings on a fixed stretch. Rescale only
    where at least a tenth of pavement cells clip or the background is nearly
    black. Do not amplify a featureless road into a pattern.
    """
    mask=scene['pavement']&scene['valid']
    raw=scene['raw']
    require(mask.sum()>=500,'Insufficient laser support')
    background,high=np.percentile(raw[mask],[40,98])
    clipped=float(np.mean(raw[mask]>=47000))
    adapt=bool(clipped>=.10 or background<26840)
    if adapt:
        span=max(12000.,high-background)
        scene['intensity']=np.clip(.2+(raw.astype(np.float32)-float(background))*(.8/span),0,1).astype(np.float32)
    return dict(background_p40=float(background),p98=float(high),saturation=round(clipped,4),
                mode='local_pavement' if adapt else 'fixed',historical=True)
