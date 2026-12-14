# SDS map and CAD delivery

**Goal.** An engineer opens a location and gets accurately placed, supported existing conditions in one layer per asset type, with matching CAD output. The pipeline does the collection, reconciliation and checks. Keep the work history off the public map.

## Acceptance for this change

Start with the two LA City pilots, first the six connected Westwood junctions from Wellworth through Massachusetts. Keep the rest of LA City, the adjacent municipalities and LA County visible as separate, dependent work. Do not add overlapping geographic totals or extrapolate pilot coverage.

1. Rebuild the locked LA inputs. Generate a private record of the action, intermediate result, evidence, contribution to the map and CAD, blocker and next action at each step. Identify individual tasks and source records across runs. Distinguish actual changes in evidence from a rerun.
2. Reconcile the 11 pavement subjects and four other checks on each eligible approach, possible crossings, full transitions, curb flags and all seven regional placement feeds. Revalidate any private observations and keep them separate from decisions. Require valid coverage at both ends before considering a block. Never promote a count of observations, nearest hits or path checks to a count of assets.
3. Test the point-only LADOT crosswalk source against the line drawings. Identify missing or ambiguous links, conflicts and changes in individual drawings between editions, including changes masked by unchanged class presence. Do not publish point-derived footprints, infer a curb correction or credit removal as verification.
4. Keep evidence review, geometry approval, publication and matching downloaded CAD distinct. An empty, missing, duplicated, stale, altered or incomplete input cannot produce a false success. Rebuilds leave the seven issued files and the pinned guide byte-identical. Run offline regressions and an end-to-end replay on real inputs.

## How the work advances

| Operation | Intermediate record | Consequence for the engineer |
|---|---|---|
| Pin inputs, dates, coordinate systems and package versions | Edition digests and source identities | Every subsequent decision can be traced to its inputs. |
| Test land membership and measure offsets | Seven feeds per scope, LA City row and hold reason, curb exceptions | Jurisdiction conflicts and possible misplacements remain separate. No automatic snapping. |
| Compare source points, drawings and competing editions | Point IDs, drawing footprints, ambiguity and dropped records | An inferred footprint or an omitted drawing cannot become a verified existing condition. |
| Recheck both imagery views against each task | File, permission, date, full approach and omission checks | A source hit or a blank search cannot settle paint presence or position. |
| Resolve the full junction and transition on each arm | Node, side arms, end profiles and evidence versions | A named path can advance to midblock inspection only when both ends pass. No line is extended by inference. |
| Check issued references separately from physical delivery | Hosted file digests and optional product discrepancies | Site availability and normalized assertions never earn verified placement credit. |
| Recompute progress and compare exact records | Checkpoints, changed items, reasons, next open junction | An operator can resume the affected work without manually updating status or recounting the queue. |

The first inspection group proceeds from Westwood at Ohio to Holman and Massachusetts, then Wilkins, Rochester and Wellworth on the other side of Ohio. Finish the other Westwood locations, then Sunset. Source order only ranks work. It makes no assertion about priority in the field. A new approval needs the appropriate evidence even if the original source looks plausible.

## Operation

Follow [the environment and source instructions](LA_REVIEW.md). Every full rebuild runs the tracker. Use private paths on a persistent work volume. The cache holds long-lived history. Use a new run folder for each rebuild.

```sh
python -B pipeline/assets/la_rebuild.py "$CACHE" "$RUN" --fetch
python -B pipeline/assets/la_delivery.py "$CACHE" "$RUN" --cached --live
```

The first command can omit `--fetch` after the source cache is populated. The second is an optional refresh that also compares the seven hosted files and the separate intersection index. It makes eight read-only requests. Omit `--live` to work offline. A changed digest fails the refresh. The reference comparison says nothing about visible symbol placement. No command here can publish.

- `$RUN/production-events.jsonl` records start, checked or blocked with the operation, output, downstream effect and time. A failed build cannot earn a successful event for that operation. A digest identifies the product at the time of the event.
- `$RUN/private-placement/` contains the seven LA City hold streams. The tracker checks each uncompressed stream against its edition digest and reconciles the reason counts. A feed and row number locate a source observation within this edition. The observation hash distinguishes changes. A row ordinal alone cannot establish identity across imports.
- `$CACHE/delivery/history.sqlite` keeps the input pins, outcome steps and changed records. Keep it between runs. Each transaction checks prior snapshots and adds only differences. Repeating the same evidence, assessment date and code produces the same checkpoint. Missing records, changed versions, newly passed checks and reopened items are separate. Checkpoint digests detect inconsistency. Preserve a trusted receipt separately to detect rollback or replacement.
- `$RUN/private-delivery/checkpoint.json` gives the run number and current checkpoint. The subfolder named for the digest contains `outcomes.md` and `outcomes.json`. The latter includes the next unresolved junction and exact task IDs. Reports preserve counts and pinned IDs. Source photos, reviewer names, notes and credentials stay outside the tracker.
- Only the original seven files under `$RUN/public/` are uploaded by the existing manual rebuild workflow. A hosted runner with an empty temporary cache starts a fresh baseline. The workflow does not persist private history between hosted jobs. Do not commit private state or upload it to Pages.

For a continuation, recover the protected cache, check the last receipt and run with the same inputs. Example read-only queries for the production operator follow.

```sql
SELECT step, outcome, action, intermediate, impact, blocker, next_action
FROM latest_steps ORDER BY position;

SELECT stream, reason, count(*) FROM changes
WHERE run = (SELECT max(run) FROM runs) GROUP BY stream, reason;

SELECT item, json_extract(details,'$.kind'), json_extract(details,'$.holds')
FROM latest_records WHERE stream = 'check'
AND json_extract(details,'$.node') = 'WES-642818330-184235772'
AND NOT json_extract(details,'$.complete') ORDER BY item;

SELECT item, json_extract(details,'$.holds') FROM latest_records
WHERE stream = 'path' AND NOT json_extract(details,'$.complete');
```

## Optional private inputs

The default run needs no provider credentials or drafts. The production operator can provision `$CACHE/delivery/inputs.json` once. Subsequent full builds load the private inputs automatically. Explicit CLI inputs take priority when refreshing an existing run. Missing configured files, unrecognized configuration keys, stale editions and digest failures stop the comparison. Obtain expected digests from an independently checked source.

| Key | Private file or value | Use |
|---|---|---|
| `as_of` | ISO date between the baseline and assessment day | Bound the validity of evidence. Defaults to the release date. |
| `drafts` | `true` reads `delivery/drafts/*.json` | Validate raw draft exports with the [intake rules](review_inbox.py). Replays collapse by UUID. Conflicts fail. Drafts remain pending. |
| `styles_sha256` | `delivery/styles.json` | Compare LADOT crosswalk attributes to the paired point file by ID. Reacquire both if coverage changes. |
| `points_sha256` | `delivery/points.json` | Recheck the agency point snapshot below. |
| `compare_r4` | `true` uses the pinned marking archive in `$CACHE/r4/` | Identify added, retained or absent drawings in the [unissued draft](INTERSECTIONS.md). |
| `reviews_sha256` | `delivery/reviews.jsonl` | Reassess the current [approach decisions](marking_review.md) from the protected captures. |
| `decisions_sha256` | `delivery/decisions.jsonl` | Check the current [transition decisions](INTERSECTIONS.md), including side streets and the far end. |
| `earliest`, `offset_ft`, `heading_deg` | Permitted capture cutoff and approved transition tolerances | Decisions require explicit values. Protected captures default to `delivery/evidence/`. |
| `products_sha256` | `delivery/products.json` | Optional discrepancy check against independently prepared reports. |

Use a new file for a new point snapshot. The original source is the [NavigateLA crosswalk layer 161](https://maps.lacity.org/arcgis/rest/services/Mapping/NavigateLA/MapServer/161). Retrieve only the pilot windows. No photographs are requested.

```sh
python -B pipeline/assets/crosswalk_audit.py "$RUN/intersections/intersections.json" "$SNAPSHOT"
python -B pipeline/assets/la_delivery.py "$CACHE" "$RUN" --points "$SNAPSHOT" --points-sha256 "$PIN" --as-of "$DAY"
```

The query checks the object ID set in each window, rejects truncation and merges overlapping windows only when records agree. It uses California State Plane Zone V, EPSG 2229, US survey feet, then restricts points to the existing LA City approach search areas. The check asks whether a point falls in the convex hull of the archived drawing. It reports both shared points and multiple hits as ambiguous. Boundary hits count. The geometry stays untouched. A date attribute may be blank and is never taken as an imagery capture date. The point-only provenance rule also applies without a fresh snapshot. A corrected footprint needs its own independent geometry.

The optional [placement comparison](delivery_products.py) accepts a pinned `sds.placement-comparison.v1` report. It binds the source and site commits, assessment date, per-feed placement manifests, review and history streams, original capture hashes and reported normalized rows for both map and CAD. See the [offline tests](test_delivery.py) for the exact schema. It compares asset ID, type, layer identity across products, geometry, observation and review hashes. A missing or mismatched row stays visible. The general comparison cannot independently extract every identity from the public map and native CAD files. A [separate curb reader](ENGINEERING_EXPORT.md) checks two reference cuts only. Even two agreeing reports remain blocked. Controls, unverified positions and pavement are ineligible.

## December 14 baseline and continuation

- The LA City run retained 108,602 in-boundary observations and 453 disputed claims from seven regional sources. The 9,758 curb exceptions overlap other counts. These are separate from the citywide tiled point inventory.
- The private source comparison found 420 unique one-point matches, 64 ambiguous matches and 43 empty envelopes among 527 archived point-derived drawings on both pilots. None gained stripe endpoints. The December 14 point snapshot SHA-256 is `cff6026daaeb1c02582b5553521554720acf04bd9fbfb41b6bd332ef81450379`.
- At the six Westwood junctions, 11 of 20 crosswalk drawings intersected an inferred curb. This is a reason to check both sources. The unissued draft retained 17 of 20 limit-line records. Two were missing at Wellworth and one at Rochester. No corrections or removals were accepted.
- The pilot starts with 280 source junctions, 29 possible crossings, 974 source approaches, 14,610 checks and 306 named paths. Of the 10,714 pavement checks, 7,115 have no nearby record. None had an accepted pair of views in this replay. All 306 paths remain held. No verified placement, paint release or CAD delivery resulted.

The next production work is dated, permitted overhead and street evidence for the four approaches at Westwood and Ohio. Reconcile the two flagged crossings and inferred limit lines against measured curb and transition geometry. Hold the adjoining blocks until the opposite junctions also pass. Preserve source identity and per-asset layers across municipal boundaries. Advance the citywide, adjacent and county scopes separately. A future product reader must recover actual identities and positions from deployed artifacts before any direct delivery credit can be enabled.


## Engineering records and field sheets

The [production plan](ENGINEERING.md) governs disposition. The basic inspection report measures evidence only. The private checkpoint also requires judgment against the current context, including referral dependencies. The public viewer has no inspection workflow.

The per-checkpoint `approaches.csv` lists directions, controlling records to inspect, cross-section conflicts, transition links and the possible crossings that still need a connectivity decision. `inspection.csv` retains every subject, even where the original search returned nothing. The coordinates identify the junction. They cannot be reused as asset positions. A blank historical lane count means no usable count. These sheets are read-only derivatives. Write actual decisions to the controlled inputs. The `control`, `prior`, `pattern`, `agency_style`, `arrow`, `continuity`, `criterion` and `check` streams preserve the comparisons behind them.

For a fresh confidential comparison after the standard rebuild, collect a separate snapshot with `python -B pipeline/assets/engineering_crossings.py "$RUN/intersections/intersections.json" "$NEW_FILE"`. Check and pin the original content, set `styles_sha256`, and retain both source files under the configured names. An optional archive of the two site model reports is fetched at a fixed revision with `la_rebuild.py --fetch`. Without that cache no historical comparison is claimed. A partial or changed cache fails.

### Private proposed additions or replacements

Supply `--corrections` and `--corrections-sha256`, or `corrections_sha256` for `delivery/corrections.jsonl`. Set the earliest permitted capture date and evidence directory. Each row carries a stable UUID in `proposal_id`, `task_id`, `fingerprint`, `interpretation_version` from the worksheet context version and `replaces` as an existing candidate ID or null. Record `movement`, `reason`, `author`, independent `checker`, `inspected`, `checked`, `method`, positive `uncertainty_ft`, `crs` of `EPSG:2229`, measured two-dimensional `geometry` with GeoJSON structure, and the two capture objects `overhead` and `street`. Keep the raw row private. Review the [schema and association checks](engineering_corrections.py) before collecting evidence. Pending proposals must be retained for this source edition. Resolve them through adjudication of a new internal source edition, leaving the original record history intact.
