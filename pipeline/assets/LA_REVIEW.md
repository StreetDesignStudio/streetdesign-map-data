# LA asset inventory and review

Use the [SDS map](https://streetdesignstudio.github.io/map/?reach=city) for reference features and exports. Follow the [engineering production plan](ENGINEERING.md) for internal work. The release unit is a versioned set of geometry, evidence and exclusions. A source row is an observation. A field asset can have several observations, components, signs and faces. Keep the raw identity, source coordinates, date, method and uncertainty through every step.

## Reproduce the December 14 edition

Run from this repository on Python 3.12, using a private work directory with room for archives. These commands make no remote writes.

```bash
python3 -m venv /tmp/sds-geo
source /tmp/sds-geo/bin/activate
python -m pip install -r pipeline/assets/requirements-la.txt
python -B -m unittest discover -s pipeline/assets -p 'test_*.py'
python -B pipeline/assets/la_rebuild.py /tmp/sds-inputs /tmp/sds-run --fetch
SDS_LA_INPUTS=/tmp/sds-inputs/inputs python -B pipeline/assets/test_la_inventory.py
```

Without `--fetch` the same command with a new output directory runs from the retained cache. Keep that cache with the run. `inputs` contains the 19 files in [the source lock](la-source-lock.json). `archive` contains the nine dated SDS files in [the approach review](marking_review.py). `cams` contains the original network responses. The archive revision is `152d7d9b48a1587f18ccceaa65608c1c173f821a`. Raw response digests and a second content digest let reviewers identify changes in order, whitespace or five portal engagement fields. A substantive edit stops the build.

Use only the seven files in `public/` for a focused site release. Compare the SHA-256 of `release.json` with [the expected checksum](la-release.sha256). The release pins the six products individually. Archive all other run outputs privately. If inputs change, stage a **new** version, examine differences in the geographic roster, source IDs, evidence, records in each scope and per-class omissions, replay the tests and review the deployment diff. Never overwrite an issued version. Refresh the map data directory, module import versions, manifest pin and targeted site release together. Revert by switching back to the previous immutable bundle and code together.

The [intersection review procedure](INTERSECTIONS.md) extends this run with a separately pinned road guide and private queues outside `public/`. For that supplemental map tool, the only publishable output there is `intersections/intersections.json`. Keep the inspection and decision files private. The seven-file review release remains unchanged.

Each full rebuild also updates the [private production history](DELIVERY.md). It links each check to its source, intermediate result and effect on the map and CAD. Keep the history and per-record placement holds outside the public artifact.

## Where each record goes

1. Ingest raw provider rows with `build_layers.py`. Retain source IDs and versioned originals. `dedupe_layers.py` suppresses exact replays and tracks proximity separately. Historical downloads may already have lost observations. Recovery requires the original source, never a geometrically invented point.
2. `la_inventory.py` uses LA County DPW **land** polygons (EPSG:2229), DPW land-city lines and Census TIGER/Line incorporated places. Assign a point once, quarantine boundary ties and remove buffered copies at the maximum vector-tile zoom. This reconciles the downloaded point streams and tile points. Line and polygon completeness needs its own evidence. Check each scope independently.
3. `placement_summary.py` replays the [position gate](PLACEMENT.md) without an approval ledger on all seven regional feeds. It checks 21 geography/feed combinations against the inventory. Conflicting jurisdiction claims outside a boundary appear separately. A point can be eligible for display as an agency observation and still lack approved placement. Never sum across feeds or geographic scopes.
4. `curb_alignment.py` compares selected city point classes to a dated, generalized BOE curb reference digitized from 2014 imagery. Inspect both the curb and the point when the distance exceeds 15 US survey ft. Check gaps when no reference exists within 100 ft. These thresholds prioritize inspection. They confer no positional accuracy. Never snap poles, signs, valves, signal heads or controls to a curb by default.
5. `la_corridor_review.py` inventories distinct-street nodes, separate grade candidates and directed legs inside city land. Check the [12 historical aerial observations](la-aerial-checks-20261214.json) and the supplemental topology file. Split roads can give multiple nodes at one physical crossing. Proximity to an agency control does not identify its corresponding pole or head.
6. `marking_review.py` generates one task for each leg and class, including locations without a drawing. See the [image, registration and omission requirements](marking_review.md). Keep hidden paint and unresolved geometry out of CAD. Never count opening an aerial or panorama link as review.

## Geographic order and current limits

| Scope | Geographic rule | Regional records inside | Outside claims under review |
|---|---|---:|---:|
| LA City | Los Angeles land only | 108,602 | 453 |
| City + neighbors | City plus 27 LA County land neighbors and Simi Valley | 213,855 | 1,034 |
| LA County | 88 cities and unincorporated land, including islands | 525,347 | 85 |

The views overlap. Simi Valley is in Ventura County. Malibu is county only. Proximity and offshore boundaries do not establish land adjacency. The neighbor and county rows describe inventory availability. They do not establish readiness for placement release. The current city run includes 1,013,992 physical point observations, 790,567 screened for curb proximity and 9,758 pending curb checks. Sunset and Westwood have 974 junction legs, 14,610 approach checks, 8,149 with no nearby records, and 90 additional legs awaiting topology review. All approach checks and regional placements await evidence. Record coverage elsewhere remains unknown.

## Review and return

In the site checkout run `python -B pipeline/serve_la_review.py dist` against the built distribution. Keep private files outside that directory. Open [the local inspection workspace](http://127.0.0.1:8050/sds-inspection/) and choose **Review**. Then inspect a curb flag or a named approach, or record an observation on a selected point or the map center. Compare surface geometry in an overhead view to a dated street-level image or field observation. Record image references, dates and issues including obstruction, changed conditions, possible duplicates and absence. The street view camera location is never a surveyed asset. Browser drafts stay on the device. Export them to a private folder before clearing browser data.

```bash
python -B pipeline/assets/review_inbox.py /tmp/sds-run /tmp/pending.jsonl /path/to/SDS-review-*.json
```

Repeated draft IDs must be identical. Stale editions, moved inspection targets and invented approach IDs fail intake. Intake binds the curb archive ordinal or exact task fingerprint and emits only pending work. General observations require source and jurisdiction matching. An independent reviewer must check identity, image rights, registration, date, geometry and uncertainty, then supply the protected evidence files and adjudication ledger to the two gates. Keep originals and rejected alternatives. Neither CLI trusts a browser decision. Release approved positions first for LA City, then for adjoining municipalities and lastly for the county. A failed gate leaves the last issued data intact. The production workspace stays separate from the public map.

## Sources

[LA County DPW city boundaries](https://dpw.gis.lacounty.gov/dpw/rest/services/CityBoundaries/MapServer), [Census TIGER/Line 2025](https://www2.census.gov/geo/tiger/TIGER2025/PLACE/), [LA County CAMS](https://services.arcgis.com/RmCCgQtiZLDCtblq/arcgis/rest/services/eGIS_Addressing_ROAD_LINES/FeatureServer/0), SDS inventories, original reporting agencies and [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The camera and mapping providers retain their respective terms. This procedure does not redistribute images.
