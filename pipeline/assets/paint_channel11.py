"""Probe diagonal island paint between opposed, offset limit lines.

Two stop tips bound the search. Only a coherent two-sided lidar ridge with
independent fixed-registration aerial chroma support can become a candidate.
The apparent return width is a sensor measurement, not a construction width.
"""
import cv2
import numpy as np
import shapely as sh
from shapely.geometry import shape, mapping
from paint_pattern import identify
from paint_transverse_evidence import axis


def _frame(a,b):
    axes=[axis(e) for e in (a,b)]
    if None in axes:return
    A,B=(k[0] for k in axes)
    j,k=np.unravel_index(np.linalg.norm(A[:,None,:]-B[None,:,:],axis=-1).argmin(),(2,2))
    p,q=A[j],B[k]
    length=float(np.linalg.norm(q-p))
    if not 17.<length<70.:return
    u=(q-p)/length;v=np.array([u[1],-u[0]])
    m=A[1-j]-p;n=B[1-k]-q
    if abs(u@m)>.40*np.linalg.norm(m) or abs(u@n)>.40*np.linalg.norm(n) or (m@v)*(n@v)>=0:return
    return p,u,v,length


def _scan(sc,p,u,v,length,offset):
    d=sc['step']
    s=np.arange(3,length-3,.5*d)
    q=np.arange(-13,13,d)
    pts=p+np.outer(s,u)[:,None,:]+np.outer(q,v)
    def sample(img,shift=0.):
        ij=((pts-sc['center']+shift)*[1/d,-1/d]+(np.array(img.shape[:2][::-1])-1)*.5).astype('f')
        return cv2.remap(img.astype('f'),ij,None,cv2.INTER_LINEAR)
    I=sample(sc['intensity'])
    ok=sample(sc['valid']&sc['pavement'])>.999
    R,G,B=np.moveaxis(sample(sc['aerial'],offset),2,0)
    Y=np.minimum(R-B,2*(G-B))
    h=round(3/(d*.5))
    inside=slice(h,-h)
    z=I[inside]-np.maximum(I[:-2*h],I[2*h:])
    z[~(ok[inside]&ok[:-2*h]&ok[2*h:])]=0.
    j=np.arange(len(q));idx=h+z.argmax(axis=0)
    core=I[idx,j]
    chroma=Y[idx,j];gain=chroma-.5*(Y[idx-h,j]+Y[idx+h,j])
    votes=(core>.56)&(z.max(axis=0)>.095)&(chroma>=17)&(gain>2.)&(R[idx,j]>=G[idx,j])
    peaks=np.flatnonzero(votes)
    for run in np.split(peaks,np.where((np.diff(peaks)>2)|(abs(np.diff(s[idx[peaks]]))>2.))[0]+1):
        if len(run)<9 or np.ptp(q[run])<4.:continue
        a=q[run];b=s[idx[run]]
        slope,intercept=np.polyfit(a,b,1)
        rms=np.sqrt(np.mean((slope*a+intercept-b)**2))
        if not (.36<abs(slope)<1.8 and rms<.48 and np.median(chroma[run])>=22.
                and np.median(gain[run])>=6. and np.median(z[:,run].max(axis=0))>.15):continue
        # Estimate half-height widths between the two independent shoulders.
        widths=[]
        for i in run:
            k=idx[i]
            threshold=.5*I[k,i]+.25*(I[k-h,i]+I[k+h,i])
            section=I[k-h:k+h+1,i]
            left=np.flatnonzero(section[:h]<=threshold)
            right=np.flatnonzero(section[h:]<=threshold)
            if len(left) and len(right):
                widths.append((right[0]+h-left[-1]-1)*d*.5/np.hypot(slope,1))
        if len(widths)<.6*len(run) or not .65<=np.median(widths)<=2.85:continue
        ends=p+np.outer(slope*a[[0,-1]]+intercept,u)+np.outer(a[[0,-1]],v)
        yield ends,dict(samples=int(len(run)),apparent_width_ft=round(float(np.median(widths)),3),
                 lidar_contrast=round(float(np.median(z[:,run].max(axis=0))),3),
                 aerial_yellow_index=round(float(np.median(chroma[run])),2),
                 aerial_gain=round(float(np.median(gain[run])),2),shift_ft=list(map(float,offset)),
                 fit_rms_ft=round(float(rms),3),release_authorized=False)


def _anchor(sc,points,edge):
    # Align one tip at an observed boundary. Check the entire joint for
    # continuous bright returns rather than bridging a dark gap.
    x,y=points
    if edge.distance(sh.Point(y))<edge.distance(sh.Point(x)):x,y=y,x
    u=(y-x)/np.linalg.norm(y-x)
    hit=edge.intersection(sh.LineString([x-3*u,x+3*u]))
    if hit.geom_type!='Point' or hit.is_empty:return
    d=sc['step'];joint=np.asarray(hit.coords[0])
    if (joint-x)@u>0:x=joint  # The measured ridge continues past the boundary.
    length=float(np.linalg.norm(joint-x))
    xy=np.linspace(joint,x,max(2,int(np.ceil(length/d))+1))
    ij=((xy-sc['center'])*[1/d,-1/d]+(np.array(sc['intensity'].shape[::-1])-1)*.5).astype('f')[None,...]
    strength=cv2.remap(sc['intensity'].astype('f'),ij,None,cv2.INTER_LINEAR)
    ok=cv2.remap((sc['valid']&sc['pavement']).astype('f'),ij,None,cv2.INTER_LINEAR)
    line=sh.LineString([hit,y])
    if strength.min()<.56 or ok.min()<.999 or line.intersection(edge).length>0:return
    return line,dict(joint_length_ft=round(length,3),joint_min_intensity=round(float(strength.min()),3))


def refine(sc,entities):
    align=sc.get('alignment',{})
    out=list(entities);logs=[]
    if (align.get('uncertain',True) or 'aerial' not in sc or 'intensity' not in sc
        or not sc.get('raw_road_context')):return out,logs
    offset=np.array([align['suggested_dx_ft'],align['suggested_dy_ft']])
    if np.linalg.norm(offset)>3.5:return out,logs
    layers,land=sc['raw_road_context']
    if land is None or not {'curb','parcel','sidewalk'}.issubset(layers):return out,logs
    stops={a['arm']:a for a in entities if a['family']=='limit_line' and a.get('status') not in ('inferred','contradicted')}
    for b in stops.values():
        path=b.get('companion_stop',{}).get('connector')
        ends=sc.get('graph',{}).get('paths',{}).get(path,{}).get('ends',[])
        if b['arm'] not in ends or len(ends)!=2:continue
        a=stops.get(ends[1-ends.index(b['arm'])])
        if a is None or 'companion_stop' in a:continue
        frame=_frame(a,b)
        if frame is None:continue
        candidates=[]
        for points,ev in _scan(sc,*frame,offset):
            for e in entities:
                if e['family']!='longitudinal' or e['arm'] not in ends or e.get('pattern')!='solid':continue
                result=_anchor(sc,points,shape(e['geometry']))
                if result is None:continue
                line,joint=result
                if line.length<5.5:continue
                if not land.covers(line) or any(line.intersects(layers[k]) for k in ('curb','parcel','sidewalk')):continue
                if any(line.intersects(shape(item['geometry'])) for item in out if item['id']!=e['id']):continue
                new=dict(arm=a['arm'],group=a['arm']+'/diagonal',family='channelization',
                       pattern='hatching',role='channelization_candidate',width_basis='apparent_raster_width',
                       width_ft=ev['apparent_width_ft'],length_ft=round(float(line.length),3),
                       status='unresolved',color='unknown',flags=['paired_gap_diagonal','ambiguous_class'],
                       confidence=.52,geometry=mapping(line),release_authorized=False,
                       paired_diagonal=dict(ev,**joint,boundary=e['id'],stop_ids=[a['id'],b['id']],connector=path))
                identify(sc,[new]);candidates.append(new)
        if len(candidates)==1:
            out.extend(candidates)
            logs.append(dict(id=candidates[0]['id'],parent=a['arm'],connector=path,release_authorized=False))
    return out,logs
