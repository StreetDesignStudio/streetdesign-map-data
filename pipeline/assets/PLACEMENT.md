# Review asset placement

Use `placement.py` for one immutable observation stream at a time. Run it on the **full regional input** so it can find inside/outside conflicts. The map can report the review backlog while asset placements are on hold. A clean stream establishes only the status of those records. It cannot establish coverage of absent assets, prove legal rights, or authenticate a reviewer.

## Rebuild the public counts

Run from the data repo. Use the same inputs and dependencies as `la_inventory.py`, Shapely 2.1 or later, pyproj and Pillow. Use a fresh output pathname for each edition.

```sh
python3 -B pipeline/assets/test_placement.py
python3 -B pipeline/assets/placement_summary.py inputs work/inventory/inventory.json \
  work/placement-summary.json --as-of 2026-12-14 --jobs 4
```

The summary checks every input against `la-source-lock.json`, reproduces the geography and checks the scope roster against the inventory. It runs all seven feeds within one scope before advancing. The first scope contains Los Angeles City. The second adds 27 LA County cities sharing land borders and Simi Valley in Ventura County. The third covers LA County's 88 cities and unincorporated land and excludes Simi Valley. The scopes overlap. Never sum them.

The public file has only `scope → feed → counts, reasons`. It deliberately runs without approval files or private imagery. Its `review` total includes records physically in scope plus disputed claims and malformed rows. `unreviewed` counts unchecked in-scope observations. Flags overlap. `prior_scope_required` is one unmet gate per feed, independent of row counts. `la_bundle.py` consumes this file. No row-level review evidence enters that bundle.

## Prepare a private edition

```sh
python3 -B pipeline/assets/placement.py inputs/socal_signs.geojsonl.gz work/signs-city-01 \
  --boundaries inputs/geom1.geojson --scope city --as-of 2026-12-14
```

Pass GeoJSON Features one per line, plain or gzip. Supply a 2D Point, LineString, Polygon or multipart equivalent. Inputs default to longitude and latitude in degrees. For State Plane California Zone V coordinates, set `properties.crs` to `EPSG:2229` and `properties.units` to `us_survey_feet`. A declared CRS or units at the feature level must agree. Reproject other frames explicitly upstream. A coarse regional envelope catches coordinate mistakes. Actual assignment uses the entire geometry and full-resolution DPW Land polygons in EPSG:2229. An overlap, touch, split, out-of-area claim or conflicting jurisdiction goes to review. No centroid assignment or snapping occurs.

Preserve `agency`, `source_url` (canonical HTTPS endpoint without credentials or query), `source_id`, `source_date` (YYYY-MM-DD), `source_date_basis`, `license`, `asset_type` or `control`, lifecycle fields and observed geometry. Keep `city` and `county` distinct from the provider and `maintainer`. Keep camera and sensor locations as separate evidence. Mark a proxy position with `geometry_role`. Source verification labels never confer approval. Control sites cannot stand in for signal equipment. Review service connections, merged records and inactive or proposed objects separately. A sign panel requires both ACTIVE and OPERATING plus a legible code. Resolve source errors in a versioned input with a crosswalk back to the original observation.

Each run stages and renames a new directory. It refuses an existing edition. Preserve the source, ledger, evidence and run directory privately.

| Output | Purpose |
| --- | --- |
| `manifest.json` | Input and output SHA-256 digests, scope, as-of date, counts, flags and `release_ready` |
| `history.jsonl.gz` | Unmodified source features and review digests for in-scope and disputed rows. Recover malformed rows by source hash and one-based line number |
| `review.jsonl.gz` | Observation digest, line, jurisdiction and reason codes for each held row |
| `verified.geojsonl.gz` | Reviewed WGS84 geometry, limited provenance fields, shift and uncertainty for passed candidates only |

## Record the review

Use the `observation_sha256` from the queue as a key in a separate, access-controlled JSON object. Each value is a single decision. The key hashes the entire original Feature as canonical compact sorted UTF-8 JSON through `placement.digest`. Any changed source field needs a new decision. Retain prior ledgers. The gate trusts the supplied adjudication ledger, so the operator must authenticate reviewers and approve its version outside this script. Raw source properties cannot sign themselves off.

For an acceptance, supply the following fields. Executable synthetic examples are in `test_placement.py`.

| Fields | Meaning |
| --- | --- |
| `decision`, `asset_id`, `reviewer` | `accept`, stable physical or site identity, authorized reviewer |
| `reviewed_on`, `valid_through`, `jurisdiction` | ISO dates covering the run and a matching DPW land name |
| `identity_checked`, `publishable`, `publication_basis` | Both booleans true and a documented rights basis for the derived output |
| `method`, `rationale`, `placement` | `survey` or `paired_imagery`, why the target was identified and moved or retained, and `independent` or `curbside` |
| `final_geometry`, `error_ft` | Full WGS84 target geometry of the same type and a positive horizontal uncertainty in US survey feet |
| `evidence` | Array of independent, dated measurements described below |

Every evidence entry requires `kind`, `target: "asset"`, `visibility: "clear"`, `observed_on`, unique `reference`, `license`, WGS84 target `geometry`, positive `error_ft` and lowercase `sha256`. Keep licensed evidence bytes in `EVIDENCE_ROOT/<sha256>`. Symlinks, duplicates and changed bytes fail. For `survey`, store one GeoJSON Feature with the exact asset ID as `id`, matching geometry and matching `observed_on`, `reference` and `error_ft` properties.

For `paired_imagery`, inspect an `aerial` view plus a `street` or `field` view. Paint also needs both views when a survey exists. Document image registration and target measurements under `registration` for each view. Preserve the optional camera point in `sensor_geometry`. Check capture dates, visibility, parallax, occlusion, panel face, side, grade and identity across views. If licensing prevents retention, a target is ambiguous or a view is obscured, keep the observation on hold. The code verifies image decoding, metadata and geometry consistency. A reviewer must determine what is visible and whether the evidence is current and independent.

Choose the maximum positional error from the project's documented use case. No default stands in for an agency standard. The final error must fit that budget and keep the entire feature inside its jurisdiction. Every measurement must match or fit within the residual allowance in both directions after its own uncertainty is deducted. The reported shift summarizes the original-to-final geometry difference.

For curbside or previously snapped points also include `curb` with `id`, `edition_sha256`, `segment`, `side` and `offset_ft`. Store a matching single GeoJSON Feature at the digest, with that ID and directed two-vertex WGS84 LineString. Select the correct segment from a documented edition. The check measures left or right relative to vertex order and the unsigned perpendicular distance in survey feet. Projections outside the segment, uncertain sides and inconsistent offsets fail. A nearby curb alone cannot authorize a move.

To retire a prior observation, use `decision: "superseded"`, the same `asset_id`, `reviewer`, `reviewed_on` and the successor's observation digest in `replaced_by`. Keep both observations in the same input. The successor must have the same source identity, a later source date and a passing acceptance. Missing, duplicate or stale replacements block release.

## Enforce order and release

```sh
python3 -B pipeline/assets/placement.py "$SOURCE" "$OUT" \
  --boundaries inputs/geom1.geojson --scope city --as-of "$AS_OF" \
  --reviews "$LEDGER" --evidence-root "$EVIDENCE_ROOT" \
  --max-error-ft "$PROJECT_ERROR_FT" --release
```

For `neighbors` add `--neighbors work/inventory/inventory.json`, `--adjacent-land work/simi.geojson` and `--prior CITY_DIR/manifest.json`. The Simi file is an EPSG:2229 FeatureCollection with `CITY_NAME` set to Simi Valley. The summary builder extracts this geometry from the same checked TIGER edition as the inventory. For `county`, keep both geography arguments and supply the neighbors manifest as prior. Keep the full source, boundary hashes, date, error budget and all earlier acceptances fixed across the chain. Use immutable prior directories from a trusted run.

The Python entry point is `placement.run(source, out, *, boundaries, as_of, scope='city', reviews=None, evidence_root=None, neighbors=None, adjacent_land=None, max_error_ft=None, prior=None)`. Require `manifest['release_ready'] is True` before consuming any candidate file. The CLI's `--release` exits 2 on an incomplete or empty release. The default audit command writes diagnostics for a blocked edition. A release check covers one stream. Independently reconcile identities between feeds, enforce coverage expectations, inspect rendered geometry and verify the exact deployed artifact before claiming a complete map.
