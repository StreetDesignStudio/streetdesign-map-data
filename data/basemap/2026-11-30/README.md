# LA available-street-basemap web snapshot — 2026-11-30

**Publication status: staged.** The 21 canonical PMTiles archives have been generated and validated locally. This metadata does not claim a completed Pages deployment. Publish the archives and this metadata together. Temporary upload transport parts are not part of this snapshot or the Pages site.

The intended repository directory is `data/basemap/2026-11-30/`. The intended Pages base is `https://drzkid96.github.io/fp-sign-inventory/data/basemap/2026-11-30/`. Each archive keeps the filename listed below. `manifest.json` contains its exact path, planned URL, SHA-256, bytes, source-layer name, zoom range, bounds, and source count.

## Contents and scope

The snapshot contains **19 display themes, 20 logical vector source layers, and 21 physical archives**, totaling **297,361,420 bytes**. All archives are below 65,000,000 bytes. It contains reference basemap geometry. **Signs are deferred in the current scope.** Earlier sign inventories, scans, model evidence, and their historical audit remain preserved separately.

The summed input count is **1,391,830 source rows**. Both driveway roles reference the same **357,842 driveway symbols**, so that sum is not a count of distinct physical assets. The X and side-line layers form one display theme. County centerlines form one logical source layer carried by two archives.

| Archive | Input records | Bytes | Actual zooms |
|---|---:|---:|---|
| `curb_face.pmtiles` | 42,904 | 38,874,781 | 13–17 |
| `back_sidewalk.pmtiles` | 97,827 | 43,279,102 | 14–17 |
| `driveway_x.pmtiles` | 357,842 | 38,569,195 | 15–17 |
| `driveway_sides.pmtiles` | 357,842 | 37,249,809 | 15–17 |
| `ramp_inventory.pmtiles` | 91,759 | 4,809,622 | 13–16 |
| `county_street_centerlines_north.pmtiles` | 170,471 | 62,000,885 | 8–15 |
| `county_street_centerlines_south.pmtiles` | 214,311 | 57,380,882 | 8–15 |
| `pavement_areas.pmtiles` | 154 | 2,662,796 | 11–16 |
| `osm_kerbs.pmtiles` | 1,965 | 808,340 | 13–17 |
| `osm_transport_areas.pmtiles` | 1,672 | 736,530 | 12–16 |
| `pasadena_curb_markings.pmtiles` | 280 | 82,552 | 13–17 |
| `alley_sidewalk_areas.pmtiles` | 14,539 | 2,993,599 | 14–17 |
| `sidewalk_inventory_areas.pmtiles` | 12 | 328,394 | 13–16 |
| `sidewalk_compliance_parcels.pmtiles` | 7,025 | 1,401,324 | 13–16 |
| `block_areas.pmtiles` | 756 | 233,816 | 11–15 |
| `culver_freeway_areas.pmtiles` | 2 | 41,206 | 11–15 |
| `culver_water_areas.pmtiles` | 3 | 9,903 | 9–14 |
| `culver_state_park_areas.pmtiles` | 1 | 2,611 | 9–14 |
| `noaa_lidar_tile_index.pmtiles` | 13,810 | 2,952,073 | 9–13 |
| `noaa_dem_tile_index.pmtiles` | 13,810 | 2,093,825 | 9–13 |
| `coverage_main_grid.pmtiles` | 4,845 | 850,175 | 8–12 |

## Geometry sources and dates

**The curb-face and back-of-sidewalk tiles use the CAD-matched Shapefiles**, not the earlier joined curb/backwalk lines in the GeoPackage. The matched SHP geometry represents accepted CAD curves with a maximum 0.005 US survey foot chord error. Accepted CAD fitting was checked within 0.02 foot of input linework and 3 degrees of tangency. These are processing tolerances, not survey-accuracy statements. Web tiling introduces additional display generalization.

The other 18 logical source layers use their named layers in `LA_COUNTY_AVAILABLE_BASEMAP_EPSG2229_2026-11-30.gpkg`. Source inputs use NAD83 / California zone 5, **EPSG:2229, US survey feet**. The build transforms them to WGS84 longitude/latitude before Tippecanoe produces Web Mercator vector tiles. The manifest records the source input filenames and hashes without machine-specific paths.

| Source family | Date meaning | Coverage or interpretation |
|---|---|---|
| City BOE mapped areas | 2014 LARIAC imagery, digitized in 2017; extracted 2026-11-30 | Detailed curb, sidewalk and driveway coverage is concentrated in the City of Los Angeles. A new download is not a new survey. |
| LA County CAMS centerlines | Agency edit 2026-11-23; extracted 2026-11-30 | Addressing/cartographic lines across the county, not measured road edges or a verified routing network. |
| Culver / West LA areas | Capture date not established; extracted 2026-11-30 | Available mapped pavement, block, freeway, water and state-park areas only. |
| NavigateLA inventory and compliance areas | Retrieved 2026-11-30; observation dates vary | Administrative/source records do not certify ADA compliance. |
| Pasadena curb-color pilot | Retrieved 2026-11-30; capture date unreported | 280 records with partial city coverage. |
| OpenStreetMap | Retrieved 2026-11-30; observation dates vary | Sparse voluntary mapping, retained separately under ODbL. Two invalid source relations remain archived exceptions. |
| NOAA tile indexes | 2015–2016 collection basis; individual tile metadata controls | LiDAR and DEM footprints and URLs, without point-cloud or elevation-raster payloads. |
| Coverage grid | Assessment 2026-11-30 | Source presence in 5,000-foot county-land grid cells, not a completeness percentage. |

The snapshot, extraction, generation and validation dates are separate from source-vintage and agency-edit dates. This collection is **not a complete countywide detailed curb/sidewalk/driveway inventory**, and it is not field verification of present conditions.

## County centerline partition

The north archive contains **170,471** original records, and the south archive contains **214,311**, for **384,782** total. A feature belongs to north when its WGS84 geometry-centroid latitude is at least **34.09°N**, and otherwise to south. The full original record is copied to exactly one input partition. No geometry is cut at that latitude, and both feature IDs and property IDs remain unchanged.

Both archives advertise the vector source-layer name **`county_street_centerlines`**. A map client needs separate source IDs for the two files and should render the same source-layer name from each. Their geographic bounds overlap where full features cross the partition latitude. Their source-record ID sets are disjoint. Load both to display the complete centerline source snapshot.

## Validation and limits

The published metadata records checks of PMTiles v3 headers, SHA-256 and exact file sizes, source counts against the preserved inputs and tile statistics, source-layer names, actual zoom ranges, WGS84 bounds, directory references and tile-entry counts. A maximum-zoom tile was decoded successfully from every selected archive, covering point, line and polygon geometry. The centerline partition union was independently checked against the original feature-ID and property-ID sets, and every partitioned input record was checked byte-for-byte against its original.

These checks validate archive integrity and traceability. They do not establish survey accuracy or complete physical coverage. Tiles simplify, quantize, clip, split, and omit features by zoom. Rendered counts are not authoritative source counts. Use the separate CAD, matched SHP and GIS deliverables for engineering work, retaining their documented geometry roles and limitations.

Additional distinctions remain in `manifest.json`: 35,375 driveway symbols use oriented-box approximations; the ramp inventory includes 12,232 `HASRAMP=No` records; NOAA data are indexes only; and the coverage grid measures source presence rather than physical completeness.

## Rebuilding in the SSS repository

The portable builders are in the [SoCal Super Standards repository](https://github.com/drzkid96/SoCal-Super-Standards/tree/main/pipeline). They require Python with GDAL/OGR bindings and Tippecanoe. They accept explicit input paths and require new output directories. They do not delete or replace earlier outputs.

Run from an SSS checkout, supplying the preserved source inputs:

```bash
python3 pipeline/build_basemap_web.py \
  --master "$LA_BASEMAP_MASTER" \
  --curb-shp "$LA_CURB_MATCHED_SHP" \
  --sidewalk-shp "$LA_BACKWALK_MATCHED_SHP" \
  --output basemap-web-new \
  --tippecanoe tippecanoe

python3 pipeline/partition_basemap_web.py \
  --input basemap-web-new/county_street_centerlines.geojsonl.gz \
  --output basemap-web-centerline-parts-new \
  --source-layer county_street_centerlines \
  --split-latitude 34.09 \
  --expected-count 384782 \
  --minzoom 8 --maxzoom 15 \
  --tippecanoe tippecanoe
```

The explicit expected count applies to this dated input snapshot. A later source snapshot requires its own reconciled count and new output directory. Generated files must receive new hashes and validation before publication; different source data, generator versions or output metadata can change bytes.

## Sources and attribution

- [City BOE mapped areas](https://services5.arcgis.com/7nsPwEMP38bSkCjy/arcgis/rest/services/Sidewalks_Mapped_Areas/FeatureServer)
- [LA County CAMS roads](https://services.arcgis.com/RmCCgQtiZLDCtblq/arcgis/rest/services/eGIS_Addressing_ROAD_LINES/FeatureServer/0)
- [Culver City open GIS data](https://www.culvercity.gov/Explore/City-Maps/Open-GIS-Data)
- [NavigateLA](https://navigatela.lacity.org/)
- [Pasadena curb marking pilot](https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services/CurbMarking/FeatureServer/0)
- [OpenStreetMap contributors and ODbL terms](https://www.openstreetmap.org/copyright)
- [NOAA LiDAR source index](https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/laz/geoid18/8651/index.html)
- [NOAA DEM source index](https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/dem/CA_Los_Angeles_DEM_2015_8659/index.html)

Retain publisher attribution and source dates. Agency open-data/public-record labels do not establish a blanket license for unrelated imagery or artwork.
