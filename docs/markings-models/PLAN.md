# Pavement marking models: plan v1 (2026-12-10)

Goal: models that detect and vectorize pavement markings from LA County orthoimagery, gated by fixed scores, then a gated rebuild of the map layers. Crosswalks and stop bars first, then lane lines, arrows, legends.

## Inventory (Phase 0)

| Item | Finding |
|---|---|
| Newest public ortho | LARIAC6 2020 winter RGB, ImageServer, 0.098 m native (about 0.32 ft), z21 tiles used at 0.2 ft. County license: public use with attribution. |
| Older ortho | LARIAC4 2014 (4 in), 2013 and 2012 (Eagle Aerial), LARIAC3 2011, LARIAC2 2008, LARIAC1 2006, EMERGE 2002. Cached tiles to z21 (0.15 m) or z24. |
| Newer ortho | LARIAC7 2023 exists but only land cover, tree canopy and albedo products are public. No public RGB. 2025 not found. |
| Burbank, Pasadena | Covered by the same county services. City GIS servers blocked (Burbank 403, Pasadena DNS from runner). |
| Reader code | site/xwcity (xwcity.py, xwmap.py, xwsam.py, xwrun.py), frozen as baseline B0. No further patches. |
| Hand reads and proofs | s1 curb reads (60 crops, 37 readable), s1-s3 crosswalk proofs v1-v5, engineer pins on v4. These seed the regression set. |
| Live map | Editions through 2026-12-09-lane-lines-r3, burpas-r5, redcurb-r2, lane-arrows-r1. r4 PRs held, unmerged. About 13,744 arrows held. |
| Curb frame | Map curb_face (BOE), 3.9 ft E / 2.7 ft S of the 2020 aerial, solved per site. No median or island curbs. Medians come from the model (median class) and OSM. |
| Pretrained | SAM ViT-B (Apache-2.0), Tile2Net (BSD-3, crosswalk area only), GeoSAM (code only), timm and torchvision ImageNet encoders (BSD/Apache), segmentation_models_pytorch (MIT), MMRotate (Apache-2.0). Excluded: NVIDIA SegFormer weights (non-commercial), Ultralytics YOLO (AGPL, kept only if no Apache OBB works). |
| Compute | Cloud shell 4 CPU 15 GB no GPU. GitHub runner 4 CPU, 6 h jobs, county imagery reachable. Kaggle free GPU needs a user account and key (one action, only if CPU training misses the timeline). |

## Targets (frozen; tighten only)

| Gate | Value |
|---|---|
| Crosswalk detection | precision >= 98%, recall >= 95% above the held threshold |
| Bars | >= 95% of painted bars matched |
| Edges | >= 90% of readable edges within 0.5 ft |
| Stop bars | line within 1 ft for >= 90%, zero outside approach lanes |
| Transfer | Burbank and Pasadena each within 5 points of LA |
| Citywide audit | within 3 points of test scores |

Test size: at least 400 LA crosswalks and 120 in each held-out city, so a 98% precision has a 95% interval near +/- 1.4 points.

## Data (Phase 1)

- Spec: CA MUTCD 3B.16 stop lines, 3B.18 crosswalks, SSS references. Classes: crosswalk area, crosswalk bar, crosswalk edge line, stop bar, lane line, arrow, legend, median. Paint states: clear, worn, hidden (car, shadow, tree), partial. Hidden paint is labeled hidden, never drawn. Imagery year on every label.
- Sample: about 500 junctions, stratified by crosswalk style, skew, median, pavement, shadow, trees, parked cars, wear, street class and city.
- Labels: SAM-assisted masks, every mask checked at full resolution, plus vector truth. 10% labeled twice independently; agreement reported; spec fixed where labels disagree.
- Splits by neighborhood: train about 300, validation about 60, frozen test about 100 LA junctions. Burbank and Pasadena held out (about 40 each). Datasheet with counts per stratum.
- Labeling effort: about 3 min per junction for SAM review plus 5 min for vector truth, about 70 hours of review time in total.

## Models (Phases 2 to 4)

- Baselines on the frozen test: B0 current reader with SAM, SAM zero-shot, Tile2Net, GeoSAM where runnable.
- Segmentation: U-Net and UPerNet or DeepLabV3+ on ImageNet ResNet or ConvNeXt encoders. Dice plus focal and boundary loss, balanced sampling, augmentation (shadows, pasted cars, fading, year colour shift).
- Instances: rotated boxes for bars and stop bars (MMRotate).
- Years: 2020 decides existence. Older years only fill hidden areas.
- Junction frame and vector stage: parametric crosswalk and stop bar templates. Close reads snap to the form, far reads keep the paint and are flagged, no evidence gives nothing. Pull distance reported.
- 3 seeds on final candidates. Reliability per class and stratum (worst stratum reported), ECE and reliability diagrams, robustness, abstention, failure taxonomy with images.

## Release and rebuild (Phases 5 and 6)

Frozen versioned weights, training script, one-command inference, model card, evaluation report, regression suite (test set plus every engineer flag; any drop blocks). Then a citywide run by class with tiers Published, Published-flagged and Held, a stratified audit, and replacement class by class.

## Timeline (CPU only)

| Phase | Estimate |
|---|---|
| 1 Data | 3 to 4 days |
| 2 Baselines | 1 day |
| 3 Models | 4 to 6 days CPU, 2 to 3 with a GPU |
| 4 Reliability | 2 days |
| 5 Release | 1 day |
| 6 Rebuild (crosswalks and stop bars) | 2 days, then per class |

## Risks

- 2020 is the newest public ortho, so paint changed since 2020 will show. Mitigation: year on every output, Street View spot checks in the audit.
- At 0.32 ft native pixels, a 0.5 ft edge gate is near the image limit. Edges are scored only where readable.
- No median curbs in the frame. Mitigation: median class and OSM, flagged where they disagree.
- CPU-only training may be slow. Mitigation: small encoders, 512 px tiles, Kaggle GPU if needed.
- Stop control data is missing, so stop bars are drawn only where painted.
