"""Reproduce the LA web bundle and private inspection queues, without publishing either."""
from pathlib import Path
from hashlib import sha256
import argparse, sys, subprocess, urllib.request
from la_inventory import REPO, inputs
from marking_review import ARCHIVES
from la_bundle import assemble

DIR=Path(__file__).resolve().parent
CAMS='567bcf87cdaa446280f42218a2ecd0eee4979c49b0b83c5ea6e29c14aa6cca54'

def run(name,*args):
    print('\nBuilding',name,flush=True)
    subprocess.run([sys.executable,'-B',DIR/(name+'.py'),*args],check=True)

def rebuild(cache,out,fetch,jobs):
    # The cache is separate from per-edition products and never overwritten on drift.
    if out.exists():raise ValueError('Choose a new run directory')
    raw=cache/'inputs';archive=cache/'archive';cams=cache/'cams'
    inv=out/'inventory';curb=out/'curb';pilot=out/'pilot';paint=out/'approaches'
    placement=out/'placement-summary.json'
    inputs(raw,fetch)
    for name,h in ARCHIVES.values():
        file=archive/name
        if not file.exists() and fetch:
            file.parent.mkdir(parents=True,exist_ok=True)
            tmp=file.with_suffix('.part')
            urllib.request.urlretrieve(REPO+'basemap/'+name,tmp)
            if sha256(tmp.read_bytes()).hexdigest()!=h:raise ValueError('New edition of '+name)
            tmp.replace(file)
        if sha256(file.read_bytes()).hexdigest()!=h:raise ValueError('Archive drift '+name)
    run('la_inventory',raw,inv,'--lock',DIR/'la-source-lock.json')
    run('curb_alignment',raw,archive/ARCHIVES['curb'][0],curb,'--inventory',inv/'inventory.json')
    run('la_corridor_review','--cache',cams,'--expect-content',CAMS,'--controls',raw/'socal_intersection_control.geojsonl.gz',
        '--land',raw/'geom1.geojson','--physical',raw/'citywide_physical_assets.pmtiles','--out',pilot,
        *(['--download'] if fetch and not (cams/'mains.json').exists() else []))
    run('marking_review','--legs',pilot/'legs.geojson','--land',raw/'geom1.geojson','--archive',archive,
        '--out',paint,'--as-of','2026-12-14')
    run('placement_summary',raw,inv/'inventory.json',placement,'--as-of','2026-12-14','--jobs',str(jobs))
    assemble(inv,curb,pilot,paint,placement,out/'public')
    expected=(DIR/'la-release.sha256').read_text().split()[0]
    if sha256((out/'public'/'release.json').read_bytes()).hexdigest()!=expected:
        raise ValueError('Web edition differs. Compare products before release.')
    # Supplemental guides have their own pin. All work queues stay outside
    # public/ so the issued bundle and the Actions upload remain unchanged.
    extra=out/'intersections'
    run('intersection_network',cache,out,extra)
    run('intersection_decisions',extra/'intersections.json',extra/'midblocks-private.json',
        '--as-of','2026-12-14')
    print('Reference bundle and intersection guide reproduced. No public data changed.',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('cache',type=Path);p.add_argument('out',type=Path)
    p.add_argument('--jobs',type=int,default=2);p.add_argument('--fetch',action='store_true')
    rebuild(**vars(p.parse_args()))
