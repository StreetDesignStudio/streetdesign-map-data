# data/basemap/2026-12-08-redcurb-r1

Red curb on the curb line. Every red curb segment in this folder is cut from the curb line the map draws, so the red sits on the curb instead of beside it.

| File | What it is |
|---|---|
| `red_curbs_la_curbline.pmtiles` | City of Los Angeles red curb (layer `red_curb`). Kinds: `red_curb_cited` (LADOT records, basis `agency_record`), `red_curb_hydrant` and `red_curb_bus` (basis `estimated`, from a rule, not paint). |
| `red_curbs_la_review.pmtiles` | Records with no curb line within 15 ft (32 mi of cited red curb). Not drawn. |
| `pasadena_curb_markings_curbline.pmtiles` | City of Pasadena curb marking pilot on the Pasadena curb line, field `curb_color`. |
| `manifest.json` | Inputs, method, counts and QA results. |

Coverage check against `2026-12-08/red_curbs_la_20261206-boe-curb.pmtiles` (70 tile sample and citywide): no kind drops. Nothing earlier is replaced; the 2026-12-06 and 2026-12-08 files stay as they are.

Generator: `pipeline/asset_inventory/red_curb_curb_line.py` in `StreetDesignStudio/streetdesignstudio.github.io`. Rerun it whenever the curb line changes.
