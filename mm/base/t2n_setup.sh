#!/bin/bash
# Tile2Net (BSD-3) network code only, without its geo stack, plus pinned Figshare weights. Usage: bash t2n_setup.sh DIR
set -e; D=${1:-/tmp/t2}; mkdir -p $D/w $D/s/tile2net/raster
[ -d $D/src ] || git clone -q --depth 1 https://github.com/VIDA-NYU/tile2net $D/src
cp -r $D/src/src/tile2net/tileseg $D/s/tile2net/; touch $D/s/tile2net/__init__.py $D/s/tile2net/raster/__init__.py
echo "class Project: pass" > $D/s/tile2net/raster/project.py
printf 'import logging\nlogger = logging.getLogger("t2n")\n' > $D/s/tile2net/logger.py
python3 - $D/s/tile2net/tileseg/network/ocrnet.py <<'P'
import sys; p = sys.argv[1]; s = open(p).read()
s = s.replace("from tile2net.tileseg.utils.misc import fmt_scale", "def fmt_scale(prefix, scale):\n    return f'{prefix}_{str(float(scale)).replace(\".\", \"\")}x'")
open(p, 'w').write(s)
P
[ -f $D/w/satellite_2021.pth ] || curl -sSL -o $D/w/satellite_2021.pth https://ndownloader.figshare.com/files/67765602
[ -f $D/w/hrnet_imnet.pth ] || curl -sSL -o $D/w/hrnet_imnet.pth https://ndownloader.figshare.com/files/67765578
echo "6718e1b06c57cb884dbe93e7d71f446a  $D/w/satellite_2021.pth" | md5sum -c
echo "export PYTHONPATH=$D/s T2N_W=$D/w/satellite_2021.pth T2N_IMNET=$D/w/hrnet_imnet.pth"
