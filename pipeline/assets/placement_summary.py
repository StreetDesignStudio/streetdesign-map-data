#!/usr/bin/env python3
"""Replay placement on seven locked feeds. Keep optional city hold references private."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import tempfile
import shutil

import shapely as sh

if __package__:
    from . import la_inventory as inventory, placement
else:
    import la_inventory as inventory, placement


def scan(args):
    key, root, edition, work, when, scope = args
    result = placement.run(
        root / ('socal_' + key + '.geojsonl.gz'), work / scope / key,
        boundaries=root / 'geom1.geojson', scope=scope, as_of=when,
        neighbors=edition, adjacent_land=work / 'simi.geojson')
    return key, {k: result[k] for k in ('counts', 'reasons')}


def reconcile(roster, scope, key, totals):
    """Cross-check private spatial assignment against the independent inventory tally."""
    inventory_counts = roster['scopes'][scope]['counts']
    interior = sum(inventory_counts.get('socal_' + key + suffix, 0) for suffix in ('', '_review'))
    counts, flags = totals['counts'], totals['reasons']
    placement.require(counts['input'] == roster['checks'][key]['source_records'], 'input_count_drift')
    placement.require(flags.get('unreviewed', 0) == interior
                      and counts['review'] == interior + flags.get('claimed_inside', 0)
                      and counts['review'] + counts['outside'] == counts['input'],
                      'placement_inventory_mismatch')


def build(root, edition, out, as_of, jobs=1,
          lock=Path(__file__).with_name('la-source-lock.json'), private_city=None):
    root, edition, out = map(Path, (root, edition, out))
    placement.require(not out.exists(), 'output_exists')
    if private_city is not None:
        from delivery_history import safe_private
        private_city=safe_private(private_city,out.parent)
        private_city.mkdir(parents=True,mode=0o700)
    placement.day(as_of)
    expected = placement.parse(Path(lock).read_bytes())
    placement.require(inventory.inputs(root) == expected, 'source_drift')
    cities, phases, geoid, lines = inventory.geography(root)
    roster = placement.parse(edition.read_bytes())
    placement.require(roster['dpwLines'] == lines and roster['sourceCommit'] == inventory.EDITION
                      and all(roster['scopes'][k]['ids'] == [geoid[n] for n in phases[k]]
                              for k in placement.SCOPES), 'roster_drift')
    summary = {}
    with tempfile.TemporaryDirectory() as tmp, ProcessPoolExecutor(max_workers=jobs) as workers:
        work = Path(tmp)
        inventory.dump(work / 'simi.geojson', {
            'type': 'FeatureCollection', 'crs': {'type': 'name', 'properties': {'name': placement.NAD}},
            'features': [{'type': 'Feature', 'properties': {'CITY_NAME': inventory.SIMI},
                          'geometry': placement.parse(sh.to_geojson(cities[inventory.SIMI]))}]})
        for scope in placement.SCOPES:
            print('Checking', scope, flush=True)
            tasks = [(key, root, edition, work, as_of, scope) for key in inventory.REGIONAL]
            summary[scope] = dict(workers.map(scan, tasks))
            for key, totals in summary[scope].items():
                reconcile(roster, scope, key, totals)
                if scope=='city' and private_city is not None:
                    # Only the source row, observation digest, jurisdiction and hold codes.
                    # No raw features, ledger, imagery or review text.
                    shutil.copyfile(work/scope/key/'review.jsonl.gz',private_city/(key+'.jsonl.gz'))
                print(scope, key, totals['counts'], flush=True)
    placement.require(inventory.inputs(root) == expected and placement.parse(edition.read_bytes()) == roster,
                      'inputs_changed')
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open('xb') as stream:
        stream.write(placement.encode(summary) + b'\n')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root', 'edition', 'out'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--as-of', required=True)
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('--private-city',type=Path)
    parser.add_argument('--lock', type=Path, default=Path(__file__).with_name('la-source-lock.json'))
    build(**vars(parser.parse_args()))
