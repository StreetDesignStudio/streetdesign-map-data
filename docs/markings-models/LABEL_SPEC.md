# Labeling spec v1 (2026-12-10)

Imagery: LARIAC6 2020 winter RGB unless a label says otherwise. Every label carries `year`. Older years label only hidden areas and never decide existence.

## References

- CA MUTCD 2026 Chapter 3C (crosswalk markings): transverse lines 6 to 24 in, crosswalk at least 6 ft wide, longitudinal bars 12 to 24 in wide, gaps 12 to 60 in and at most 2.5 times the bar width, bar pairs 8 to 12 in each, school crosswalks yellow.
- CA MUTCD 2014 Section 3B.16 (stop lines): 12 to 24 in wide, at least 4 ft in advance of the nearest crosswalk line. The 2026 placement section has not been checked yet.
- SSS base map rules (stop lines and crosswalks section) govern drawing. The agency sheet that SSS links governs over this spec.

## Classes

| Code | Class | Geometry | Notes |
|---|---|---|---|
| XA | crosswalk area | polygon | outer edge of the marking, curb to curb as painted |
| XB | crosswalk bar | rotated rectangle | one per painted bar, including ladder rungs |
| XL | crosswalk edge line | line + width | transverse lines of two-line and ladder crosswalks |
| SB | stop bar | line + width | painted limit line only |
| LL | lane line | line + pattern | phase 3b |
| AR | arrow | polygon + type | phase 3c |
| LG | legend | polygon + text | phase 3c |
| MD | median or island | polygon | raised or painted, flag which |

Colour attribute on every paint label: white or yellow.

## Paint state (on every element, and on each part where it changes)

- `clear`: edges readable along at least 80% of length.
- `worn`: paint present, edges readable along 30 to 80%.
- `hidden`: covered by a car, shadow too dark to read after contrast stretch, or tree. Hidden parts are labeled as `hidden` extent with no geometry guess. An element is labeled only if part of it is seen.
- `partial`: paint ends before the curb or median as painted. Not the same as hidden.
- `ghost`: removed or painted over paint (black-out). Labeled, never counted as paint.

## Rules

1. Paint governs. No label from a template, inventory or rule spacing.
2. A crosswalk exists only if paint is seen in the 2020 image. Bars under cars are `hidden` and are not counted for recall.
3. Readable edge: a bar or line edge whose contrast step is visible over at least 2 ft. Only readable edges enter the 0.5 ft gate.
4. Stop bar: the first transverse painted line on an approach, behind the crosswalk, across approach lanes only. Never across a median, a lane line or opposing lanes.
5. Bike boxes, rail crossings, driveway paint, parking T marks and utility marks are negatives.
6. Shadows are labeled on the paint, not on the shadow edge. When paint cannot be told from a shadow edge, label `hidden`.
7. Stop bars at side-street mouths count, including short, faint or worn lines on concrete aprons and lines at bike-lane ends. A transverse line that ends at the curb return or the centre line is a stop bar, not a lane line.
8. Stop bars follow the paint for their full run, from the centre line or lane edge to the curb, skew included. One painted line hidden in part by a car is one bar.
9. Two parallel transverse lines 6 to 16 ft apart that cross the whole roadway are a two-line crosswalk, also at slip lanes and with yellow paint. A single transverse line across one approach is a stop bar.
10. Edge lines of ladders and two-line crosswalks run their full painted length, through gaps under cars.
11. Not paint: concrete sidewalk bands, cross gutters and joints, light pole arms and shadows, signal mast arms, driveway and parking-lot edge lines.
12. Label region: every element whose centre lies in the region is labeled, including crosswalks cut by the region edge. Scoring counts only elements centred in the region and clips crosswalks to it.
13. Geometry: labelers decide what exists and how it groups. Edges and ends are then set from the paint by `mm/label/refine.py` (half-max of the paint step across and along each element; a side moves only on a clear step, at most 1.5 ft).

## Edge-case images

Seeded from pre-pilot sites s1 to s3 and engineer pins on proof v4 (s1 c0, c4, c5). Each case gets a crop, the label and the rule it tests. Folder: `mm/spec_cases/`.

## Agreement

10% of junctions labeled twice independently. Reported: crosswalk F1 between passes, bar match rate, median edge offset, stop bar offset. Where the passes disagree, the spec rule is rewritten and the junction relabeled.

Frozen LA test v1 (2026-12-10): all 160 chips labeled twice blind. Raw agreement: crosswalk P 83% R 95%, bars 91%, edges within 0.5 ft 61%, stop bar F1 81%. After the paint snap (rule 13): edges 86% (95% measured across the bar). 131 disagreements in 72 chips adjudicated at full resolution (`decisions_adj.json` on branch mm-data, labels_v1a). Rules 7 to 12 come from them. Each labeler against the adjudicated set: first pass crosswalk R 91%, stop F1 84%; second pass crosswalk P 95%, stop F1 96%.

Test extension v1b (2026-12-10): 120 LA junctions from the frozen test blocks, two blind passes under rules 7 to 13. Agreement after the paint snap: crosswalk F1 96%, bars 95%, edges 92%, stop bar F1 89%. 86 disagreements in 44 chips adjudicated (labels_v1b). Frozen LA test = labels_v1a + labels_v1b: 276 scored chips, 489 crosswalks, 3,456 bars, 501 stop bars.
