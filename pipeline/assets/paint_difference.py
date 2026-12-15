"""Private plots of actual candidate changes on identical registered imagery."""
from io import BytesIO
import cv2
import numpy as np
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from placement import require
from paint_intervals import strips


def changes(previous,now):
    ids={e['id'] for e in previous['entities']}
    current={e['id'] for e in now['entities']}
    return current-ids,ids-current


def render(pdf,scene,before,after,index,total):
    """Side-by-side evidence, actual earlier and later footprints, and paired strips."""
    require(before['source']==after['source']==scene['source'],'Cannot compare different sensor windows')
    new,lost=changes(before,after)
    dark='#102F3B'
    def rect(x,y,w,h,color):
        pdf.setFillColor(HexColor(color));pdf.rect(x,y,w,h,stroke=0,fill=1)
    def text(x,y,body,size=12,bold=False,color=dark):
        pdf.setFillColor(HexColor(color));pdf.setFont('Helvetica-Bold' if bold else 'Helvetica',size)
        pdf.drawString(x,y,body)
    def tile(layer,x):
        ok,buf=cv2.imencode('.png',layer)
        require(ok,'Input image unavailable')
        pdf.drawImage(ImageReader(BytesIO(buf.tobytes())),x,202,464,464)
    scale=464/(801*scene['step'])
    def shape(points,x,color,width,closed=True,fill=0):
        pdf.saveState()
        clip=pdf.beginPath();clip.rect(x,202,464,464);pdf.clipPath(clip,stroke=0)
        pdf.setStrokeColor(HexColor(color));pdf.setLineWidth(width)
        path=pdf.beginPath()
        for n,(a,b) in enumerate(points):
            cmd=path.lineTo if n else path.moveTo
            cmd(x+232+(a-scene['center'][0])*scale,434+(b-scene['center'][1])*scale)
        if closed:path.close()
        if fill:
            pdf.setFillColor(HexColor(color));pdf.setFillAlpha(fill)
        pdf.drawPath(path,stroke=1,fill=bool(fill))
        pdf.restoreState()
    rect(0,735,1488,63,dark)
    text(30,760,'SDS    /    PAVEMENT RECONSTRUCTION     +     CHANGE COMPARISON',14,True,'#FFFFFF')
    text(1220,760,'PRIVATE CANDIDATES     /     %02d of %02d'%(index,total),12,True,'#BFF2DE')
    text(30,702,scene['node']['corridor']+'  /  '+scene['node']['cross'],18,True)
    text(907,705,scene['id']+'     |     320 ft window     |     Grid north up     |     US survey feet',11)
    intensity=scene['raw'].astype('f')
    lo,hi=np.percentile(intensity[scene['valid']],[3,96])
    grey=np.clip((intensity-lo)*255/max(1.,hi-lo),0,255).astype('uint8')
    text(30,676,'A    /    Prior reconstruction on laser intensity',12,True)
    text(512,676,'B    /    Revised reconstruction on the same returns',12,True)
    text(994,676,'C    /    Measured stripe intervals on independent aerial',12,True)
    for x,record,diff,color in [(30,before,lost,'#FF7288'),(512,after,new,'#FFBC17')]:
        tile(grey,x)
        for e in sorted(record['entities'],key=lambda r:r['id'] in diff):
            g=e['geometry'];closed=g['type']=='Polygon'
            points=g['coordinates'][0] if closed else g['coordinates']
            changed=e['id'] in diff
            if changed:shape(points,x,'#301902',3.4,closed)
            shape(points,x,color if changed else '#00CFEC',1.6 if changed else .78,closed,.68 if changed else 0)
    tile(scene['aerial'][:,:,::-1],994)
    hues={'inbound':'#42F7CA','outbound':'#45BFFF','conflict':'#FA7198','unknown':'#C9AFFB'}
    shown=0;directed=0
    for a in after['arms']:
        b=np.radians(a['outbound_deg']);u,v=np.sin(b),np.cos(b)
        def pt(s,t):return scene['center'][0]+s*u+t*v,scene['center'][1]+s*v-t*u
        for t in after['flow'][a['id']]['tracks']:
            for strip in strips(t):
                shown+=1
                directed+=t['direction'] in ('inbound','outbound')
                xy=[pt(s,q-w/2) for s,q,w in strip]+[pt(s,q+w/2) for s,q,w in strip[::-1]]
                shape(xy,994,hues[t['direction']],.85,True,.38)
    for x,col,name in [(30,'#00CFEC','Retained strokes'),(222,'#FF7288','Removed candidates'),
            (512,'#FFBC17','Added candidates'),(994,hues['inbound'],'Incoming cue'),
            (1127,hues['unknown'],'Unknown'),(1240,hues['outbound'],'Outgoing cue'),(1371,hues['conflict'],'Conflict')]:
        rect(x,171,15,10,col);text(x+21,170,name,10,True)
    for x,title,detail,sub in [
        (30,'Prior fit',f"{len(before['entities'])} strokes. {len(lost)} removed.",'Sensor date   '+scene['source']['intensity']['date']),
        (512,'Revised fit',f"{len(after['entities'])} strokes. {len(new)} added. All held for verification.",'Positions come from measured image returns. Colors indicate change.'),
        (994,'Possible lane space',f'{shown} sections between paired markings. {directed} have a direction cue.',
        'Gaps are left open. These observations do not establish complete lanes.')]:
        text(x,130,title,14,True);text(x,110,detail,11);text(x,93,sub,10,False,'#47616C')
    rect(30,66,1428,.8,'#C6D4D9')
    text(30,42,'USGS 3DEP     /     USDA NAIP '+scene['source']['aerial']['date']+'     /     City of Los Angeles     /     © OpenStreetMap contributors, ODbL 1.0',10)
    text(1010,42,'Private historical geometry. No field or construction approval.',11,True)
    pdf.showPage()
