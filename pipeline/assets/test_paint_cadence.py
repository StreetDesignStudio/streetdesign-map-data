"""Post-fit cadence regression checks. No external imagery or fixtures."""
import copy
import json
import unittest

from paint_cadence import classify, totals


def chain(length=7, gaps=(17, 17), component=0, pattern="broken"):
    return [dict(id=f"{component}:{i}", family="longitudinal", arm="A", group="G",
                 component_pattern="broken", pattern=pattern, component=component,
                 role="lane_boundary_candidate", color="white_candidate",
                 stroke_index=i, length_ft=length, gap_to_next_ft=gap,
                 status="reconstructed", thin={"status": "supported", "native_pixel_ft": 1.97})
            for i, gap in enumerate((*gaps, None))]


class Cadence(unittest.TestCase):
    def test_reference_cycles_preserve_measurements(self):
        for length, gap, name in [(7, 17, "ca_8_9_9A"), (12, 36, "ca_11_12_12A"),
                                  (10, 30, "general_broken"), (3, 9, "dotted_lane"),
                                  (2, 4, "dotted_extension")]:
            with self.subTest(name=name):
                rows = chain(length, (gap, gap))
                before = copy.deepcopy(rows)
                answers = classify(reversed(rows))
                self.assertEqual(before, rows)
                self.assertEqual(answers, classify(rows))
                self.assertEqual(answers["0:0"]["pattern_hypothesis"], name)
                self.assertEqual(answers["0:0"]["status"], "supported")
                self.assertEqual(answers["0:1"]["measurements"]["pitch_ft"], length + gap)
                self.assertIsNone(answers["0:2"]["measurements"]["pitch_ft"])
                self.assertTrue(all(not r["release_authorized"] for r in answers.values()))
                self.assertNotIn("width_ft", answers["0:0"])
                json.dumps(answers, allow_nan=False)

    def test_one_gap_unresolved_and_isolated_ignored(self):
        pair = chain(gaps=(17,))
        solid = dict(pair[0], component_pattern="solid", pattern="combination")
        self.assertEqual(classify([solid]), {})
        self.assertEqual(totals(classify(pair))["by_status"], {"unresolved": 1})

    def test_component_identity(self):
        rows = chain(pattern="double") + chain(12, (36, 36), component=1, pattern="double")
        rows.append(dict(rows[0], component=2, pattern="combination", component_pattern="solid"))
        summary = totals(classify(rows).values())
        self.assertEqual(summary["components"], 2)
        self.assertEqual(summary["strokes"], 6)
        self.assertEqual(summary["by_hypothesis"], {"ca_8_9_9A": 1, "ca_11_12_12A": 1})

    def test_harmonic_has_no_invented_stroke(self):
        rows = chain(7, (17, 41.5, 17))
        results = classify(rows)
        self.assertEqual(len(results), 4)
        record = results["0:2"]
        self.assertEqual(record["status"], "tentative")
        self.assertIn("48ft_or_two_24ft_cycles", record["conflicts"])
        self.assertEqual(record["alternatives"][0]["cycles"], [1, 2, 1])
        self.assertEqual(record["alternatives"][0]["gap_residual_ft"], [0, .5, 0])
        self.assertEqual(record["measurements"]["phase_residual_ft"], .5)
        self.assertEqual(record["measurements"]["start_from_first_ft"], 72.5)

    def test_equal_pitch_different_evidence(self):
        for length, expected in [(7, "ca_8_9_9A"), (12, "ca_11_12_12A")]:
            rows = chain(length, (48 - length, 48 - length))
            rows[0]["thin"]["status"] = "indeterminate"
            item = classify(rows)["0:0"]
            self.assertEqual(item["pattern_hypothesis"], expected)
            self.assertIn("48ft_or_two_24ft_cycles", item["conflicts"])
            self.assertEqual(item["status"], "tentative")

    def test_conflicts_and_irregular(self):
        rows = chain()
        rows[0]["color"] = "yellow_candidate"
        self.assertEqual(classify(rows)["0:0"]["status"], "conflicted")
        self.assertEqual(classify(chain(18, (15, 15)))["0:0"]["status"], "nonstandard")
        self.assertEqual(classify(chain(7, (17, 34)))["0:0"]["status"], "unresolved")
        self.assertEqual(classify(rows[1:])["0:1"]["status"], "unresolved")
        with self.assertRaises(ValueError):
            classify(rows + rows)


if __name__ == "__main__":
    unittest.main()
