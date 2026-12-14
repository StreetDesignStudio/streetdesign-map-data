"""Synthetic, offline regressions for the corridor review screen.

Run from the repository root:
python3 -B -m unittest discover -s pipeline/assets -p test_la_corridor_review.py
"""

import gzip
import json
import tempfile
import unittest
from pathlib import Path

import shapely as sh

if __package__:
    from . import la_corridor_review as review
else:
    import la_corridor_review as review


def road(i, coords, name="Sunset Blvd", kind="Minor", elevation="Surface"):
    p = {
        "OBJECTID": i,
        "FullName": name,
        "StName": name.split()[0],
        "StPostType": name.split()[-1],
        "Type": kind,
        "Elevation": elevation,
    }
    return review.feature({"type": "LineString", "coordinates": coords}, p)


def fixture(name="Side St", kind="Minor", elevation="Surface"):
    return {
        1: road(1, [(-150, 0), (0, 0)]),
        2: road(2, [(0, 0), (150, 0)]),
        3: road(3, [(0, 0), (0, 80)], name, kind, elevation),
    }


CITY = sh.box(-200, -200, 200, 200)


def events():
    return review.make_nodes(fixture(), CITY)


class GeometryTests(unittest.TestCase):
    def test_simple_tee_keeps_original_vertex_and_stable_legs(self):
        pt, n, legs = events()[0]
        self.assertEqual((pt.x, pt.y), (0, 0))
        self.assertEqual((n["kind"], n["legs"], n["approaches"], n["status"]), ("junction", 3, 3, "review"))
        self.assertEqual(
            [(p["bearing"], p["length_ft"]) for seg, p in legs], [(0, 80), (90, 100), (270, 100)]
        )
        self.assertEqual(events(), review.make_nodes(dict(reversed(fixture().items())), CITY))
        self.assertEqual(len({p["id"] for seg, p in legs}), 3)

    def test_names_and_types(self):
        self.assertEqual(review.corridor({"StName": "WESTWOOD", "StPostType": "BLVD"}), "Westwood Blvd")
        for p in [{}, {"StName": "WESTWOOD", "StPostType": "Dr"}, {"StName": "sunset", "StPostType": None}]:
            self.assertIsNone(review.corridor(p))

    def test_split_or_gap_alone_does_not_create_junction(self):
        lines = fixture()
        lines[3] = road(3, [(0, 0.001), (0, 100)], "Side St")
        self.assertEqual(review.make_nodes(lines, CITY), [])

    def test_crossing_without_node_is_held(self):
        lines = {1: road(1, [(-150, 0), (150, 0)]), 2: road(2, [(0, -40), (0, 50)], "Side St")}
        _pt, n, _legs = review.make_nodes(lines, CITY)[0]
        self.assertEqual((n["kind"], n["legs"]), ("candidate", 4))
        self.assertIn("endpoint", n["note"])

    def test_shared_point_does_not_resolve_grade_or_access(self):
        for args in [
            ("Freeway A", "Freeway"),
            ("Side St", "Minor", "Bridge"),
            ("Private Dr", "Driveway"),
            ("Alley A", "Alley"),
            ("Glendale Blvd",),
            ("Silver Lake Blvd",),
        ]:
            with self.subTest(args=args):
                self.assertEqual(review.make_nodes(fixture(*args), CITY)[0][1]["kind"], "candidate")

    def test_one_alias_does_not_double_count_leg(self):
        lines = fixture()
        lines[4] = road(4, [(0, 0), (0, 80)], "State Route")
        _pt, n, legs = review.make_nodes(lines, CITY)[0]
        self.assertEqual(n["legs"], 3)
        self.assertEqual(legs[0][1]["source_id"], "3,4")
        self.assertEqual(n["source_id"], "1,2,3,4")

    def test_two_leg_name_change_held(self):
        lines = fixture()
        del lines[2]
        self.assertEqual(review.make_nodes(lines, CITY)[0][1]["kind"], "candidate")

    def test_stops_at_hole_and_excludes_nodes_inside_it(self):
        parcel = sh.box(15, -5, 60, 5)
        area = CITY.difference(parcel)
        legs = review.make_nodes(fixture(), area)[0][2]
        self.assertEqual([g.length for g, p in legs], [80, 15, 100])
        self.assertTrue(all(area.covers(g) for g, p in legs))
        self.assertEqual(review.make_nodes(fixture(), CITY.difference(sh.box(-2, -2, 2, 2))), [])

    def test_precision_only_intersection_stub_removed(self):
        pt = sh.Point(0, 0)
        parts = list(review.cut_legs(sh.LineString([(-0.0000001, 0), (4, 0)]), pt, CITY))
        self.assertEqual([g.length for g in parts], [4])

    def test_same_street_fork_and_near_miss_stay_out_of_crossings(self):
        lines = fixture("Sunset Blvd")
        lines[4] = road(4, [(55, 1), (55, 90)], "Ramp St", "Ramp")
        self.assertEqual(review.make_nodes(lines, CITY), [])
        extras = review.topology_checks(lines, CITY, [])["features"]
        self.assertEqual(
            [(f["properties"]["reason"], f["properties"]["gap_ft"]) for f in extras],
            [("same_name_fork", 0), ("nearby_endpoint", 1.0)],
        )

    def test_output_rounding_cannot_escape_city(self):
        x, y = review.IN(-118.3, 34.05)
        line = sh.LineString([(x - 100, y), (x - 0.0001, y)])
        area = sh.box(x - 150, y - 100, x - 0.0001, y + 100)
        encoded = review.leg_coordinates(line, area)
        projected = sh.LineString([review.IN(*xy) for xy in encoded])
        self.assertTrue(area.covers(projected))
        with self.assertRaisesRegex(ValueError, "Rounded leg"):
            review.leg_coordinates(line, CITY)

    def test_overlapping_or_invalid_centerlines_fail_closed(self):
        for coords in [[(0, 0), (10, 0)], [(0, 0), (0, 0)]]:
            lines = fixture()
            lines[4] = road(4, coords, "Other Ave")
            with self.assertRaises(ValueError):
                review.make_nodes(lines, CITY)


class ScreenTests(unittest.TestCase):
    def test_corner_ties_centers_beyond_leg_and_distant_unassigned(self):
        legs = events()[0][2]
        for xy in [(23, 24), (2, 2), (0, 81), (80, -46), (0, 0), (100, 1)]:
            with self.subTest(xy=xy):
                self.assertIsNone(review.assign(sh.Point(*xy), legs))
        self.assertEqual(review.assign(sh.Point(80, -45), legs), 1)

    def test_control_center_and_fill_not_counted_as_equipment(self):
        nodes = events()
        rows = [
            (sh.Point(0, 15), "controls", "12", "Signal", "agency"),
            (sh.Point(0, 10), "controls", "50", "Stop", "fill"),
        ]
        records = review.screen(nodes, rows)
        _pt, n, legs = nodes[0]
        self.assertEqual((n["signals"], n["controls"], n["fill_controls"], n["blank"]), (0, 2, 1, 3))
        self.assertTrue(all(row[1] is None for row in records["rows"]))
        self.assertEqual(n["status"], "review")
        self.assertTrue(all(p["status"] == "review" for seg, p in legs))

    def test_geometry_controls_bins_and_blank_count(self):
        nodes = events()
        rows = [
            (sh.Point(62, -12), "signs", "a", "mutcd_sign", ""),
            (sh.Point(-75, -12), "hydrants", "b", "fire_hydrant", "gsv_unconfirmed"),
            (sh.Point(23, 23), "signals", "c", "traffic_signal_head", ""),
            (sh.Point(95, -40), "signs", "d", "mutcd_sign", ""),
        ]
        result = review.screen(nodes, rows)
        _pt, n, legs = nodes[0]
        self.assertEqual((n["signs"], n["hydrants"], n["signals"], n["blank"]), (1, 1, 1, 1))
        self.assertEqual([p["blank"] for seg, p in legs], [1, 0, 0])
        self.assertEqual(len(result["rows"]), 3)
        self.assertIsNone(result["rows"][2][1])

    def test_proximity_counts_do_not_inflate_unique_records(self):
        nodes = events() + events()
        result = review.screen(nodes, [(sh.Point(3, 15), "signs", "1", "mutcd_sign", "")])
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(result["unique_records_by_type"], {"mutcd_sign": 1})

    def test_disagreement_excludes_equipment_that_is_not_a_head(self):
        nodes = events()
        control = (sh.Point(1, 1), "controls", "9", "Signal", "agency")
        cabinet = (sh.Point(10, 0), "signals", "11", "traffic_signal_cabinet", "")
        head = (sh.Point(0, 15), "signals", "12", "traffic_signal_head", "")
        thresholds = [([control, cabinet], 1, 0), ([head], 0, 1), ([control, head], 0, 0)]
        for records, negative, unexpected in thresholds:
            rows = review.screen(nodes, records)["rows"]
            checks = review.signal_checks(nodes, rows)["junction"]
            self.assertEqual(len(checks["agency_signal_without_head_record"]), negative)
            self.assertEqual(len(checks["head_record_without_signal_control"]), unexpected)

    def test_empty_screen_preserves_all_legs(self):
        nodes = events()
        review.screen(nodes, [])
        self.assertEqual(nodes[0][1]["blank"], 3)
        self.assertEqual(review.describe(nodes)["Sunset Blvd"]["junction"]["all_blank_nodes"], 1)

    def test_tile_axis_and_half_open_ownership(self):
        for u, v in [(-1, 0), (0, -1), (4096, 1), (1, 4096)]:
            self.assertIsNone(review.unproject(0, 0, u, v, 4096, 16))
        x, y = review.tile_number(-118.3, 34.05, 16)
        nw = review.unproject(x, y, 0, 0, 4096, 16)
        se = review.unproject(x, y, 4095, 4095, 4096, 16)
        self.assertGreater(nw[1], 34.05)
        self.assertLess(nw[0], -118.3)
        self.assertLess(se[1], 34.05)
        self.assertGreater(se[0], -118.3)
        self.assertEqual(review.tile_number(*se, 16), (x, y))


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.path = self.cache / "mains.json"
        (self.cache / "roads").mkdir()
        review.write(self.cache / "meta.json", {"editingInfo": {"dataLastEditDate": 0}})
        review.write(self.cache / "notice.json", {"id": review.CAMS_ITEM.rsplit("/", 1)[-1]})
        self.input = {"crs": {"properties": {"name": "EPSG:2229"}}, "features": list(fixture().values())}

    def test_count_mismatch_or_duplicate_ids_fail(self):
        for count, rows in [(5, self.input["features"]), (2, [self.input["features"][0]] * 2)]:
            review.write(self.cache / "roads/mains.count", {"count": count})
            review.write(self.path, dict(self.input, features=rows))
            with self.assertRaisesRegex(ValueError, "count/ID"):
                review.get_roads(CITY, self.cache, False)

    def test_truncated_wrong_crs_or_missing_land_fail(self):
        for obj in [dict(self.input, exceededTransferLimit=True), dict(self.input, crs={}), self.input]:
            review.write(self.path, obj)
            with self.assertRaises(ValueError):
                review.land_geometry(self.path)

    def test_cams_digest_is_independent_of_file_order_and_detects_drift(self):
        inputs = [self.cache / "meta.json", self.cache / "notice.json"]
        _, expected = review.verify_snapshot(inputs, self.cache, None)
        self.assertEqual(review.verify_snapshot(inputs[::-1], self.cache, expected)[1], expected)
        review.write(inputs[1], {})
        with self.assertRaisesRegex(ValueError, "prior audit"):
            review.verify_snapshot(inputs, self.cache, expected)

    def test_semantic_digest_accepts_reordering_but_byte_digest_does_not(self):
        notice = self.cache / "notice.json"
        files = [notice, self.path]
        metadata = {"id": "item", "tags": ["a", "b"], "categories": ["/A", "/B"]}
        self.input["type"] = "FeatureCollection"
        review.write(self.path, self.input)
        review.write(notice, metadata)
        normalized = review.verify_content(files, self.cache, None)
        raw = review.verify_snapshot(files, self.cache, None)[1]
        metadata["categories"].reverse()
        metadata["tags"].reverse()
        self.input["features"].reverse()
        for obj, path in [(self.input, self.path), (metadata, notice)]:
            path.write_text(json.dumps(obj, indent=4, sort_keys=True) + "\r\n")
        self.assertEqual(review.verify_content(files[::-1], self.cache, normalized), normalized)
        with self.assertRaisesRegex(ValueError, "CAMS cache"):
            review.verify_snapshot(files, self.cache, raw)

    def test_popularity_is_ignored_only_at_top_level_of_item_notice(self):
        notice = self.cache / "notice.json"
        base = {"id": "item", "modified": 123, "properties": {"numViews": 3}}
        review.write(notice, base)
        expected = review.verify_content([notice], self.cache, None)
        raw = review.verify_snapshot([notice], self.cache, None)[1]
        metrics = {"numViews": 30, "lastViewed": 31, "numComments": 7, "numRatings": 2, "avgRating": 4.5}
        self.assertEqual(set(metrics), set(review.ARCGIS_POPULARITY))
        review.write(notice, {**base, **metrics})
        self.assertEqual(review.verify_content([notice], self.cache, expected), expected)
        with self.assertRaisesRegex(ValueError, "CAMS cache"):
            review.verify_snapshot([notice], self.cache, raw)
        for change in [{"properties": {"numViews": 9}}, {"modified": 124}, {"size": 90}]:
            review.write(notice, {**base, **change})
            with self.assertRaisesRegex(ValueError, "CAMS content"):
                review.verify_content([notice], self.cache, expected)
        review.write(self.path, base)
        expected = review.verify_content([self.path], self.cache, None)
        review.write(self.path, {**base, **metrics})
        with self.assertRaisesRegex(ValueError, "CAMS content"):
            review.verify_content([self.path], self.cache, expected)

    def test_semantic_digest_rejects_data_changes(self):
        data = dict(self.input, type="FeatureCollection")
        review.write(self.path, data)
        expected = review.verify_content([self.path], self.cache, None)
        for change in ["alignment", "direction", "name", "object_id", "delete", "crs", "time"]:
            with self.subTest(change=change):
                altered = json.loads(json.dumps(data))
                row = altered["features"][0]
                if change == "alignment":
                    row["geometry"]["coordinates"][0][0] += 0.01
                elif change == "direction":
                    row["geometry"]["coordinates"].reverse()
                elif change == "name":
                    row["properties"]["FullName"] = "Different Blvd"
                elif change == "object_id":
                    row["properties"]["OBJECTID"] = 100
                elif change == "delete":
                    altered["features"].pop()
                elif change == "crs":
                    altered["crs"]["properties"]["name"] = "EPSG:4326"
                else:
                    altered["lastEditDate"] = 123
                review.write(self.path, altered)
                with self.assertRaisesRegex(ValueError, "CAMS content"):
                    review.verify_content([self.path], self.cache, expected)

    def test_semantic_digest_keeps_license_categories_counts_and_files(self):
        notice = self.cache / "notice.json"
        count = self.cache / "roads/mains.count"
        meta = {"licenseInfo": "County terms", "categories": ["A", "B"]}
        review.write(notice, meta)
        review.write(count, {"count": 3})
        inputs = [notice, count]
        expected = review.verify_content(inputs, self.cache, None)
        for contents, size in [
            (dict(meta, licenseInfo="New terms"), 3),
            (dict(meta, categories=["A", "C"]), 3),
            (dict(meta, categories=["B", "B", "A"]), 3),
            (meta, 4),
        ]:
            review.write(count, {"count": size})
            review.write(notice, contents)
            with self.assertRaisesRegex(ValueError, "CAMS content"):
                review.verify_content(inputs, self.cache, expected)
        with self.assertRaisesRegex(ValueError, "CAMS content"):
            review.verify_content([notice], self.cache, expected)

    def test_source_lock_rejects_stale_land(self):
        lock = self.cache / "lock.json"
        review.write(lock, {"geom1.geojson": {"sha256": "other"}})
        review.write(self.path, self.input)
        with self.assertRaisesRegex(ValueError, "differs"):
            review.locked_inputs(self.path, self.path, self.path, lock)

    def test_control_uses_geography_not_city_label(self):
        actual = sh.Point(*review.IN(-118.3, 34.05))
        area = actual.buffer(10)
        props = {"control": "Stop", "source_type": "agency", "city": "Los Angeles"}
        with gzip.open(self.path, "wt") as dest:
            for lat in [34.0502, 34.05]:
                dest.write(
                    json.dumps(review.feature({"type": "Point", "coordinates": [-118.3, lat]}, props))
                    + "\n"
                )
        rows = list(review.controls(self.path, area, [actual]))
        self.assertEqual([row[2] for row in rows], ["2"])


if __name__ == "__main__":
    unittest.main()
