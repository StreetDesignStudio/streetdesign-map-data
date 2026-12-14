# Intersection-first review for LA City

## Plan and acceptance

The first job is to find every approach of a junction, follow each transition to its actual observed end, and identify affected blocks before reconciling the roadway between them. Keep the December 14 pilot and previously issued CAD geometry unchanged.

1. Replay the county road and land sources and the original checks. Compare the three reference windows at Westwood and Ohio, Westwood and Wilshire, and Sunset and Hollywood. Include Holman as the neighboring endpoint. Log the differences between the archived and draft lane editions without promoting either.
2. Run Westwood before Sunset. Give every node and approach a stable reference to the source and its previous tasks. Follow the original centerline through bends to the next junction or source limit. Keep forks, split crossings, discontinuities and changes in grade open. Every corridor segment inside city land must be accounted for, including segments with one or no known endpoint.
3. Inspect approaches before connecting blocks. Record measured transition ends, lanes, marking type, offset, direction and evidence. The review area must accommodate pockets longer than 100 ft. Missing source records require an explicit check. Protect dates, evidence and adjudication separately from the public map. Detect when a changed decision at either end invalidates a dependent block.
4. Exercise the map at desktop and phone widths with both a shared junction and a held crossing. Check that old drafts still work, new drafts match the selected source and extent, and stale or fabricated observations fail intake. Test that held, overlapping, incompatible or incomplete ends cannot enable interpolation or release. Check the 540 ft Ohio to Holman example and verify that diagnostics do not enter map geometry or CAD.
5. Continue to midblock comparison only after both ends are independently checked. Require separate review of driveways, islands, curvature, tapers, parking changes and other midblock conditions. Expand LA City first, then adjacent municipalities, then LA County. Freeze and compare each edition. No geographic inference from the two pilots.

## What the replay measures

The [LA review bundle](LA_REVIEW.md) and its original 14,610 tasks remain unchanged. The supplemental queue uses the same LA County CAMS OBJECTIDs and DPW land polygons. Distances and offsets use EPSG:2229 US survey feet. Each guide stores WGS84 longitude, latitude and accumulated distance along the projected path. The model retains the county road geometry, even when its position or connectivity needs correction. A guide is never a lane line.

| Corridor | Junctions | Possible crossings | Directed arms | Corridor paths | Centerline ft | Feet outside old areas |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Westwood Blvd | 36 | 4 | 146 | 37 | 18,159.49 | 11,338.79 |
| Sunset Blvd | 244 | 25 | 918 | 269 | 107,320.82 | 61,951.68 |

Of the 1,064 arms, 974 have original checks and 90 await topology review. The 11 pavement classes account for 10,714 original checks. Of those, 3,599 have a nearby record and 7,115 need an omission check. Zero are approved. These counts include historical arrow leads. Do not infer that an arrow is present. Additional checks for curbs, red curb, driveways and ramps are separate.

Lengths use each named path once. The old coverage area is the union of flat-ended search bands extending 80 ft on either side of each original junction approach. The remaining 73,290.47 ft describe a gap in search area, not paint quantity, physical street length surveyed or lane-miles. The 306 corridor paths plus 456 side paths give 8,382 path/class screens. This second screen overlaps the first. Proximity screens can also overlap each other.

The December 14 run retained 31 links between same-name nodes, including eight along side streets. Twelve corridor paths have one or more open ends, including the Sunset segment from CAMS 195316 with neither endpoint matched. Five diagnostics record a fork and four near gaps. Holds can overlap. No midblock was cleared. For 136 paths a path or required intersection has a topology issue. The remaining 170 lack complete arm decisions.

## Reproduce and import

Follow the environment and cache directions in [LA_REVIEW.md](LA_REVIEW.md). A standard rebuild now produces the intersection directory in the private run. For example, from the repository root, with the locked cache and a new run directory, run the following.

```sh
python -B pipeline/assets/la_rebuild.py /tmp/sds-inputs /tmp/sds-run
sha256sum /tmp/sds-run/intersections/intersections.json
python -B pipeline/assets/review_inbox.py /tmp/sds-run /tmp/pending.jsonl /private/exports/*.json \
  --intersections /tmp/sds-run/intersections/intersections.json
```

Only the supplemental `intersections.json` matching [the pinned digest](intersection-index.sha256) belongs under the site’s versioned intersection-review directory. The original web bundle stays pinned separately. The private inspection file contains source references, comparisons and withheld leads. Keep all private files, captures, exports and decision ledgers outside the public tree. Browser exports include a local UUID and approach fingerprint. A missing or stale edition, wrong arm, coincident offsets, invalid heading, out-of-bounds station or unauthorized topology profile fails intake. Browser findings remain pending even when fields are complete.

The optional comparison is reproducible with the three locked PMTiles under `data/basemap/2026-12-09-lane-lines-r4` from the [unissued draft](https://github.com/StreetDesignStudio/streetdesign-map-data/tree/dc13b1bc957a5b301466426df684e3a40001c786/data/basemap/2026-12-09-lane-lines-r4). Use the matching local directory as the last argument.

```sh
python -B pipeline/assets/intersection_network.py /tmp/sds-inputs /tmp/sds-run /tmp/comparison --compare /private/r4
cmp /tmp/sds-run/intersections/intersections.json /tmp/comparison/intersections.json
```

The comparison found presence changes in 194 path/class pairs. Archive-only versus draft-only counts were 3 and 7 for arrows, 60 and 18 for centerlines, 34 and 7 for lane lines, 65 and 0 for limit lines and 0 and 0 for crosswalks. Unchanged presence says nothing about alignment. No draft geometry, comparisons or identifiers enter the site index.

## Private decisions and invalidation

1. Start the [local operator workspace](LA_REVIEW.md#review-and-return). Open [Ohio](http://127.0.0.1:8050/sds-inspection/?review=WES-642818330-184235772) and follow Westwood southeast to Holman. Independently establish geometry, controls, lane counts, each marking, gaps and the complete transition extent on all arms of both junctions. A visual check of four undated aerial windows was useful for triage only. Check intermediate turn arrows, curb access and continuation changes over the entire 539.95 ft. Resolve the Wilshire split and complex Hollywood branches as junctions before considering connecting paths.
2. Enter one current record per approach in a private JSONL ledger. See [the synthetic fixture](test_intersections.py) and [the checks](intersection_decisions.py) for exact fields. Each record includes the index hash, versioned target, inspector and independent reviewer, dates, disposition, uncertainty and checks. For each view, record registration, observed lanes, markings, and the union of visible station intervals with coordinates and image hashes. Sources must meet the [existing imagery requirements](marking_review.md). Supply owned or appropriately licensed inventory evidence. A link, successful API response or model score cannot establish an observation.
3. Supply an independently obtained digest, approved date cutoff and project-specific tolerances. Never derive tolerances from a desired result. The ledger digest validates bytes. Reviewer authority, actual imagery rights, visibility, registration quality and the truth of observations require independent review. Use a fresh output path each time.

```sh
python -B pipeline/assets/intersection_decisions.py /tmp/sds-run/intersections/intersections.json /private/next.json \
  --as-of "$REVIEW_DATE" --ledger /private/decisions.jsonl --ledger-sha256 "$LEDGER_SHA256" \
  --evidence-dir /private/evidence --earliest-capture "$CAPTURE_CUTOFF" \
  --offset-ft "$OFFSET_TOLERANCE" --heading-deg "$HEADING_TOLERANCE" \
  --prior /tmp/sds-run/intersections/midblocks-private.json
```

Each end looks outward from its junction. At the opposite end reverse lateral order and offset sign. Compare headings relative to the local outward tangent so bends do not require identical compass bearings. A missing arm, unresolved topology, conflicting evidence, overlap or profile discrepancy holds the path. An eligible interval starts at the first observed end and finishes at path length minus the second end station. A changed decision at either junction invalidates dependent work, even when the edit was on a side approach. A prior report can identify changed work but cannot grant eligibility.

The most permissive output is `inspect_midblock`. It authorizes inspection only. Separate marking-level evidence and approval remain necessary before any geometry release. A changed source edition requires a fresh index, versioned site path, producer and consumer pins, regression tests and review of all invalidated work.

## Delivery receipt

Producer baseline `25e2283da75dd1f9443a8a5c4f143fa1a93b22c7`. PASS with Python 3.12 and the locked dependencies, including NumPy 2.3.5. The integrated rebuild reproduced all seven issued files. Its supplemental index matched the independent comparison and the [site candidate](https://github.com/StreetDesignStudio/streetdesignstudio.github.io/pull/118). PASS on 95 local tests with SDS_LA_INPUTS set. Six synthetic browser records imported as pending only. BLOCKED for actual pavement publication while the evidence is unresolved.
