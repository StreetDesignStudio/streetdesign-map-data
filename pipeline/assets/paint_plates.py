"""Print check plots directly from the same geometry used for DXF and GeoJSON."""
import argparse
from io import BytesIO
from pathlib import Path
from collections import Counter
import cv2
import numpy as np
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from placement import parse, require
from delivery_history import safe_private
from paint_scene import load

INK='#112F3C'
MUTED='#455E66'
COLORS=dict(crosswalk_bar='#00EEEE',crosswalk_edge='#00EEEE',limit_line='#FA4C90',
            longitudinal='#FFD019',arrow='#AF79FF',channelization='#46ED79')


def plot(pdf,scene,record,masks,index,count,title):
    def text(x,y,body,size=11,bold=False,color=INK):
        pdf.setFont('Helvetica-Bold' if bold else 'Helvetica',size)
        pdf.setFillColor(HexColor(color))
        pdf.drawString(x,y,body)
    def rect(x,y,w,h,color):
        pdf.setFillColor(HexColor(color))
        pdf.rect(x,y,w,h,fill=1,stroke=0)
    def image(layer,x):
        ok,png=cv2.imencode('.png',layer)
        require(ok,'Could not encode source plot')
        pdf.drawImage(ImageReader(BytesIO(png.tobytes())),x,202,464,464)
    def points(coords,x):
        return [(x+232+(a-scene['center'][0])*scale,
                 434+(b-scene['center'][1])*scale) for a,b in coords]
    def stroke(xy,color,width,closed=False,alpha=1):
        pdf.saveState()
        clip=pdf.beginPath();clip.rect(clip_x,202,464,464);pdf.clipPath(clip,stroke=0)
        pdf.setStrokeAlpha(alpha);pdf.setStrokeColor(HexColor(color));pdf.setLineWidth(width)
        path=pdf.beginPath();path.moveTo(*xy[0])
        for pt in xy[1:]:path.lineTo(*pt)
        if closed:path.close()
        pdf.drawPath(path)
        pdf.restoreState()
    scale=464/(801*scene['step'])
    rect(0,735,1488,63,INK)
    text(29,760,'SDS    /    PAVEMENT RECONSTRUCTION     +     '+title,14,True,'#FFFFFF')
    text(1220,760,'PRIVATE CANDIDATES     /     %02d of %02d'%(index,count),12,True,'#C4F5E3')
    origin=record['source']
    name=scene['node']['corridor']+'  /  '+scene['node']['cross']
    text(30,702,name,18,True)
    text(845,705,scene['id']+'     |     NAD83 California zone 5     |     Grid north up     |     320 ft window',11)
    panels=['A    /    Laser intensity     '+origin['intensity']['date'],
            'B    /    Reconstructed strokes on the same returns',
            'C    /    Aerial omissions check     '+origin['aerial']['date']]
    xs=[30,512,994]
    v=scene['raw'].astype(np.float32)
    lo,hi=np.percentile(v[scene['valid']],[3,96])
    raw=np.clip((v-lo)*255/max(1.,hi-lo),0,255).astype('uint8')
    for n,x in enumerate(xs):
        text(x,676,panels[n],12,True)
        image(raw if n<2 else scene['aerial'][:,:,::-1],x)
    for clip_x in [xs[1]]:
        for e in record['entities']:
            g=e['geometry'];line=g['type']=='LineString'
            xy=points(g['coordinates'] if line else g['coordinates'][0],clip_x)
            width=1.0 if not line or e.get('width_basis')=='apparent_raster_width' else max(.92,scale*min(e['width_ft'],1.4))
            stroke(xy,'#0D2533',width+1.0,not line,.78)
            stroke(xy,COLORS.get(e['family'],'#fff'),width,not line)
    clip_x=xs[2]
    for key,color in [('unexamined','#953BFF'),('unexplained','#FF3D13')]:
        contours,_=cv2.findContours(masks[key].astype('uint8'),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            if cv2.contourArea(c)*scene['step']**2<3:continue
            xy=[(clip_x+464*(a+.5)/801,666-464*(b+.5)/801) for a,b in c[:,0]]
            if len(xy)>=3:stroke(xy,color,1.05,True)
    for x in xs:
        rect(x+10,211,89,20,INK)
        rect(x+15,220,30*scale,1.8,'#FFFFFF');text(x+65,217,'30 ft',8,True,'#FFFFFF')
    counts=Counter(e['family'] for e in record['entities'])
    legend=[('crosswalk_bar','Bars'),('crosswalk_edge','Edges'),('limit_line','Limit lines'),
            ('longitudinal','Line strokes'),('arrow','Arrows'),('channelization','Hatch strokes')]
    for i,(key,name) in enumerate(legend):
        x=30+i*154
        rect(x,171,16,9,COLORS[key]);text(x+23,170,name+'  '+str(counts[key]),11,True)
    rect(994,171,16,9,'#FF3D13');text(1017,170,'Unexplained brightness',11,True)
    rect(1223,171,16,9,'#953BFF');text(1246,170,'Sensor gap or shadow risk',11,True)
    chk=record['checks'];ops=record['operations']
    y=130
    text(30,y,'What was measured',14,True)
    text(30,y-19,f"{len(record['arms'])} legs   /   {len(record['entities'])} candidate entities   /   {sum(len(a['tracks']) for a in record['flow'].values())} provisional lane tracks")
    text(30,y-36,'Overlay colors identify families. They do not specify the installed paint color.',10,False,MUTED)
    text(512,y,'Two-sensor coverage' if not chk.get('search_only_ft2') else 'Includes {:,.0f} sq ft of provisional search area'.format(chk['search_only_ft2']),14,True)
    text(512,y-19,f"{int(chk['paired_examined_ft2']):,} of {int(chk['pavement_ft2']):,} sq ft screened in both sensors. {int(chk['unknown_ft2']):,} sq ft unresolved.")
    text(512,y-36,'Lane intervals can overlap in station. They do not establish a lane count.',10,False,MUTED)
    text(994,y,'What the aerial can resolve',14,True)
    text(994,y-19,f"{len(chk['unexplained_aerial'])} larger residual regions. Vehicle roofs, paving and shadows can mimic paint.")
    text(994,y-36,'Outlines begin at 3 sq ft. Small and faded markings can escape detection.',10,False,MUTED)
    rect(30,66,1428,.8,'#C6D4D9')
    text(30,42,'Sources    USGS 3DEP laser intensity   /   USDA NAIP natural color   /   City of Los Angeles curb and street records',11,False,MUTED)
    text(990,42,'All overlays are candidates. No current field or construction approval.',11,True)
    pdf.showPage()


def plates(root,graph,grids,output,title='HISTORICAL COMPARISON',previous=None,heldout=None,additional=None,receipts=None):
    out=safe_private(output,root)
    require(not out.exists(),'Select a new plate file')
    r=root/'output'
    summary=parse((r/parse((r/'last-run.json').read_bytes())['batch']/'summary.json').read_bytes())
    doc=canvas.Canvas(str(out),pagesize=(1488,798),invariant=1)
    doc.setTitle('SDS marking reconstruction | '+title)
    from paint_compare import records
    from paint_difference import changes,render
    prior=records(previous) if previous else {}
    if additional:
        subset=records(additional)
        require(not prior.keys() & subset.keys(),'Duplicate comparison sites')
        prior.update(subset)
    current=records(r)
    if receipts:
        # A boundary failure has zero emitted geometry. Require evidence that
        # the prior processor actually attempted the identical sensor pair.
        for key,v in parse(receipts.read_bytes()).items():
            require(key in current and key not in prior and v['reason']=='unresolved_road_boundary'
                    and v['hashes']==[current[key]['source'][k]['sha256'] for k in ('intensity','aerial')],
                    'Unconfirmed prior failure or changed data')
            prior[key]=dict(entities=[],source=current[key]['source'],held=True)
    changed=[k for k in current if k in prior and any(changes(prior[k],current[k]))]
    changed.sort(key=lambda k:-len(changes(prior[k],current[k])[0]))
    for i,key in enumerate(changed,1):
        scene=load(key,root,graph,grids=grids)
        render(doc,scene,prior[key],current[key],i,len(changed))
    selected=set(parse(heldout.read_bytes())) if heldout else set()
    items=sorted(summary['sites'].items(),key=lambda kv:(kv[0] not in selected,kv[0]))
    for i,(key,v) in enumerate(items,1):
        d=r/'cache'/v
        record=parse((d/'result.json').read_bytes())
        scene=load(key,root,graph,grids=grids)
        require(scene['source']==record['source'],'Changed image inputs')
        with np.load(d/'coverage.npz',allow_pickle=False) as masks:
            plot(doc,scene,record,masks,i,len(items),'TRANSFER SAMPLE' if key in selected else title)
    doc.save()


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('graph','root','out'):p.add_argument(k,type=Path)
    p.add_argument('--grids',type=Path)
    p.add_argument('--previous',type=Path)
    p.add_argument('--heldout',type=Path)
    p.add_argument('--additional',type=Path)
    p.add_argument('--receipts',type=Path)
    a=p.parse_args()
    plates(a.root,parse(a.graph.read_bytes()),a.grids,a.out,previous=a.previous,heldout=a.heldout,
           additional=a.additional,receipts=a.receipts)
