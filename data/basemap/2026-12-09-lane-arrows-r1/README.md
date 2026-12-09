# Lane arrows, City of Los Angeles, edition 2026-12-09-lane-arrows-r1

Replaces the `mutcd_arrow` features of `data/basemap/2026-12-06/pavement_markings.pmtiles`. Every other marking kind is still served from that file.

- 1,920 arrows drawn: 1,728 left, 186 right, 5 through-right, 1 through-left. Each one was found in the paint on the LARIAC6 2020 aerial and is drawn at the painted position and heading, true size from the CA MUTCD 2026 Figure 3B-21(CA) A24A contour.
- 13,744 street photo detections are held in `review_arrows_la.geojson`, each with a reason. 13,463 of them have no matching paint on the 2020 aerial. This includes nearly every through arrow: at 0.4 ft per pixel a through arrow cannot be told apart from a lane-line dash.
- Fields: `arrow_kind`, `symbol`, `basis` (aerial_paint_match), `confidence` (H at score 0.88 or more, else M), `match_score`, `placement`, `photo_kind`, `kind_changed`, `qa_flags`.
- `qa_flags` marks arrows where a mapped line disagrees with the paint: `map_line_crosses_paint` (798), `centre_line_on_right` (663, mostly two-way left-turn lanes or offset centre lines), `left_arrow_lane_check` (144).

Generator: site `pipeline/lane_arrows/` (`match.py` runs on the GitHub runner; `arrow_apply.py` applies the rules).
