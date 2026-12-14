# Independent curb reference read-back

The private check answers two questions. Did the actual DXF keep the map source identities, quality fields and geometry? How far does the CAD path depart from the decoded map trace? The two answers can differ because a tile contains both a display path and analytical parameters.

## Reproduce

Use the [reference map revision](https://github.com/StreetDesignStudio/streetdesignstudio.github.io/tree/b0d4f3af2deda1e79f03e96025f662926a64f4be) and its `public/data/basemap-layers.json`. Retrieve the pinned `curb_face`, `osm_kerbs` and `curb_recon` PMTiles in the dated folders below the private basemap directory. The checker hashes the complete catalog and archives. The map uses a single **Curb line** layer. Turn on only that layer and select EPSG 2229. Keep the full precision of the selection in degrees.

| Case | West | South | East | North |
|---|---:|---:|---:|---:|
| westwood-ohio | -118.4421 | 34.053 | -118.4393 | 34.0552 |
| la-burbank | -118.33773983341175 | 34.2135316138353 | -118.33493983341174 | 34.2157316138353 |

Retain the original download and read back the corresponding model space DXF with extended data. For the December 14 run the SDS LibreDWG codec read back the DWG and ezdxf independently decoded the DXF. Install ezdxf only in the private environment used for this check, alongside the existing LA dependencies.

```sh
python -m pip install ezdxf==1.4.5
python -B pipeline/assets/engineering_export.py westwood-ohio "$CATALOG" "$BASEMAP" "$OHIO_DXF"
python -B pipeline/assets/engineering_export.py la-burbank "$CATALOG" "$BASEMAP" "$BORDER_DXF"
```

The default `native` mode is for the baseline exporter. Add `--mode polyline` for the revised lightweight polyline writer. This accepts signed two-vertex bulges in source travel order, straight polylines and an exact tile-path alternative. Each alternative replacing a different native primitive appears in `trace_fallbacks`. Compare that list between versions. A changed fallback needs investigation even when the geometry matches one allowed representation. Leave the receipt private.

## What the result proves

- The independent reader projects native map tile coordinates through PROJ. It checks each selected line or clipped fragment, including repeated IDs and original quality tags, against a visible, planar, US survey foot model. Mismatched identities, altered flags, displaced vertices, wrong radii, reversed bulges and missing or duplicate entities fail comparison.
- `reference_parameters` concerns source parameters or an explicitly reported trace fallback. Serialization tolerances are 0.00001 US survey foot per coordinate or radius, 0.000001 degree per angle and 0.000000000001 per bulge. These values test numeric transfer only.
- `map_trace_status` compares the independent tile trace with each CAD path using discrete Hausdorff distance, sampling each circular arc at 1,001 equally spaced angles. A difference can arise from tile simplification or quantization. It calls for checking the two representations and the ground evidence separately. The result characterizes the pinned vector data. It does not measure screen pixels, establish surveying accuracy or prove field conditions.
- The DXF file digest identifies the checked artifact. Keep export and DWG receipts independently. This command neither decodes a DWG directly nor certifies native AutoCAD behavior. It cannot promote an asset, a different layer, an unchecked location or an entire geography.

## December 14 reference run before the writer change

At Westwood and Ohio a local replay of the same five hash-checked map modules produced 21 polylines from ten distinct source identities. All retained their inferred status. Maximum sampled trace difference was below one millionth of a foot.

At the LA/Burbank boundary the hosted desktop and phone downloads produced identical DWG bytes. Read-back yielded 51 entities on one layer from 47 distinct identities, including 18 flagged and ten inferred pieces. All source parameters survived, but the largest sampled CAD-to-map difference was 1.65024 ft on `burbank_int_00090_q1_a0`. A parameter match alone would have hidden this issue. The archived DXF read-back SHA-256 is `1811fa38e044b8180774b4d273c670c521c7dae5b5047e9d7a2e01458ec059bc`. No geometry gained verification or release credit.

## Revised writer

[Site change 119](https://github.com/StreetDesignStudio/streetdesignstudio.github.io/pull/119) keeps the same map sources. Use the revised CAD writer, worker and matching sheet modules together and pass `--mode polyline` on read-back. The revised local comparison kept all 21 Ohio pieces and all 51 border pieces. Six border curves retain analytical bulges and five use the sampled map trace. The maximum sampled discrepancy at the border fell to 0.40885 ft. This measures agreement with the displayed source in model space. Neither the 0.5 ft curve selection criterion nor this result is an accuracy guarantee against field control. These visible reference features include inferred and flagged curbs. They remain ineligible as approved design geometry.
