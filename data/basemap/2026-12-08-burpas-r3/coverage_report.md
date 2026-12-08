# Burbank & Pasadena Aerial Existing-Conditions Coverage Report (Handoff E)

- **Generated:** 2026-12-08T19:00:59Z
- **Primary Geometry Imagery:** `LARIAC6_2020_Winter_WebMercator_RGB` (`2020-02`)
- **Land-Cover Prior:** `LARIAC7_LANDCOVER_2023_FOUR_INCH` (`2023-02`)
- **Google Street View Confirmed Features:** `0`

## Burbank

- **Street miles covered:** 263.24 / 263.24 mi (100.0%)
- **Road segments:** 2,713 / 2,713 reviewed (100.0%) | Mean visible pavement: 70.7% | Mean tree canopy: 16.1%
- **Intersections:** 1,357 / 1,357 reviewed (100.0%) | Divided merged: 62

### Feature Counts by G4 `verification` Value

| Layer | Total | observed_aerial | observed_streetview | agency_record_confirmed | agency_record | rule_inferred | not_visible | conflict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `curb_recon` | 11,078 | 11,078 | 0 | 0 | 0 | 0 | 0 | 0 |
| `medians_recon` | 71 | 71 | 0 | 0 | 0 | 0 | 0 | 0 |
| `markings_recon` | 4,386 | 4,304 | 0 | 82 | 0 | 0 | 0 | 0 |
| `markings_recon_inferred` | 1,247 | 633 | 0 | 0 | 340 | 0 | 274 | 0 |
| `ramps_recon` | 2,618 | 2,567 | 0 | 51 | 0 | 0 | 0 | 0 |
| `driveways_recon` | 4,285 | 4,285 | 0 | 0 | 0 | 0 | 0 | 0 |
| `back_sidewalk_recon` | 4,594 | 4,594 | 0 | 0 | 0 | 0 | 0 | 0 |

- **Curb geometry primitives:** 11,078 (`{'curb_face': 7452, 'curb_return': 3626}`)
- **Observed pavement markings breakdown:** `{'crosswalk': 372, 'limit_line': 139, 'lane_line': 2363, 'double_yellow': 668, 'dashed_yellow': 5, 'bike_lane': 82, 'red_curb': 493, 'pavement_legend': 48, 'mutcd_arrow': 216}` (plus `1,247` in `markings_recon_inferred`)

### Open Gaps & Unverified Scope
- 440 road segments have >45% tree/shadow/vehicle occlusion blocking aerial marking verification (state=obstructed)
- 5034 curb primitives have RMS > 1.0 ft and remain flagged low_confidence for visual/field review
- 128 observed crosswalks lack observed receiving curb ramps on one or both ends
- All geometry is imagery_derived (LARIAC6 Winter 2020 + LARIAC7 2023 prior), NOT survey grade; field verification required before construction

## Pasadena

- **Street miles covered:** 397.89 / 397.89 mi (100.0%)
- **Road segments:** 4,148 / 4,148 reviewed (100.0%) | Mean visible pavement: 62.6% | Mean tree canopy: 29.2%
- **Intersections:** 2,253 / 2,254 reviewed (99.96%) | Divided merged: 31

### Feature Counts by G4 `verification` Value

| Layer | Total | observed_aerial | observed_streetview | agency_record_confirmed | agency_record | rule_inferred | not_visible | conflict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `curb_recon` | 16,861 | 16,861 | 0 | 0 | 0 | 0 | 0 | 0 |
| `medians_recon` | 588 | 588 | 0 | 0 | 0 | 0 | 0 | 0 |
| `markings_recon` | 4,375 | 3,977 | 0 | 398 | 0 | 0 | 0 | 0 |
| `markings_recon_inferred` | 2,071 | 584 | 0 | 79 | 574 | 0 | 367 | 467 |
| `ramps_recon` | 3,083 | 3,083 | 0 | 0 | 0 | 0 | 0 | 0 |
| `driveways_recon` | 3,313 | 3,313 | 0 | 0 | 0 | 0 | 0 | 0 |
| `back_sidewalk_recon` | 5,258 | 5,258 | 0 | 0 | 0 | 0 | 0 | 0 |

- **Curb geometry primitives:** 16,861 (`{'curb_face': 11447, 'curb_return': 5414}`)
- **Observed pavement markings breakdown:** `{'crosswalk': 482, 'limit_line': 182, 'double_yellow': 755, 'lane_line': 2361, 'bike_lane': 191, 'dashed_yellow': 25, 'red_curb': 207, 'curb_paint': 47, 'pavement_legend': 48, 'mutcd_arrow': 77}` (plus `2,071` in `markings_recon_inferred`)

### Open Gaps & Unverified Scope
- 1270 road segments have >45% tree/shadow/vehicle occlusion blocking aerial marking verification (state=obstructed)
- 216 intersections have crosswalk conflict between agency GIS and LARIAC6 2020 aerial (placed in markings_recon_inferred)
- 7664 curb primitives have RMS > 1.0 ft and remain flagged low_confidence for visual/field review
- 195 observed crosswalks lack observed receiving curb ramps on one or both ends
- All geometry is imagery_derived (LARIAC6 Winter 2020 + LARIAC7 2023 prior), NOT survey grade; field verification required before construction

## Quality Control & Residual Summary (All 12 Checks Counted)

- **Total QC flags:** 20,198
- **Residuals:** `{"count": 28598, "median_rms_ft": 0.877, "mean_rms_ft": 1.331, "p75_rms_ft": 1.568, "p90_rms_ft": 2.393, "p95_rms_ft": 3.011, "max_rms_ft": 179.675, "pct_le_0_5ft": 25.3, "pct_gt_1_0ft": 43.9, "count_gt_1_0ft": 12565, "by_feature_class": {"curb_face": {"count": 18899, "median_rms_ft": 1.174, "mean_rms_ft": 1.613, "p75_rms_ft": 1.853, "p90_rms_ft": 2.587, "p95_rms_ft": 3.153, "max_rms_ft": 179.675, "pct_le_0_5ft": 11.9, "pct_gt_1_0ft": 59.2, "count_gt_1_0ft": 11185}, "curb_return": {"count": 9040, "median_rms_ft": 0.478, "mean_rms_ft": 0.779, "p75_rms_ft": 0.709, "p90_rms_ft": 1.282, "p95_rms_ft": 2.272, "max_rms_ft": 25.062, "pct_le_0_5ft": 53.5, "pct_gt_1_0ft": 13.7, "count_gt_1_0ft": 1238}, "island": {"count": 189, "median_rms_ft": 0.734, "mean_rms_ft": 0.816, "p75_rms_ft": 0.949, "p90_rms_ft": 1.421, "p95_rms_ft": 1.715, "max_rms_ft": 2.576, "pct_le_0_5ft": 24.3, "pct_gt_1_0ft": 21.7, "count_gt_1_0ft": 41}, "median": {"count": 470, "median_rms_ft": 0.726, "mean_rms_ft": 0.806, "p75_rms_ft": 0.932, "p90_rms_ft": 1.386, "p95_rms_ft": 1.655, "max_rms_ft": 2.745, "pct_le_0_5ft": 22.6, "pct_gt_1_0ft": 21.5, "count_gt_1_0ft": 101}}, "by_jurisdiction": {"burbank": {"count": 11149, "median_rms_ft": 0.89, "mean_rms_ft": 1.253, "p75_rms_ft": 1.527, "p90_rms_ft": 2.287, "p95_rms_ft": 2.806, "max_rms_ft": 170.328, "pct_le_0_5ft": 23.1, "pct_gt_1_0ft": 44.2, "count_gt_1_0ft": 4933}, "pasadena": {"count": 17449, "median_rms_ft": 0.868, "mean_rms_ft": 1.38, "p75_rms_ft": 1.596, "p90_rms_ft": 2.467, "p95_rms_ft": 3.195, "max_rms_ft": 179.675, "pct_le_0_5ft": 26.7, "pct_gt_1_0ft": 43.7, "count_gt_1_0ft": 7632}}}`
- **Check counts:** `{"offset_from_observed_edge": 12565, "vertex_count_per_run": 0, "radius_and_tangency": 4122, "artificial_breaks": 1043, "overlaps": 134, "gaps": 46, "self_intersections": 0, "corner_geometry_at_intersection": 380, "missing_medians_and_islands": 93, "missing_driveway_openings": 1469, "shadow_gutter_sidewalk_confusion": 141, "georeferencing_shift_between_dates": 205}`
- **Relation flags:** `{"crosswalk_missing_receiving_ramp": 326, "stop_bar_uncontrolled_approach": 0, "parcel_covers_travel_lane": 960, "marking_source_conflict": 467}`

## Independent Reference Geometry Accuracy Check (`ref_source` & `ref_offset_ft`, Aerial Governs)

| Reference Source | Matched Features | Median Offset (ft) | P75 (ft) | P90 (ft) | <=1.0 ft | <=2.0 ft | <=5.0 ft |
|---|---:|---:|---:|---:|---:|---:|---:|
| City of Burbank Pavement Condition 2025 (sectionwid) | 6,940 | 3.306 | 5.988 | 9.488 | 16.9% | 32.6% | 67.7% |
| City of Burbank Streets (Portal_Transportation/6) | 729 | 5.800 | 10.000 | 15.214 | 9.5% | 16.7% | 42.8% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Access Ramps | 51 | 6.510 | 10.309 | 15.088 | 3.9% | 11.8% | 43.1% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Curbs | 319 | 1.930 | 4.255 | 7.878 | 37.0% | 50.5% | 78.7% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Driveways | 13 | 0.342 | 5.846 | 9.893 | 61.5% | 69.2% | 69.2% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Sidewalks | 67 | 2.144 | 3.174 | 5.208 | 17.9% | 44.8% | 86.6% |
| City of Pasadena Existing Curb Markings (CurbMarking/0) | 346 | 2.365 | 4.545 | 7.681 | 24.6% | 44.8% | 79.5% |
| City of Pasadena Marked Crosswalks (Suggested_School_Routes/4, 2024) | 115 | 16.002 | 20.172 | 24.132 | 2.6% | 3.5% | 8.7% |
| City of Pasadena Streets Centerlines | 11,557 | 6.260 | 11.490 | 15.644 | 10.3% | 20.3% | 43.1% |
| LARIAC7_LANDCOVER_2023 | 8,102 | 1.856 | 2.067 | 2.349 | 2.0% | 68.8% | 100.0% |
| LARIAC7_LANDCOVER_2023_FOUR_INCH | 659 | 1.827 | 2.609 | 2.609 | 9.0% | 60.7% | 100.0% |
