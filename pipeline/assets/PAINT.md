# Reconstruct pavement from sensor observations

Run the private producer on Python 3.12 from the repository root. It produces editable historical candidates. Public map loaders and issued CAD must never read this directory. All outputs carry a release hold. No secrets, hosted notebooks or paid imagery calls are needed for this path.

## Run

Use a private work directory outside the checkout. Start with the intersection graph and matching source cache from [the locked build](LA_REVIEW.md). The producer accepts a WGS84 rectangle, an explicit JSON array of junction IDs, or `--all`. The area selector only covers the supplied graph. Other regions require their own graph, applicable authority, land, imagery and road adapters.

```sh
python -m pip install -r pipeline/assets/requirements-la.txt
python -B pipeline/assets/paint_produce.py "$RUN/intersections/intersections.json" "$PRIVATE" \
  --cache "$CACHE" --run "$RUN" --bbox "$WEST" "$SOUTH" "$EAST" "$NORTH" \
  --as-of "$AS_OF" --earliest "$FIRST_STREET_DATE" --fetch --ground
python -B pipeline/assets/paint_plates.py "$RUN/intersections/intersections.json" "$PRIVATE" "$PLOTS"
```

A new `--fetch` run collects City of Los Angeles road polygons, public USDA NAIP and USGS 3DEP windows. Optional `--ground` enables the bounded KartaView adapter. Check access, terms and data retention for the intended use. Downloaded street images remain private. Remove `--fetch` to run offline. Supply `--grids` for 2011 datum inputs. The four CONUS NADCON5 grids are needed to transform EPSG 6340 into EPSG 2229. An unresolved datum blocks that scene. An alternative cached control input uses `--controls FILE --controls-sha256 DIGEST` instead of the full source build. Controls bind to the graph hash. Omitting both leaves control unknown.

Repeated requests with the same version reuse each completed scene and recheck both exports. Use a new input directory for changed sources. A changed scene, registration, control, road model, algorithm, environment or evaluation date changes the reconstruction key. The output path is private and content addressed. Read `output/last-run.json` before consuming any batch. Exit 2 signals incomplete work. Verify all failures there and in `output/acquisition.json`. A neighboring scene can succeed. Never treat a missing scene as zero paint.

## Inspect the products

- `output/cache/<revision>/result.json` contains local source dates, transform, road opening intervals, islands, curb returns, line groups, measured transverse polygons, arrow fits, competing movements, sensor evidence, unresolved gaps and review reasons. EPSG 2229 coordinates are US survey feet. North is up. The fixed 801 by 801 window samples at 0.4 ft. Interpolation does not improve the physical sensor resolution.
- `coverage.npz` contains pixel masks for unexplained aerial brightness, unexamined pavement and drawn strokes. The two sensor tests run separately. Positive brightness is a cue rather than a definitive marking. Compare the original sensors, including observed deviations from standard shapes. Areas are sums of scene footprints and may overlap.
- `output/<batch>/` contains DXF with editable polylines and arrow inserts, RFC 7946 GeoJSON with the same IDs, connection comparisons and measured performance. Family names determine CAD layers. Status remains attached as XDATA. File readback checks vertices and attributes, not physical accuracy. No automated movement permission, through-lane count, installed color, legal compliance, clearance or survey certification follows from the fit.
- For a blinded evaluation, pass `--reference` with a separate JSON containing `sources` mapping junction IDs to intensity SHA-256 values, `size` in pixels and `arms` mapping directed leg IDs to `visible_bands` (true, false or null) and optional `visual_center_px` in the square intensity plot. Freeze labels before prediction. Exclude occluded and disputed cases from the binary denominator, and disclose missing and excluded arms separately. A shared physical crossing may serve multiple approach searches. These rates measure leg-level visible repeated groups only.

The crosswalk detector estimates pitch and width from the image. It leaves skipped intervals empty. Candidate details include [Caltrans A24A, A24F and A24G](https://dot.ca.gov/programs/design/2025-ccs-standard-plans-and-standard-specifications/2025-standard-plans-toc), the existing A24A contour library and [City and California references](ENGINEERING.md). Check actual construction era, road authority and observed shape. The sensor checks cannot establish presence today. Receiving-leg availability does not prove a permitted turn. Connections require intervening pavement evidence and accepted ends.

The image path uses normalized laser intensity for geometry and aerial contrast for cross-checking. The [DLR aerial benchmark](https://www.dlr.de/en/eoc/about-us/remote-sensing-technology-institute/photogrammetry-and-image-analysis/public-datasets/dlr-skyscapes) and [RoadMarkingExtraction](https://github.com/YuePanEdward/RoadMarkingExtraction) address different sensors and sampling. No model weights were adopted or benchmark scores transferred. This implementation has no calibrated precision estimate for arrows, lanes, hatching, negative findings or true feature coordinates. Recheck hard cases against independent field measurements before considering any release.

## Ambiguous turns and omissions

Keep a secondary single-turn template only if the shaft and head have separate physical support, the core is fully observed and the glyph does not cross detected stripes. The detector records competing scores and marks such additions ambiguous. An opposing heading remains a conflict. A strong fit takes precedence during duplicate removal. Control conflicts shared at the throat apply to the approach. A disputed lane or glyph affects the relevant arrows only. An ambiguous join retains a hold.

The aerial residual includes bright pavement around unresolved and contradicted shapes. The subset `aerial_tentative_only_ft2` measures bright pixels near those shapes but outside the reconstructed buffer. The corresponding `tentative_only` bitmap is in each coverage file. Subtract that area from `aerial_residual_ft2` to recover cues beyond all candidates. Both measures are screening areas, not counts or proof of omission. All independent field checks remain open.

## Directional evidence and measured lane intervals

The optional private context input combines a hash-bound control snapshot with an attribute-only road graph match. Use a public regional OSM PBF from a named edition. The road extractor requires osmium 4.4.0 only when preparing the extract. Record the unmodified source SHA-256. Check [OpenStreetMap attribution and terms](https://www.openstreetmap.org/copyright) and preserve the stated attribution with the context. Do not publish this development product.

```sh
cd pipeline/assets
python3 paint_control_evidence.py --graph "$GRAPH" --controls "$CONTROLS" --cache "$CACHE" --run "$RUN" --out "$PRIVATE/signal.json"
python3 paint_osm.py "$GRAPH" "$REGIONAL_PBF" "$PRIVATE/roads-context.json" --sha256 "$PBF_SHA" --source "$PUBLIC_EXTRACT_URL"
python3 paint_flow.py "$PRIVATE/signal.json" "$PRIVATE/roads-context.json" "$PRIVATE/network.json"
```

Pass the final printed hash with `--context-sha256`, plus `--context "$PRIVATE/network.json"` and the same `--controls` and `--controls-sha256` to the producer. A changed source needs a new output path. Placements reuse the original head inventory. Corner pairs indicate equipment in a forward sector, never face orientation or a phase. A control at a shared node cannot be assigned to all incoming lanes. A one-way road record can flag a conflicting heading but cannot identify a carriageway across a divided road. The graph uses OpenStreetMap directional conventions for [turn designations](https://wiki.openstreetmap.org/wiki/Key:turn:lanes). A blank slot is not an observed through arrow.

The detector searches original reflectance for grouped unaccounted bars. Separate stop-line searches require a control cue, two-sided contrast and an opening or paired stripe support. New secondary matches are held. The coverage check keeps searching near provisional geometry.

The result for each approach includes paired stripe observations at two-foot stations, track fragments, cross-section counts, competing control records and receiving-leg evidence. The private lane-intervals.geojson contains polygons between observed stripe pairs only. A track can own multiple polygons. A missing station or narrow end breaks the polygon. A turn designation requires the same observed ordering at contiguous stations and applies only to the supported portion. Keep these polygons out of paint layers and issued geometry. Lane track counts do not measure traffic lane counts.

For a second independent reading, freeze the panel order, image hash and bearing before running inference. The input to `paint_compare.py` maps each scene to its intensity SHA-256, arm bearings and two readings per arm in the form [visible repeated bars, distinct limit line, midpoint row]. Use null for obscured readings. Each 320 by 400 pixel panel faces outward, with the junction at (160,400) and a 0.4-foot grid. A station error compares a line midpoint with image readings, never survey control.

```sh
python3 paint_compare.py "$PRIVATE/output" "$PRIVATE/blind.json"
python3 paint_plates.py "$GRAPH" "$PRIVATE" "$PRIVATE/changes.pdf" --grids "$GRIDS" --previous "$EARLIER/output" --heldout "$PRIVATE/blind.json"
```

The comparison pages require identical sensor receipts. A mark highlighted as new is a detector change on the same imagery. Historical observations require separate current evidence.

## Local stripe support and transfer evaluation

The interval exporter splits a provisional track whenever its two observed
boundary identities or aerial evidence change. Each side lists actual stroke
IDs. A segment with different endpoint sources is excluded. The
`paired_ridge` field requires continuous narrow-ridge support on both sides,
including each visible component of a double stripe. The `paired_fit` field
means both source strokes passed the original fit screen. These attributes
can differ. Neither establishes width accuracy, paint color or traffic use.
Aerial intensity is measured at native spacing with a fixed scene registration.
Use `paint_thin.shift_test` for a displacement control. Shifted positions can
hit neighboring paint and are unsuitable for estimating false-positive rates.

Where near curb cuts fail, the producer tests consecutive measured cuts farther
out. Partial masks retain paired sections. Connected texture searches outside
them and interior searches with stripe pairs on multiple arms have separate
`search_only` pixels in coverage.npz. Any candidate touching those pixels
remains unresolved or contradicted and leaves residual checks open.
The summary's search_only_ft2 is included in pavement_ft2, which is the total
screened footprint. Do not use this area as an estimate of paved surface.
An entry in scenes_without_curb_pairs carries no reconstructed curb footprint.
Track and separator hypotheses, unsupported storage lengths and partial tapers
remain private. A rotation retry inside a measured crosswalk pair can retain
coincident repeated bars clipped to the two inside faces. Do not assume the
remaining interior is blank. The code fits existing conditions only.

Freeze input hashes and use readers who have not seen the fit. At 100 ft
outward mark individual longitudinal centers crossing the cut, including
visible separated components and omitting actual dash gaps. A reader file
maps panel IDs to lists of [local x pixel, "clear" or "possible"]. Use null
for an obscured panel. The panel manifest maps ids to ordered arm lists and
keys to per-scene intensity sha256, panel number and ordered bearings.
The scorer keeps missed readable marks when a scene fails. It separates
disputed detections and tests both edges of the delivered intervals.
Four pixels (1.6 ft) and two pixels (0.8 ft) are image comparison gates.
No survey tolerance, general precision, lane-use or release claim follows.

```sh
python3 paint_transect.py "$PRIVATE/output" panels.json reader-a.json reader-b.json
```

For additional paired reference batches pass `--additional` to paint_plates.py.
For a recorded boundary failure pass `--receipts` with a mapping from junction
ID to reason and hashes in intensity, aerial order. Record the prior failed
attempt and compare only identical imagery. All geometry remains private.

## Measured geometry, secondary detections and blind tests

The private producer keeps the raw stripe trace in fit.trace_ft for accepted
fits. DXF stores a signed bulge for an arc. GeoJSON samples that arc. DXF
verification checks geometry and tags and compares both representations.
When width_basis is apparent_raster_width, width_ft is the legacy detector
band. Use physical_width_ft (null) and sensor_band_ft. CAD width is zero.
Changes between versions count a refit of the same trace as retained.

Secondary arrow and limit candidates are flagged and excluded from the
lane, storage, control and movement solvers. Missing support remains open.
A transverse_ridge tests a fixed crossbar axis at native aerial resolution
and two nearby displaced axes. Another crosswalk bar can support a displaced
probe. The controls do not estimate false-positive rates. Local geometric
hypotheses in lane intervals do not establish legal movements. For diagnostic
withheld-cue scoring, use the same exclusions as paint_run.infer.

Broken components carry measured gaps, phase and alternative patterns in
cadence. References and dimensions live in paint_cadence.py. Multiple details
share cycles. No stroke is generated across a gap or assigned a width from a
pattern. A missing dash can double the apparent pitch.

    python3 paint_transect.py OUTPUT META READER_A READER_B --multi
    python3 paint_view_support.py OUTPUT GROUND PREVIEW_CACHE NEW_RECEIPT

The first command scores distinct contacts at 68, 100 and 132 ft and actual
paired intervals. Each reader supplies one record per panel with distance keys
in feet, lists of [pixel, clear or possible] observations or null for each cut,
and bars and limit presence (boolean or null). Read from separate raw-image
panels with 0.4 ft pixels and 160 px half-width. Both readings share a sensor.
Perform any tuning on development samples and reserve image-disjoint sites.
The second command uses pinned source receipts and checksums for historical
KartaView previews. Multiple frames on a drive are correlated. Never promote
a qualitative visual cue to a metric tie, a current condition or an absence.

    python3 paint_endpoints.py BATCH NEW_RECEIPT

This independent pass reloads the two sensors and requires the reconstructed
road and sensor calibration to match the cached run. For a rectangular
transverse candidate it probes both ends along the fitted axis. It reports
only a unique exit on fully visible pavement. Positive offsets indicate that
the sensor response continues beyond the drawn endpoint. A native cell is
a diagnostic scale, never a survey tolerance. Each key is a model-space ID.

## Crosswalk completeness and observed end fits

The production runner now checks individual repeated positions, searches for
whole rows on skewed or saturated approaches and measures actual ends before
review. The local frame derives pitch, direction and skew from observed
neighbors. The detector tests both sides of every proposed bar in the laser
image. Mapped curb rays restrict the search. A measured gap to a curb can be
legitimate. Neither a single periodic fit nor a missing return fills it.

The patterns array in each cached site records slots and curb distances.
The outcomes distinguish missing evidence, interrupted pavement, competing
paint and measured returns. An obstructed interior slot with support from
its neighbors may appear in inferred-slots.geojson. These unconfirmed
rectangles are excluded from pavement-candidates.geojson, the DXF and all
operating decisions. A row found across a gap in municipal coverage keeps
curb_mask_conflict on disputed bars and remains private. Each end revision
retains its previous footprint and ID in skew_refit, bar_endfill or endfill.
Only physically observed, tentative placements enter the candidate drawing.

    python3 paint_bar_score.py OUTPUT META READER_A READER_B

Each file maps a panel key to a list of [x, y, certainty] bar centers in
the unmarked 320 by 400 local panel. Use clear or possible for certainty,
an empty list for a visible panel with no bars and null for unreadable.
The reference consists of one-to-one pairs of clear image readings on the
same source. Check the reader and detector gates, stricter result, extras,
disputes and misses in the output. Full rows match every agreed bar. Exact
rows also have no unaccounted predictions or disputes. Count the outermost
agreed bar at each end separately from the physical stripe tip and curb.
A reused development panel is not an independent test of generalization.

### Crosswalk row alignment

The private producer runs paint_row_fit after pattern recovery and before
the image and pavement checks. Fit a group within one approach in US survey
feet. Use the median undirected stripe axis u and its normal v. The four
corners in the row frame are

    origin + x v + (b + slope x) u
    x = offset + slot * normal_pitch +/- half_width
    b = first_cut or last_cut

This keeps the two ends of a skewed crossing on parallel lines while the
stripes stay parallel to each other. Estimate pitch from observed gaps.
An integer jump preserves a missing station. Each bar has 13 cross
sections comparing both visible edges with the nominal station. Snap small
residuals within 0.35 image cells, with a tighter limit on weak evidence.
Keep measurable departures as local_offset_ft. The pitch in XDATA is nominal.
Use the as-drawn polygons for actual spacing. No new geometry is inserted.

Read the paint against both neighboring gaps in the intensity raster.
Use robust regression on the endpoint transitions with one shared slope.
For a bordered crosswalk constrain the cuts to the inner faces of the
measured borders. Preserve a supported exception to a common end and
retain the old polygon if the proposed change fails checks. Skip groups
that span a curb, and reject invalid or obstructed placements. These are
empirical fit tolerances, not agency dimensions or accuracy guarantees.

The row_fit object retains prior footprint in EPSG:2229, prior ID, local
axis and origin, proposed cut lines, fitted slot and actual normal offset,
evidence and any end exceptions. The prior footprint is provenance only.
The GeoJSON feature geometry is the candidate in WGS84. DXF XDATA gives
the shared fit ID, prior ID, station index, pitch and end exception count.
An unchanged slot or an inferred footprint does not become an observation.
Recompute all independent image screens on the delivered polygons. A joint
fit remains unresolved or contradicted and cannot authorize release.

Optional drafting templates are a separate product.

    python3 paint_row_blocks.py PRIVATE_BATCH NEW_TEMPLATES.dxf

This creates one editable definition per fitted row with at least three
eligible positions. Its single closed Layer 0 polyline has normal width
and skewed ends. All inserts have the same orientation, cut lengths and
normal pitch within that row. Keep observed slot numbers, including jumps.
Exclude individual ends, deviations over one 0.4 ft cell, road conflicts
and overlap with other paint. Do not interpret the template drawing as a
complete inventory. Each insert has the source candidate ID in SDS_MAP
XDATA. The drawing is a replacement option for drafting selected bars.
Never concatenate it with the measured inventory or publish it.
