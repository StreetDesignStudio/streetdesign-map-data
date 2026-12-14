"""Reproduce the LA web bundle and private inspection queues, without publishing either."""
from pathlib import Path
from hashlib import sha256
import argparse, sys, subprocess, urllib.request
from datetime import datetime, timezone
from contextlib import contextmanager
from placement import encode, file_digest, parse, require
from delivery_history import safe_private

from la_inventory import REPO, inputs
from marking_review import ARCHIVES
from la_bundle import assemble
import engineering_prior

DIR=Path(__file__).resolve().parent
CAMS='567bcf87cdaa446280f42218a2ecd0eee4979c49b0b83c5ea6e29c14aa6cca54'

# Each operation has a measurable product and a specific downstream use.
WORK={
    'sources':('Lock the input editions.', 'Source digests', 'Preserve the origin of every observation.'),
    'la_inventory':('Apply geographic boundaries.', 'Inventory by scope', 'Keep border conflicts out of city totals.'),
    'curb_alignment':('Measure reference offsets.', 'Curb exceptions', 'Separate gaps in the basemap from possible asset misplacement.'),
    'la_corridor_review':('Reconstruct source junctions.', 'Approaches', 'Keep distinct streets and levels separate before locating assets.'),
    'marking_review':('Search for markings and omissions.', 'Approach checks', 'Check missing drawings as well as nearby records.'),
    'placement_summary':('Reconcile regional streams.', 'Placement checks', 'Keep unverified positions out of the approved product.'),
    'reference':('Verify the issued reference files.', 'Release manifest', 'Avoid changing current map inputs while checking the next edition.'),
    'intersection_network':('Follow transitions past the original search.', 'Path index', 'Avoid truncating turn pockets at the search limit.'),
    'intersection_decisions':('Recheck connections and ends.', 'Blocked and eligible paths', 'Prevent premature midblock inference.'),
    'la_delivery':('Interpret control, roadway, crossing and line evidence against prior editions.', 'Private checkpoint', 'Credit only measured progress toward matching map and CAD assets.')
}


@contextmanager
def measure(out,name,product=None):
    action,intermediate,impact=WORK[name]
    def record(state,**fields):
        row=dict(step=name,action=action,intermediate=intermediate,impact=impact,state=state,
                 at=datetime.now(timezone.utc).isoformat(),**fields)
        with (out/'production-events.jsonl').open('ab') as f:
            f.write(encode(row)+b'\n')
    print(action, 'Output is', intermediate.lower()+'.', impact,flush=True)
    record('started')
    try:
        yield
        record('checked',**({'sha256':file_digest(product)} if product else {}))
    except BaseException as error:
        record('blocked',error=type(error).__name__)
        raise


def run(name,*args):
    subprocess.run([sys.executable,'-B',DIR/(name+'.py'),*args],check=True)

def rebuild(cache,out,fetch,jobs):
    # The cache is separate from per-edition products and never overwritten on drift.
    if out.exists():raise ValueError('Choose a new run directory')
    safe_private(out/'production-events.jsonl',out)
    safe_private(cache/'delivery',out)
    out.mkdir(parents=True,mode=0o700)
    def step(name,product,*args):
        with measure(out,name,product):
            run(name,*args)
    raw=cache/'inputs';archive=cache/'archive';cams=cache/'cams'
    inv=out/'inventory';curb=out/'curb';pilot=out/'pilot';paint=out/'approaches'
    placement=out/'placement-summary.json'
    with measure(out,'sources',DIR/'la-source-lock.json'):
        require(inputs(raw,fetch)==parse((DIR/'la-source-lock.json').read_bytes()), 'Regional source drift')
        for name,h in ARCHIVES.values():
            file=archive/name
            if not file.exists() and fetch:
                file.parent.mkdir(parents=True,exist_ok=True)
                tmp=file.with_suffix('.part')
                urllib.request.urlretrieve(REPO+'basemap/'+name,tmp)
                if sha256(tmp.read_bytes()).hexdigest()!=h:raise ValueError('New edition of '+name)
                tmp.replace(file)
            if sha256(file.read_bytes()).hexdigest()!=h:raise ValueError('Archive drift '+name)
        engineering_prior.load(cache,fetch=fetch)
    step('la_inventory',inv/'inventory.json',raw,inv,'--lock',DIR/'la-source-lock.json')
    step('curb_alignment',curb/'curb-audit.json',raw,archive/ARCHIVES['curb'][0],curb,'--inventory',inv/'inventory.json')
    step('la_corridor_review',pilot/'audit.json','--cache',cams,'--expect-content',CAMS,'--controls',raw/'socal_intersection_control.geojsonl.gz',
        '--land',raw/'geom1.geojson','--physical',raw/'citywide_physical_assets.pmtiles','--out',pilot,
        *(['--download'] if fetch and not (cams/'mains.json').exists() else []))
    step('marking_review',paint/'review-queue.jsonl','--legs',pilot/'legs.geojson','--land',raw/'geom1.geojson','--archive',archive,
        '--out',paint,'--as-of','2026-12-14')
    step('placement_summary',placement,raw,inv/'inventory.json',placement,'--as-of','2026-12-14',
         '--jobs',str(jobs),'--private-city',out/'private-placement')
    with measure(out,'reference',out/'public/release.json'):
        assemble(inv,curb,pilot,paint,placement,out/'public')
        expected=(DIR/'la-release.sha256').read_text().split()[0]
        if sha256((out/'public'/'release.json').read_bytes()).hexdigest()!=expected:
            raise ValueError('Web edition differs. Compare products before release.')
    # Supplemental guides have their own pin. All work queues stay outside
    # public/ so the issued bundle and the Actions upload remain unchanged.
    extra=out/'intersections'
    step('intersection_network',extra/'intersections.json',cache,out,extra)
    step('intersection_decisions',extra/'midblocks-private.json',extra/'intersections.json',extra/'midblocks-private.json',
        '--as-of','2026-12-14')
    # Keep long-lived history in the private cache, outside the site artifact.
    # An existing trusted snapshot enables offline agency checks on every run.
    step('la_delivery',out/'private-delivery'/'checkpoint.json',cache,out,'--cached')
    print('Reference bundle and intersection guide reproduced. No public data changed.',flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('cache',type=Path);p.add_argument('out',type=Path)
    p.add_argument('--jobs',type=int,default=2);p.add_argument('--fetch',action='store_true')
    rebuild(**vars(p.parse_args()))
