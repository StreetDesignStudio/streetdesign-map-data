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

## Edge-case images

Seeded from pre-pilot sites s1 to s3 and engineer pins on proof v4 (s1 c0, c4, c5). Each case gets a crop, the label and the rule it tests. Folder: `mm/spec_cases/`.

## Agreement

10% of junctions labeled twice independently. Reported: crosswalk F1 between passes, bar match rate, median edge offset, stop bar offset. Where the passes disagree, the spec rule is rewritten and the junction relabeled.
