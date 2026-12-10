# Datasheet v1 (2026-12-10): sample_v1

600 junctions from 44,182 OSM junction candidates (ODbL) in LA City, Burbank and Pasadena. Imagery LARIAC6 2020 winter RGB, county public services. Pre-selection of 2,500 stratified by city, street class and control (seed 7), image statistics per junction, final stratified pick (seed 11). Splits by 2-mile blocks: LA train, validation and frozen test never share a block. Burbank and Pasadena are held out entirely. 60 junctions (10%) are labeled twice.

| Stratum | Value | train | val | test | held out |
|---|---|---|---|---|---|
| city | Burbank | 0 | 0 | 0 | 60 |
| city | LA | 260 | 60 | 160 | 0 |
| city | Pasadena | 0 | 0 | 0 | 60 |
| class | art | 97 | 19 | 56 | 54 |
| class | col | 79 | 22 | 58 | 44 |
| class | loc | 84 | 19 | 46 | 22 |
| control | none | 80 | 22 | 57 | 51 |
| control | sig | 92 | 24 | 49 | 30 |
| control | stop | 88 | 14 | 54 | 39 |
| crossing tag | marked | 117 | 26 | 71 | 59 |
| crossing tag | unk | 143 | 34 | 89 | 61 |
| shadow | shade | 102 | 27 | 62 | 54 |
| shadow | sun | 158 | 33 | 98 | 66 |
| pavement | asph | 176 | 44 | 108 | 81 |
| pavement | conc | 84 | 16 | 52 | 39 |
| skew | skew | 80 | 12 | 53 | 41 |
| skew | sq | 180 | 48 | 107 | 79 |
| total | | 260 | 60 | 160 | 120 |

Definitions: class art = trunk, primary or secondary; col = tertiary; loc = residential or unclassified. Control sig = OSM traffic_signals within 120 ft, stop = OSM stop sign. Crossing tag marked = any OSM crossing tag of a marked kind within 120 ft. Shadow = share of pixels under luminance 55 above 0.13. Pavement conc = median grey luminance above 130. Skew = OSM leg angle off 90 degrees above 15.
Labels: per labeling spec v1 (rules 1-13). Data branch mm-data. Counts are whole-chip element counts; scoring uses only elements centred in the 200 ft label region.

| Set | Folder | Chips | Crosswalks | Bars | Edge lines | Stop bars | Labeling |
|---|---|---|---|---|---|---|---|
| LA test v1a | labels_v1a | 160 | 170 scored | 1,111 | 121 | 247 | 2 passes, 131 items adjudicated |
| LA test v1b | labels_v1b | 120 | 319 scored | 2,345 | | 254 | 2 passes, 86 items adjudicated |
| LA frozen test (v1a + v1b) | labels_test_v2 | 276 scored | 489 scored | 3,456 | | 501 | colour read from paint |
| LA train | labels_train_v1 | 260 | 289 | 1,853 | 213 | 405 | 1 pass |
| LA val | labels_train_v1 | 60 | 88 | 652 | 52 | 97 | 1 pass |
| Burbank held out | labels_heldout_v1 | 60 | 71 | 433 | 82 | 106 | 2 passes, adjudicated |
| Pasadena held out | labels_heldout_v1 | 60 | 70 | 175 | 140 | 82 | 2 passes, adjudicated |

Labeler agreement after refine.py (pass a vs pass b): LA v1b xw F1 95.6, bars 95.3, edges 91.5, stop F1 88.6. Burbank/Pasadena xw F1 93.9, bars 95.2, edges 92.2, stop F1 88.1. Each pass against the adjudicated truth: crosswalk F1 95 to 98, stop bar F1 93 to 95. This is the ceiling a single labeler reaches and the noise floor of the gates.
Excluded: LA269634530 (missing imagery), LA13446567298 (construction). Hidden paint is recorded as text only, never drawn.
Style mix differs by city: LA mostly continental and ladder; Pasadena mostly two-line box crosswalks and yellow school ladders; Burbank continental, yellow school continentals and two-line.