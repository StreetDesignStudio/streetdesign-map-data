# Lane lines and centre lines, City of Los Angeles arterials and collectors, edition 2026-12-09-lane-lines-r2

Supersedes `2026-12-09-lane-lines-r1` for the map. r1 stays published and is not changed. Like r1, it replaces the `double_yellow` and `lane_line` features of `data/basemap/2026-12-06/pavement_markings.pmtiles`. Every other marking kind is still served from that file.

- 105,216 lines read from the paint on the LARIAC6 2020 aerial: 14,969 double yellow, 12,811 broken yellow, 343 solid yellow and 77,093 lane lines (solid or broken white, field `pattern`).
- Coverage: every arterial and collector centreline with a drawn curb on both sides, end to end (1,513 mi), plus the first 250 ft of every local street leg that meets an arterial or collector.
- Method, fields and review file as in r1 (see its README). Lines carrying a flag are in `review_lane_lines_la.geojson`.
- The drawn curb line is measured against the paint per 6,000 ft cell and corrected before use (handoff H7).
- Local street intersections away from arterials are not in this edition.

Generator: site `pipeline/lane_lines/`.
