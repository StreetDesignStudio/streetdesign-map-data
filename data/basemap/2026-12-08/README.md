# data/basemap/2026-12-08

`red_curbs_la_20261206-boe-curb.pmtiles` is the red curb file as first published on 2026-12-06
(259,254 segments on the LA BOE curb face, 11,011,713 bytes,
sha256 bd656d621b5a21a86c26f8020ffe5625c5da28dfbb23d8cdc138a25b54c228dd).

It was replaced in place at `data/basemap/2026-12-06/red_curbs_la.pmtiles` by commit 5b2c09a5
(2026-12-07, corridor spine rebuild), which dropped the layer to 149,709 segments. On a 70 tile
sample the cited red curb length fell 27 percent. This copy restores the earlier coverage for the map
until the generator reaches the same coverage again. The rebuilt file is left untouched.

Rule: published files are never replaced in place. A rebuild goes to a new dated folder and the
manifest is repointed after the new file passes the coverage comparison against the file it replaces.
