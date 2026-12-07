# Independent validation

Checks written by the orchestrator, separate from the pipelines that build the layers. They read only published
PMTiles (gh-pages) and public LA County LARIAC6 imagery, and never import pipeline code.

- `sds_validate.py`: geometry, topology, provenance, cross-layer relationships, coverage (V-G, V-T, V-P, V-R, V-C).
- `aerial_check.py`: curb offset from the image edge, visibility of published markings, overlay crops (V-A).
- `layers.*.json`: which published files to test. `sites.*.json`: named intersections always included.

Run: push to `orch/validate` or dispatch the "Independent validation" workflow. Results go to branch
`data/orch-validate-results`. No check is excluded from totals. A pipeline may not edit these files.
