"""One private run for a whole graph, a geographic rectangle, or a frozen selection."""
import argparse
from pathlib import Path
import sys

from delivery_history import safe_private
import paint_ground
import paint_imagery
import paint_roads
import paint_run
from placement import day, parse, require


def select(nodes, selection=None, bbox=None, limit=None):
    require(selection is None or (isinstance(selection,list) and selection
            and all(isinstance(k,str) for k in selection) and len(set(selection))==len(selection)),
            'Use a nonempty list of distinct junction IDs')
    keys=paint_imagery.graph_ids(nodes,bbox=bbox,ids=selection,limit=limit)
    require(keys,'No eligible junctions in this area')
    return keys


def execute(a):
    root=safe_private(a.root,a.root)
    graph=parse(a.graph.read_bytes())
    keys=select(graph['nodes'],parse(a.selection.read_bytes()) if a.selection else None,a.bbox,a.limit)
    require(a.earliest<=a.as_of,'Invalid observation interval')
    roads=root/'roads'
    if a.fetch and not (roads/'roads.json').exists():
        require(a.cache,'A pinned land snapshot in --cache is required for new road data')
        paint_roads.cache_land(roads,a.cache/'inputs/geom1.geojson')
        paint_roads.fetch(graph,roads)
    require((roads/'roads.json').is_file(),'Missing municipal boundaries')
    missing=[key for key in keys if not (root/'images'/key/'source.json').exists()]
    if missing and a.fetch:
        argv=['--index',str(a.graph),'--out',str(root/'images'),'--cache',str(root/'tile-cache')]
        for key in missing:argv.extend(['--junction',key])
        try:
            paint_imagery.main(argv)
        except SystemExit as exc:
            if not str(exc).startswith('Imagery acquisition incomplete'):raise
            # The per-scene run below records each missing footprint and processes its peers.
    missing_ground=[]
    if a.ground:
        pool=paint_ground.Cache(root/'ground-cache',a.fetch)
        for key in keys:
            if (root/'ground'/(key+'.json')).exists():continue
            try:
                paint_ground.build(graph,[key],pool,root/'ground',a.as_of,a.earliest,previews=True)
            except (ValueError,OSError):
                missing_ground.append(key)
    args=paint_run.arguments([str(a.graph),str(root),str(root/'output'),'--as-of',str(a.as_of)])
    args.junction=keys
    for name in ('grids','run','cache','reference','controls','controls_sha256','context','context_sha256'):
        setattr(args,name,getattr(a,name))
    summary,log=paint_run.run(args)
    paint_run.atomic_json(root/'output'/'acquisition.json',dict(requested=keys,
        unresolved_ground=missing_ground,ground_requested=a.ground,
        ground_manifest_count=sum((root/'ground'/(k+'.json')).exists() for k in keys),
        release_authorized=False,batch=log['batch']))
    return 2 if missing_ground or summary['failed'] or not log['batch'] else 0


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('graph',type=Path)
    p.add_argument('root',type=Path)
    for k in ('cache','run','grids','reference','controls','context'):p.add_argument('--'+k,type=Path)
    p.add_argument('--controls-sha256')
    p.add_argument('--context-sha256')
    p.add_argument('--as-of',required=True,type=day)
    p.add_argument('--earliest',required=True,type=day,help='Street frame search cutoff, independent of sensor epoch')
    p.add_argument('--ground',action='store_true',help='Query or reuse KartaView candidates within the adapter budget')
    p.add_argument('--fetch',action='store_true',help='Acquire missing public evidence, no paid providers')
    p.add_argument('--limit',type=int)
    area=p.add_mutually_exclusive_group(required=True)
    area.add_argument('--all',action='store_true')
    area.add_argument('--bbox',type=float,nargs=4,metavar=('WEST','SOUTH','EAST','NORTH'))
    area.add_argument('--selection',type=Path)
    return execute(p.parse_args(argv))


if __name__=='__main__':
    sys.exit(main())
