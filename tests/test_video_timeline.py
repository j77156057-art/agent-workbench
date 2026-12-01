import unittest

from agent_runtime.video_timeline import (
    build_timeline,
    evaluate_expectations,
    parse_observation,
    render_timeline,
)


def _obs(state, event=None, confidence=0.9):
    return {"state": state, "event": event, "confidence": confidence,
            "evidence": state + " visible"}


class VideoTimelineTests(unittest.TestCase):
    def test_valid_timeline_counts_state_transitions(self):
        timeline = build_timeline([
            _obs("menu", "start"),
            _obs("menu", "start"),
            _obs("playing", "jump"),
        ], [0.0, 1.0, 2.0], duration=3.0)
        self.assertEqual(timeline["status"], "passed")
        self.assertEqual(timeline["event_count"], 2)
        self.assertEqual([row["event"] for row in timeline["events"]], ["start", "jump"])
        self.assertIn("2.000s", render_timeline(timeline))

    def test_same_event_after_null_frame_is_counted_again(self):
        timeline = build_timeline([_obs("menu", "open"), _obs("menu"), _obs("menu", "open")],
                                  [0.0, 1.0, 2.0], duration=3.0)
        self.assertEqual(timeline["event_count"], 2)
        self.assertEqual([row["timestamp"] for row in timeline["events"]], [0.0, 2.0])

    def test_missing_frame_is_inconclusive(self):
        timeline = build_timeline([_obs("menu"), None, _obs("playing")],
                                  [0.0, 1.0, 2.0], duration=3.0)
        self.assertEqual(timeline["status"], "inconclusive")
        self.assertFalse(timeline["passed"])
        self.assertFalse(timeline["checks"]["all_frames_observed"])

    def test_tail_gap_and_input_order_are_checked(self):
        tail = build_timeline([_obs("menu"), _obs("playing")],
                              [0.0, 1.0], duration=10.0)
        self.assertFalse(tail["checks"]["end_covered"])
        gap = build_timeline([_obs("menu"), _obs("playing")],
                             [0.0, 9.0], duration=10.0, max_gap_s=5.0)
        self.assertFalse(gap["checks"]["max_gap_within_contract"])
        order = build_timeline([_obs("menu"), _obs("playing")],
                               [2.0, 0.0], duration=3.0)
        self.assertFalse(order["checks"]["timestamps_ordered"])

    def test_expectations_check_count_and_order(self):
        timeline = build_timeline([_obs("menu", "start"), _obs("playing", "jump")],
                                  [0.0, 2.0], duration=3.0)
        good = evaluate_expectations(timeline, expected_count=2,
                                     expected_order=["start", "jump"])
        self.assertTrue(good["passed"])
        bad = evaluate_expectations(timeline, expected_count=3,
                                    expected_order=["jump", "start"])
        self.assertFalse(bad["passed"])
        self.assertFalse(bad["checks"]["expected_event_count"])
        self.assertFalse(bad["checks"]["expected_event_order"])

    def test_parser_rejects_boolean_confidence_and_missing_evidence(self):
        self.assertIsNone(parse_observation(
            '{"state":"menu","event":null,"confidence":true,"evidence":"x"}', 0.0))
        self.assertIsNone(parse_observation(
            '{"state":"menu","event":null,"confidence":0.9,"evidence":""}', 0.0))


if __name__ == "__main__":
    unittest.main()
