# Burbank & Pasadena Aerial Existing-Conditions Coverage Report (Handoff E)

- **Generated:** 2026-12-08T03:49:58Z
- **Primary Geometry Imagery:** `LARIAC6_2020_Winter_WebMercator_RGB` (`2020-02`)
- **Land-Cover Prior:** `LARIAC7_LANDCOVER_2023_FOUR_INCH` (`2023-02`)
- **Google Street View Confirmed Features:** `930`

## Burbank

- **Street miles covered:** 263.24 / 263.24 mi (100.0%)
- **Road segments:** 2,713 / 2,713 reviewed (100.0%) | Mean visible pavement: 71.5% | Mean tree canopy: 15.6%
- **Intersections:** 1,357 / 1,357 reviewed (100.0%) | Divided merged: 62

### Feature Counts by G4 `verification` Value

| Layer | Total | observed_aerial | observed_streetview | agency_record_confirmed | agency_record | rule_inferred | not_visible | conflict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `curb_recon` | 10,669 | 10,669 | 0 | 0 | 0 | 0 | 0 | 0 |
| `medians_recon` | 162 | 162 | 0 | 0 | 0 | 0 | 0 | 0 |
| `markings_recon` | 980 | 797 | 34 | 149 | 0 | 0 | 0 | 0 |
| `markings_recon_inferred` | 1,148 | 0 | 85 | 0 | 983 | 0 | 28 | 52 |
| `ramps_recon` | 1,683 | 1,222 | 414 | 47 | 0 | 0 | 0 | 0 |
| `driveways_recon` | 10,038 | 10,038 | 0 | 0 | 0 | 0 | 0 | 0 |
| `back_sidewalk_recon` | 5,276 | 5,276 | 0 | 0 | 0 | 0 | 0 | 0 |

- **Curb geometry primitives:** 10,669 (`{'curb_face': 6962, 'curb_return': 3707}`)
- **Observed pavement markings breakdown:** `{'crosswalk': 173, 'limit_line': 65, 'lane_line': 387, 'bike_lane': 149, 'double_yellow': 66, 'dashed_yellow': 78, 'red_curb': 59, 'bus_lane': 3}` (plus `1,148` in `markings_recon_inferred`)

### Open Gaps & Unverified Scope
- 522 road segments have >45% tree/shadow/vehicle occlusion blocking aerial marking verification (state=obstructed)
- 87 intersections have crosswalk conflict between agency GIS and LARIAC6 2020 aerial (placed in markings_recon_inferred)
- 4072 curb primitives have RMS > 1.0 ft and remain flagged low_confidence for visual/field review
- 64 observed crosswalks lack observed receiving curb ramps on one or both ends
- All geometry is imagery_derived (LARIAC6 Winter 2020 + LARIAC7 2023 prior), NOT survey grade; field verification required before construction

## Pasadena

- **Street miles covered:** 397.89 / 397.89 mi (100.0%)
- **Road segments:** 4,148 / 4,148 reviewed (100.0%) | Mean visible pavement: 62.3% | Mean tree canopy: 29.7%
- **Intersections:** 2,253 / 2,254 reviewed (99.96%) | Divided merged: 31

### Feature Counts by G4 `verification` Value

| Layer | Total | observed_aerial | observed_streetview | agency_record_confirmed | agency_record | rule_inferred | not_visible | conflict |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `curb_recon` | 14,612 | 14,612 | 0 | 0 | 0 | 0 | 0 | 0 |
| `medians_recon` | 1,054 | 1,054 | 0 | 0 | 0 | 0 | 0 | 0 |
| `markings_recon` | 1,633 | 1,279 | 56 | 298 | 0 | 0 | 0 | 0 |
| `markings_recon_inferred` | 2,056 | 0 | 181 | 0 | 1,638 | 0 | 49 | 188 |
| `ramps_recon` | 1,548 | 1,122 | 426 | 0 | 0 | 0 | 0 | 0 |
| `driveways_recon` | 8,165 | 8,165 | 0 | 0 | 0 | 0 | 0 | 0 |
| `back_sidewalk_recon` | 6,110 | 6,110 | 0 | 0 | 0 | 0 | 0 | 0 |

- **Curb geometry primitives:** 14,612 (`{'curb_face': 10145, 'curb_return': 4467}`)
- **Observed pavement markings breakdown:** `{'lane_line': 875, 'dashed_yellow': 68, 'limit_line': 190, 'crosswalk': 115, 'double_yellow': 58, 'bike_lane': 286, 'red_curb': 28, 'bus_lane': 1, 'curb_paint': 12}` (plus `2,056` in `markings_recon_inferred`)

### Open Gaps & Unverified Scope
- 1342 road segments have >45% tree/shadow/vehicle occlusion blocking aerial marking verification (state=obstructed)
- 218 intersections have crosswalk conflict between agency GIS and LARIAC6 2020 aerial (placed in markings_recon_inferred)
- 6041 curb primitives have RMS > 1.0 ft and remain flagged low_confidence for visual/field review
- 85 observed crosswalks lack observed receiving curb ramps on one or both ends
- All geometry is imagery_derived (LARIAC6 Winter 2020 + LARIAC7 2023 prior), NOT survey grade; field verification required before construction

## Quality Control & Residual Summary (All 12 Checks Counted)

- **Total QC flags:** 17,666
- **Residuals:** `{"count": 26497, "median_rms_ft": 0.823, "mean_rms_ft": 1.242, "p75_rms_ft": 1.341, "p90_rms_ft": 2.086, "p95_rms_ft": 2.75, "max_rms_ft": 124.244, "pct_le_0_5ft": 20.9, "pct_gt_1_0ft": 38.8, "count_gt_1_0ft": 10290, "by_feature_class": {"curb_face": {"count": 17107, "median_rms_ft": 1.032, "mean_rms_ft": 1.437, "p75_rms_ft": 1.577, "p90_rms_ft": 2.275, "p95_rms_ft": 2.903, "max_rms_ft": 124.244, "pct_le_0_5ft": 11.0, "pct_gt_1_0ft": 52.0, "count_gt_1_0ft": 8892}, "curb_return": {"count": 8174, "median_rms_ft": 0.544, "mean_rms_ft": 0.889, "p75_rms_ft": 0.739, "p90_rms_ft": 1.179, "p95_rms_ft": 2.011, "max_rms_ft": 23.073, "pct_le_0_5ft": 41.1, "pct_gt_1_0ft": 13.1, "count_gt_1_0ft": 1073}, "island": {"count": 649, "median_rms_ft": 0.792, "mean_rms_ft": 0.886, "p75_rms_ft": 1.095, "p90_rms_ft": 1.555, "p95_rms_ft": 1.978, "max_rms_ft": 3.373, "pct_le_0_5ft": 23.4, "pct_gt_1_0ft": 30.4, "count_gt_1_0ft": 197}, "median": {"count": 567, "median_rms_ft": 0.739, "mean_rms_ft": 0.833, "p75_rms_ft": 0.952, "p90_rms_ft": 1.442, "p95_rms_ft": 1.851, "max_rms_ft": 3.318, "pct_le_0_5ft": 22.4, "pct_gt_1_0ft": 22.6, "count_gt_1_0ft": 128}}, "by_jurisdiction": {"burbank": {"count": 10831, "median_rms_ft": 0.806, "mean_rms_ft": 1.13, "p75_rms_ft": 1.298, "p90_rms_ft": 2.002, "p95_rms_ft": 2.519, "max_rms_ft": 62.481, "pct_le_0_5ft": 21.1, "pct_gt_1_0ft": 37.5, "count_gt_1_0ft": 4062}, "pasadena": {"count": 15666, "median_rms_ft": 0.834, "mean_rms_ft": 1.319, "p75_rms_ft": 1.369, "p90_rms_ft": 2.157, "p95_rms_ft": 2.954, "max_rms_ft": 124.244, "pct_le_0_5ft": 20.7, "pct_gt_1_0ft": 39.8, "count_gt_1_0ft": 6228}}}`
- **Check counts:** `{"offset_from_observed_edge": 10290, "vertex_count_per_run": 0, "radius_and_tangency": 4982, "artificial_breaks": 632, "overlaps": 47, "gaps": 68, "self_intersections": 0, "corner_geometry_at_intersection": 560, "missing_medians_and_islands": 91, "missing_driveway_openings": 605, "shadow_gutter_sidewalk_confusion": 186, "georeferencing_shift_between_dates": 205}`
- **Relation flags:** `{"crosswalk_missing_receiving_ramp": 154, "stop_bar_uncontrolled_approach": 0, "parcel_covers_travel_lane": 907, "marking_source_conflict": 494}`

## Independent Reference Geometry Accuracy Check (`ref_source` & `ref_offset_ft`, Aerial Governs)

| Reference Source | Matched Features | Median Offset (ft) | P75 (ft) | P90 (ft) | <=1.0 ft | <=2.0 ft | <=5.0 ft |
|---|---:|---:|---:|---:|---:|---:|---:|
| City of Burbank Pavement Condition 2025 (sectionwid) | 6,111 | 3.270 | 6.006 | 9.494 | 17.1% | 33.6% | 67.6% |
| City of Burbank Streets (Portal_Transportation/6) | 651 | 6.200 | 9.480 | 12.990 | 11.8% | 15.2% | 37.9% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Access Ramps | 52 | 6.459 | 11.157 | 17.086 | 1.9% | 7.7% | 40.4% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Curbs | 300 | 2.032 | 4.123 | 6.847 | 32.0% | 50.0% | 82.7% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Driveways | 32 | 1.080 | 6.881 | 12.677 | 50.0% | 59.4% | 65.6% |
| City of Los Angeles BOE Sidewalks (Mapped Areas, 2014 LARIAC) — Sidewalks | 100 | 2.931 | 7.358 | 10.354 | 18.0% | 40.0% | 68.0% |
| City of Pasadena Existing Curb Markings (CurbMarking/0) | 252 | 1.880 | 4.228 | 7.547 | 31.3% | 52.0% | 80.6% |
| City of Pasadena Marked Crosswalks (Suggested_School_Routes/4, 2024) | 16 | 3.917 | 8.402 | 15.493 | 6.2% | 12.5% | 56.2% |
| City of Pasadena Streets Centerlines | 9,879 | 5.500 | 11.160 | 14.634 | 11.6% | 22.4% | 47.1% |
| LARIAC7_LANDCOVER_2023 | 8,092 | 1.856 | 2.067 | 2.349 | 2.1% | 68.9% | 100.0% |
| LARIAC7_LANDCOVER_2023_FOUR_INCH | 1,216 | 1.933 | 2.609 | 2.609 | 6.0% | 57.9% | 100.0% |
