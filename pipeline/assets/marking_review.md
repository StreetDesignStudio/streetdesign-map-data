# LA City street and marking inspections

This is the original evidence queue. Use the [engineering review](ENGINEERING.md) and [private delivery checkpoint](DELIVERY.md) for current completion and measured corrections.

Use this queue to check the **drawings and the gaps** on each approach. An empty search can mean an omission, poor imagery, an unsuitable data source, or a clear road. A record can be misplaced, duplicated, stale, or on another leg.

The unit is one directed leg × one subject. There are 15 checks per network leg. The queue covers only the supplied LA City legs. Candidate nodes remain in the corridor topology review until their connections are resolved. Start a separate, attributable run for any later jurisdiction. Do not infer adjacent-city or county coverage from this pilot.

## Reproduce the private queue

Run from the map data checkout. Use Python 3.12 with `shapely>=2.1`, `pyproj`, `numpy`, `pmtiles`, `mapbox-vector-tile` and `Pillow`. The pilot inputs are `pilot/legs.geojson` from [la_corridor_review.py](la_corridor_review.py) and `inputs/geom1.geojson` from [la_inventory.py](la_inventory.py). Use a private work directory outside the checkout for all inputs, outputs, images and review notes. Set `WORK` to that directory.

Export the nine [archived SDS source files](https://github.com/StreetDesignStudio/streetdesign-map-data/tree/152d7d9b48a1587f18ccceaa65608c1c173f821a/data/basemap) from a checkout containing that gh-pages revision.

```bash
python3 -B - "$WORK/archive" <<'PY'
from pathlib import Path
import subprocess, sys
from pipeline.assets.marking_review import ARCHIVES, SNAPSHOT
for name, _ in ARCHIVES.values():
    out = Path(sys.argv[1], name)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists():
        out.write_bytes(subprocess.check_output(['git', 'show', f'{SNAPSHOT}:data/basemap/{name}']))
PY

python3 -B -m unittest discover -s pipeline/assets -p test_marking_review.py
python3 -B pipeline/assets/marking_review.py \
  --legs "$WORK/pilot/legs.geojson" --land "$WORK/inputs/geom1.geojson" \
  --archive "$WORK/archive" --out "$WORK/paint" --as-of 2026-12-14
```

- `review-queue.jsonl` lists every task, its fingerprint, candidate IDs, flags and holds. Use each task ID once per active inspection file.
- `review-sources.json` maps candidate IDs to original attributes, QA flags, related conflicts and locators. Tile addresses use `z/x/y/layer/zero-based-feature-position`. Withheld arrows use the original `src_index`.
- `review-legs.geojson` attaches counts to the WGS84 search lines. `review-summary.json` provides totals by junction and subject. `review-manifest.json` records the source URLs and hashes.
- Keep records, captures, locators and reviewer details private. The separate bundle builder consumes aggregate counts and the per-leg presence of candidate records. This command never writes map tiles, certifies a design, or enables a layer.

## What gets compared

| Subject | Inspection |
| --- | --- |
| Curb, driveway, ramp | Follow both curb faces through the returns. Inspect real openings, lips, flares, sidewalk connections, accessible landings and ramp alignment. Record overlaps, offset, missing corners and changes in grade. |
| Red curb | Check the visible paint extents separately from posted restrictions, hydrant rules, bus zones and moved agency records. |
| Crosswalk, limit line, yield line | Inspect pattern, color, ends, direction and actual crossing location. Check each landing and the position of the approach line. |
| Lane line, centerline | Compare continuity, color, solid or broken patterns, pairing and transitions. Check one-way, median, parking and turning context. |
| Arrow, legend | Check each marking's text or movement, direction, lane and footprint. Inspect withheld points as well as archived drawings. |
| Bike paint, bus paint, hatching, other paint | Check for actual markings, including symbols, buffers, islands, non-red curb colors and special treatments. A mapped route alone cannot establish paint. |

The directed WGS84 centerline runs outward from the junction to a maximum of 100 feet in the pilot. Search within 80 US survey feet on each side over its actual length, clipped to County DPW Los Angeles **Land** in EPSG:2229. The radius controls retrieval only. Very broad roads, offset crossings, missing connections, parallel roads and overlapping windows need manual attention. The leg check tolerates 0.25 ft of export rounding. The search polygon uses the unbuffered boundary.

Use the maximum zoom of each pinned archive. R1 supersedes the old arrows and R3 supersedes the old lane and yellow lines. The R3 review file describes a flagged subset, so it is counted once for audit and never added again. The R1 withheld points are separate from R1 drawings. The older remaining layers include inferred curb faces, standardized ramps and driveways, reconstructed limit lines, agency and restricted-source crossings, and route alignments. Yield lines, hatching and other paint have no dedicated input in this edition.

Within a leg, repeated tile copies collapse by source ID or normalized geometry plus attributes. Tile fragments without a shared ID can survive. The geometry screen flags same-kind overlaps, lines meeting arrows, markings crossing the curb reference and ramp-to-driveway contact. These are distinct source pairs in plan view. Inspect the real geometry, grade, source dates and tile cuts before concluding that two records describe one object or a conflict.

## Enter and check an inspection

Collect permitted, dated overhead and street-level views of both sides, the junction end and the entire remaining leg. Use independent views. Inspect the approach before relying on the candidate list. Compare what is actually visible with **every** candidate and search for omitted objects. Record faded paint, cover, construction, date changes, and uncertain identity explicitly. Leave the task open if either view is unclear.

Create one JSON object per inspected task in a private JSON Lines file. Use this starter to generate a blank row for a specific task. The blanks deliberately fail review.

```bash
python3 -B - "$WORK/paint/review-queue.jsonl" "$TASK_ID" <<'PY'
import json, sys
with open(sys.argv[1], encoding='utf-8') as file:
    task = next(t for t in map(json.loads, file) if t['task_id'] == sys.argv[2])
capture = dict(file=None, sha256=None, source=None, captured=None,
               license=None, licensed_for_inventory=None)
view = dict(full_leg_clear=None, details=None, count=None, captures=[capture])
print(json.dumps(dict(task_id=task['task_id'], fingerprint=task['fingerprint'],
    reviewer=None, inspected=None, notes=None, uncertain=None, omissions_checked=None,
    geometry_checked=None, conflict_resolution=None, overhead=view, street=view,
    decisions={key: None for key in task['records']})))
PY
```

- Record the reviewer, inspection date, comparison notes and any uncertainty. Dates use `YYYY-MM-DD`. Record the acquisition date for each capture, distinct from the service update or download date. Choose and retain the acceptable earliest capture date for the specific review.
- In each view, provide the observed count for this subject and leg, location and direction details, and a list of captures. Mark `full_leg_clear` true only for complete visibility. Use explicit integer zero in **both** views for absence. Missing values stay open.
- Record a local file under the evidence directory, SHA-256 of its bytes, inventory permission, license reference and stable source locator without credentials. The [SDS imagery policy](https://github.com/StreetDesignStudio/streetdesignstudio.github.io/blob/549674eb7b512888b9eb5179c5d3bf312db66792/pipeline/curb_recon/imagery.py) supplies the provider list. Permitted source locators use HTTPS for County imagery, Esri, Mapillary or KartaView. Independently owned captures use `owned://street/<capture-id>` or `owned://overhead/<capture-id>`. Verify the rights for each use. Do not include Google imagery or substitute a land-cover product for photographs.
- Give every record one decision. Use `confirm` once for the matching object after checking geometry, `reject` for a false candidate, `other_leg` for an independently reviewed owner, or `duplicate` for a second representation of a confirmed object on this leg. Identify the related object and explain conflicts in the notes and `conflict_resolution`.
- Positive observations without matching eligible geometry stay open for a separately sourced correction. Rule-derived, withheld, restricted, route-only, standardized or repositioned geometry cannot pass as confirmed drawings. Divergent counts, overlapping confirmations and unresolved ownership also stay open. A finished comparison does not issue release approval.

Re-run with the same inputs, adding the following options to the command. Use the actual inspection cutoff for `--as-of`.

```bash
--reviews "$WORK/reviews.jsonl" --evidence-dir "$WORK/captures" \
--earliest-capture "$EARLIEST_CAPTURE" --require-reviewed
```

The normal report command returns success when it builds the queue. With `--require-reviewed`, exit code 2 after writing the report means at least one task is held. Invalid arguments or changed inputs also stop the command. Check the process result before consuming any existing files.

The gate validates task identity, checksums, image decoding, dates, permitted locators and recorded agreement. Humans remain responsible for actual location, coverage, independent observations, image date and licensing. The script cannot verify these facts from pixels or a URL alone.
