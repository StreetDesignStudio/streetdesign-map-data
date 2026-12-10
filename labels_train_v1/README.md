# labels_train_v1
Train (260) and val (60) junctions of sample_v1. Single pass, 10 blind labelers (labeler t1), 32 chips each.
Build: finalize_g.py from review/decisions_t1.json, then refine.py v1 (geometry snapped to paint), then paintcolor.py v1 (crosswalk colour read from paint).
Excluded: LA269634530 (missing imagery), LA13446567298 (construction, paint removed).
Counts (whole chip): train 289 crosswalks, 1,853 bars, 213 edge lines, 405 stop bars; val 88 crosswalks, 652 bars, 52 edge lines, 97 stop bars.
