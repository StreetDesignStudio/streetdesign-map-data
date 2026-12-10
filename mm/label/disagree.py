# Disagreement list between two refined label sets (adjudication kit). usage: python3 disagree.py c1dir c2dir ids.txt out.json
# Items: XW1/XW2 crosswalk only in labeler 1/2 (s = overlaps one of the other), SB1/SB2 stop bar only in 1/2, SBd matched but > 1 ft apart, EXCL.
import json,sys,os,numpy as np
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','eval')); import score as S
from shapely.geometry import MultiPoint
d1,d2,idf,outf=sys.argv[1:5]; ids=open(idf).read().split(); items=[]
def hull(L,x): return MultiPoint([q for b in x['members'] for q in L['elements'][b]['poly']]).convex_hull
for c in ids:
    A=json.load(open(f'{d1}/{c}.json'));B=json.load(open(f'{d2}/{c}.json'))
    if A.get('exclude') or B.get('exclude'):
        if bool(A.get('exclude'))!=bool(B.get('exclude')): items.append((c,'EXCL',640,640,A.get('exclude'),B.get('exclude')))
        continue
    xa=[(i,hull(A,x)) for i,x in enumerate(A['crosswalks']) if x.get('members')]; xb=[(i,hull(B,x)) for i,x in enumerate(B['crosswalks']) if x.get('members')]
    m=S.match(xa,xb,0.3); ma={i for i,_ in m}; mb={j for _,j in m}
    for i,h in xa:
        if i not in ma:
            ov=[j for j,g in xb if g.intersects(h)]; items.append((c,'XW1'+('s' if ov else ''),h.centroid.x,h.centroid.y,i,ov))
    for j,h in xb:
        if j not in mb:
            ov=[i for i,g in xa if g.intersects(h)]; items.append((c,'XW2'+('s' if ov else ''),h.centroid.x,h.centroid.y,j,ov))
    sa=S.polys(A,'SB'); sb=S.polys(B,'SB'); m=S.match(sa,sb,0.1); ma={i for i,_ in m}; mb={j for _,j in m}
    for i,p in sa:
        if i not in ma: items.append((c,'SB1',p.centroid.x,p.centroid.y,i,None))
    for j,p in sb:
        if j not in mb: items.append((c,'SB2',p.centroid.x,p.centroid.y,j,None))
    for i,j in m:
        d=S.centreline(dict(sa)[i]).distance(S.centreline(dict(sb)[j]).centroid)*S.RES
        if d>1: items.append((c,'SBd',dict(sa)[i].centroid.x,dict(sa)[i].centroid.y,i,j))
from collections import Counter; print(Counter(t[1] for t in items), len({t[0] for t in items}),'chips')
json.dump(items,open(outf,'w'),default=str)
