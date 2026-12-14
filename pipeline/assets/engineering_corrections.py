"""Private measured changes, keyed independently of the existing inventory.

One JSON object per proposal. 'replaces' is null for a new feature. A pending
entry never changes source geometry, resolves a task or approves a transition.
"""
from hashlib import sha256
import re

from PIL import Image
import shapely as sh
from shapely.ops import substring

import marking_review as paint
from placement import NAD, day, digest, geometry, known, number, require

FIELDS = set(('proposal_id task_id fingerprint interpretation_version replaces movement reason '
              'author checker inspected checked method uncertainty_ft crs geometry overhead street').split())
METHODS = ('field_survey', 'controlled_digitization', 'measured_as_built')
ID = re.compile('[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}')
LINES = ('LineString', 'MultiLineString')
AREAS = ('Polygon', 'MultiPolygon')
SHAPES = {
    **dict.fromkeys(('curb', 'red_curb', 'centerline', 'lane_line'), LINES),
    **dict.fromkeys(('driveway', 'ramp', 'arrow', 'legend'), AREAS),
    **dict.fromkeys(('crosswalk', 'limit_line', 'bike_paint', 'bus_paint',
                     'yield_line', 'hatching', 'other_paint'), LINES + AREAS),
}


def location(row, task, graph):
    obj = row['geometry']
    leg, kind = task['leg_id'], task['kind']
    require(row['crs'] == NAD and isinstance(obj, dict) and set(obj) == {'type', 'coordinates'}
            and obj['type'] in SHAPES[kind], 'Wrong correction geometry type or CRS')
    geom = geometry(obj, NAD)
    require(all(not part.is_closed and part.length > 0 for part in sh.get_parts(geom))
            if obj['type'] in LINES else geom.area > 0, 'Degenerate correction')
    arm = graph['arms'][leg]
    node = graph['nodes'][arm['node']]
    require(task['task_id'] == leg + '/' + kind and arm['node'] == task['junction_id']
            and node['kind'] == 'junction' and leg in node['legs'] and len(arm['paths']) == 1,
            'Ambiguous correction approach')
    path = graph['paths'][arm['paths'][0]]
    require(path['ends'].count(leg) == 1 and arm['oldFt'] > 0, 'Missing approach connection')
    trace = path['trace'] if path['ends'][0] == leg else path['trace'][::-1]
    line = sh.LineString([paint.TO_FT(x, y) for x, y, _ in trace])
    require(line.is_simple and line.length > 0, 'Invalid approach path')
    # The search radius is a retrieval screen, never a claim of lane assignment.
    window = substring(line, 0, arm['oldFt']).buffer(paint.RADIUS_FT, cap_style='flat')
    require(window.intersects(geom) and line.buffer(paint.RADIUS_FT).covers(geom),
            'Correction outside approach or path envelope')
    return not window.covers(geom)


def pixels(path):
    """A renamed or metadata-edited copy cannot serve as a second view."""
    with Image.open(path) as img:
        return img.size, sha256(img.convert('RGB').tobytes()).digest()


def assess(rows, tasks, graph, root, earliest, as_of):
    """Return redacted pending proposals. Reject the batch on any invalid input."""
    if not rows:
        return {}
    require(root and root.is_dir() and earliest and earliest <= as_of, 'Missing correction evidence')
    queue = {task['task_id']: task for task in tasks}
    require(len(queue) == len(tasks), 'Ambiguous correction queue')
    paint.checked_image.cache_clear()
    result = {}
    for row in rows:
        require(isinstance(row, dict) and set(row) == FIELDS, 'Invalid correction schema')
        key = row['proposal_id']
        require(isinstance(key, str) and ID.fullmatch(key) and key.strip('0-')
                and key not in result, 'Invalid or repeated proposal ID')
        task = queue.get(row['task_id']) if isinstance(row['task_id'], str) else None
        require(task and row['fingerprint'] == task['fingerprint'] and row['interpretation_version']
                and row['interpretation_version'] == task.get('interpretation', {}).get('version'),
                'Missing or stale correction target')
        old = row['replaces']
        require(old is None or old in task['records'], 'Unknown replacement record')
        require(all(known(row[k]) and paint.filled(row[k]) for k in ('movement','reason','author','checker'))
                and ' '.join(row['author'].casefold().split()) != ' '.join(row['checker'].casefold().split()),
                'Correction basis or independent check missing')
        require(row['method'] in METHODS and number(row['uncertainty_ft']) and row['uncertainty_ft'] > 0,
                'Missing measurement method or uncertainty')
        inspected = day(row['inspected'])
        require(earliest <= inspected <= day(row['checked']) <= as_of, 'Invalid correction dates')
        captures = {}
        for view in ('overhead', 'street'):
            require(paint.capture_ok(row[view], view, root, earliest, inspected), 'Invalid correction capture')
            captures[view] = row[view]['sha256']
        require(len(set(captures.values())) == 2 and
                len({pixels(root / row[v]['file']) for v in captures}) == 2, 'Repeated capture')
        overrun = location(row, task, graph)
        result[key] = dict(task_id=task['task_id'], version=digest(row), status='pending', complete=False,
                           geometry_sha256=digest([NAD, row['geometry']]), capture_sha256=captures,
                           replacement_sha256=digest(old) if old is not None else None,
                           provenance_sha256=digest({k:v for k,v in row.items() if k != 'geometry'}),
                           transition_check_required=overrun)
    return result
