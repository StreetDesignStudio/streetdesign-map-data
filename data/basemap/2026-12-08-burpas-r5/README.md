# data/basemap/2026-12-08-burpas-r5

Burbank and Pasadena base map, round 4. Same layers and schema as `2026-12-08-burpas-r3`, with these changes:

- Downtown Burbank corridors: the drawn CAD base map (X-3714) replaces the aerial reads. Curb with returns as true arcs, back of sidewalk, driveways, curb ramps, striping, crosswalks, stop bars, arrows, legends and bike symbols (true-size block outlines), red curb. All carry `basis = cad_basemap`, `confidence = H`. The CAD was registered to the LARIAC6 2020 aerial by +3.3 ft east and +1.7 ft north (EPSG:2229) and checked at both corridor ends.
- Red curb and curb paint (CAD and aerial reads, both cities) sit 0.75 ft into the sidewalk from the curb line (`offset_ft`, `position`). Pieces with no curb line within 15 ft are held in `review_recon.pmtiles`.
- `assets_recon.pmtiles`: layer `physical_assets` (Burbank CAD signals, hydrants, street lights, utility poles; City of Pasadena signal records, 2019) and layer `signal_arms` (CAD mast arms, drawn at block length).
- `review_recon.pmtiles` (not drawn): aerial-read arrows and legends whose lane position is not verified, red curb with no curb line in reach, CAD sign posts with no sign code.

| File | Layer(s) |
|---|---|
| `curb_recon.pmtiles` | `curb_recon` |
| `medians_recon.pmtiles` | `medians_recon` |
| `markings_recon.pmtiles` | `markings_recon` (adds kinds `solid_yellow`, `pavement_symbol`) |
| `ramps_recon.pmtiles` | `ramps_recon` |
| `driveways_recon.pmtiles` | `driveways_recon` |
| `back_sidewalk_recon.pmtiles` | `back_sidewalk_recon` |
| `assets_recon.pmtiles` | `physical_assets`, `signal_arms` |
| `review_recon.pmtiles` | `markings_recon_review`, `red_curb_review`, `sign_posts_unread` |

Coverage against r3 by kind is in `build_report.json` and the PR. Nothing earlier is replaced.

Generator: `pipeline/curb_recon/cad_merge_r4.py` in `StreetDesignStudio/streetdesignstudio.github.io`.

## r5 fix

r4 drew 42 CAD curb returns the long way round (270 degree loops). r5 draws the short arc held in the CAD. Burbank curb return length -2.3%; all other kinds unchanged.
