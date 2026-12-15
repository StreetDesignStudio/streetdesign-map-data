"""Upstream STOP-pattern cue for a proposed stop stripe, in US survey feet.

The driver reads towards the stripe. In the rectified patch positive image
columns point towards the driver's right, rows upstream. At common sensor
resolution strokes can merge. A compact group with unresolved lettering is
only weak context. Neither response proves control or creates geometry.
"""
from functools import lru_cache
import cv2
import numpy as np


@lru_cache(None)
def _glyphs():
    # Topology of the four letters, intentionally not dimensioned CAD glyphs.
    lines=[[(12,7),(12,4),(9,2),(5,2),(2,6),(2,14),(11,24),(12,28),
            (12,33),(9,37),(5,37),(2,34),(2,30)],
           [(2,2),(12,2),(7,2),(7,37)],
           [(7,2),(4,2),(2,5),(2,34),(5,37),(9,37),(12,34),(12,5),(9,2),(7,2)],
           [(2,37),(2,2),(9,2),(12,5),(12,16),(9,19),(2,19)]]
    glyphs=[]
    for line in lines:
        canvas=np.zeros((40,16),np.float32)
        cv2.polylines(canvas,[np.int32(line)],False,1.,3)
        glyphs.append(cv2.GaussianBlur(canvas,(9,9),2))
    return np.hstack(glyphs)


def _letters(img):
    # Ignore the whole blob's outline. Require interior strokes at all four
    # positions and favor this ordering over an upside-down interpretation.
    norm=cv2.resize(img,(64,40))
    def corr(a,b):
        x=a-a.mean()
        y=b-b.mean()
        return float((x*y).sum()/max(1.e-5,np.linalg.norm(x)*np.linalg.norm(y)))
    letters=_glyphs()
    parts=[corr(norm[:,i:i+16],letters[:,i:i+16]) for i in range(0,64,16)]
    match=corr(norm,letters)
    return match,parts,match-corr(norm,letters[::-1,::-1])


def _candidate(a,valid,bounds,half):
    c,r,w,h,n=map(int,bounds)
    if not (12<=w<=27 and 15<=h<=30 and .46<=w/h<=1.22 and .32<=n/(w*h)<=.97):return
    if min(c,r,a.shape[0]-r-h,a.shape[1]-c-w)<4:return
    across=half-.4*(c+(w-1)/2)
    up=.4*(r+(h-1)/2)
    if not 7.2<=up<=25.:return
    img=a[r:r+h,c:c+w]
    if valid[r:r+h,c:c+w].mean()<.98:return
    widths=[a[r-4:r-1,c:c+w],a[r+h+1:r+h+4,c:c+w],
            a[r:r+h,c-4:c-1],a[r:r+h,c+w+1:c+w+4]]
    # Contrast on every side rules out a longer object simply clipped to size.
    contrast=float(np.mean(img)-max(np.median(x) for x in widths))
    if contrast<.215:return
    core=img[3:-3,3:-3]
    if np.std(core)<.048 or np.ptp(core)<.17:return
    occupancy=(img>np.median([np.median(x) for x in widths])+.40*contrast)
    if np.mean(occupancy,axis=0).min()<.07 and np.mean(occupancy)<.5:return
    m,parts,margin=_letters(img)
    text=m>=.42 and min(parts)>=.13 and margin>=.17
    if not text and (n/(w*h)<.57 or contrast<.29 or
                     np.mean(occupancy)<.62 or not .54<=w/h<=1.13):return
    kind='stop_letter_pattern' if text else 'legend_sized_return'
    quality=.12*min(1.,contrast/.6)+.12*max(0,1-abs(h-21)/12)+.09*max(0,1-abs(w-18)/12)
    score=(.5+.17*m if text else .25)+quality
    return dict(kind=kind,support=True,score=round(min(1.,score),4),offset_ft=round(float(across),3),
                upstream_ft=round(up,3),width_ft=round(w*.4,3),height_ft=round(h*.4,3),
                contrast=round(contrast,3),template_correlation=round(m,3),
                glyph_correlations=[round(k,3) for k in parts],orientation_margin=round(margin,3))


def examine(scene,mid,x,y,length):
    """Return a weak, correlated laser cue. score is a rank, not a probability."""
    none=dict(kind='none',support=False,score=0.,release_authorized=False)
    if length<7 or length>155 or 'valid' not in scene:return none
    base=np.asarray(mid)-scene['center']
    x=np.asarray(x);y=np.asarray(y)
    half=.4*np.ceil((length/2+5)/.4)
    across=np.arange(half,-half-.1,-.4)
    up=np.arange(0,33,.4)
    xy=base+across[None,:,None]*x+up[:,None,None]*y
    valid=scene['valid'];d=scene['step']
    pix=(xy*[1/d,-1/d]+(np.array(valid.shape[::-1])-1)/2).astype('f')
    def sample(src):return cv2.remap(src,pix,None,cv2.INTER_LINEAR).astype('f')
    clear=sample(valid.astype('uint8',copy=False))>0
    if 'raw' in scene:
        a=(sample(scene['raw'])-26000)/21000
    else:a=sample(scene['intensity'])
    options=[]
    for threshold in (.46,.63,.8,.975):
        mask=np.uint8(clear&(a>threshold))
        blobs=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
        _,_,stats,_=cv2.connectedComponentsWithStats(blobs)
        for bounds in stats[1:]:
            result=_candidate(a,clear,bounds,half)
            if result and abs(result['offset_ft'])<=length/2-1.5:
                options.append(result)
    if not options:return none
    out=max(options,key=lambda a:a['score'])
    p=mid+x*out['offset_ft']+y*out['upstream_ft']
    w=x*out['width_ft']/2
    h=y*out['height_ft']/2
    ring=np.asarray([p-w-h,p+w-h,p+w+h,p-w+h,p-w-h])
    out.update(bounds=dict(type='Polygon',coordinates=[ring.tolist()]),release_authorized=False)
    return out
