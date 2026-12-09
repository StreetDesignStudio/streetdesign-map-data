# Lane lines and centre lines, City of Los Angeles arterials and collectors, edition 2026-12-09-lane-lines-r1

Replaces the `double_yellow` and `lane_line` features of `data/basemap/2026-12-06/pavement_markings.pmtiles`. Every other marking kind is still served from that file. The replaced lines were a template (one white line each side of a centre line placed between the curbs), not paint.

- 82,173 lines read from the paint on the LARIAC6 2020 aerial: 11,235 double yellow, 7,784 broken yellow, 285 solid yellow and 62,869 lane lines (solid or broken white, field `pattern`).
- Coverage: the first 250 ft of every arterial and collector leg at an intersection where two classified streets meet. Local streets carry no lane paint and are not drawn.
- Each street is read in 40 ft windows across the roadway. A line must repeat window to window within 1 ft and keep one colour. Broken lines must show a dash rhythm of 25 to 60 ft. Lines stop at crosswalks and where the drawn curb ends, and nothing is kept more than 4 ft inside a parcel.
- The drawn curb line sits 0 to 4 ft off the aerial depending on the area. It is measured against the paint per 6,000 ft cell and corrected before use (handoff H7).
- Fields: `pattern`, `basis` (aerial_paint_read), `source`, `confidence` (H or M), `window_share`, `yellow_share`, `windows`, `qa_flags` (`colour_from_position`, `lane_width`).
- Lines carrying a flag are also in `review_lane_lines_la.geojson`.

Generator: site `pipeline/lane_lines/`. The read runs on the GitHub runner (`stripes2.py`), the tracker runs locally.
