import unittest
from pathlib import Path

from agent_runtime.video_events import (
    AnnotationError,
    evaluate_timeline,
    load_annotation,
    render_evaluation,
    validate_annotation,
)

FIXTURE = (
    Path(__file__).parent / "fixtures" / "video-events" / "synthetic_gameplay.json"
)


def annotation(events=None, **overrides):
    value = {
        "schema_version": "video-events-v1",
        "id": "case-v1",
        "title": "测试标注",
        "annotation_kind": "synthetic",
        "duration_s": 6.0,
        "events": events
        if events is not None
        else [
            {"name": "start", "timestamp_s": 0.2, "tolerance_s": 0.5},
            {"name": "jump", "timestamp_s": 2.4, "tolerance_s": 0.6},
        ],
    }
    value.update(overrides)
    return value


def timeline(events, status="passed"):
    return {
        "status": status,
        "passed": status == "passed",
        "event_count": len(events),
        "events": [
            {
                "event": name,
                "timestamp": stamp,
                "confidence": confidence,
                "evidence": name + " visible",
            }
            for name, stamp, confidence in events
        ],
    }


class VideoAnnotationTests(unittest.TestCase):
    def test_fixture_is_versioned_and_loadable(self):
        spec = load_annotation(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(spec["id"], "synthetic-gameplay-v1")
        self.assertEqual(spec["annotation_kind"], "synthetic")
        self.assertEqual(
            [row["name"] for row in spec["events"]], ["start", "jump", "land"]
        )
        self.assertEqual(spec["forbidden_events"], ["teleport", "wall_clip"])

    def test_validation_normalizes_names_and_rejects_bad_boundaries(self):
        spec = validate_annotation(
            annotation(
                [
                    {"name": "Start Game", "timestamp_s": 0.2, "tolerance_s": 0.5},
                ]
            )
        )
        self.assertEqual(spec["events"][0]["name"], "start_game")
        chinese = validate_annotation(
            annotation(
                [
                    {"name": "角色 跳跃", "timestamp_s": 0.2, "tolerance_s": 0.5},
                ]
            )
        )
        self.assertEqual(chinese["events"][0]["name"], "角色_跳跃")
        bad = [
            annotation(schema_version="video-events-v0"),
            annotation(duration_s=float("nan")),
            annotation(duration_s=True),
            annotation(duration_s=10**400),
            annotation(events=[{"name": "start", "timestamp_s": 6.0}]),
            annotation(
                events=[{"name": "start", "timestamp_s": 0.2, "tolerance_s": 7.0}]
            ),
            annotation(
                events=[{"name": "start", "timestamp_s": 0.2, "tolerance_s": 0.0001}]
            ),
            annotation(
                events=[
                    {"name": "start", "timestamp_s": 1.0},
                    {"name": "jump", "timestamp_s": 1.0},
                ]
            ),
            annotation(media_sha256="not-a-hash"),
            annotation(min_confidence=1.1),
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(AnnotationError):
                validate_annotation(value)

    def test_review_promotes_assisted_annotation_only_while_content_matches(self):
        base = annotation(annotation_kind="model_assisted")
        content_hash = validate_annotation(base)["review"]["content_sha256"]
        approved = validate_annotation(
            annotation(
                annotation_kind="model_assisted",
                review_status="approved",
                reviewer_id="reviewer-1",
                reviewed_at="2026-11-29T12:00:00Z",
                reviewed_content_sha256=content_hash,
            )
        )
        self.assertTrue(approved["review"]["valid"])
        self.assertTrue(approved["review"]["gold_eligible"])
        self.assertEqual(validate_annotation(approved)["review"], approved["review"])
        changed = annotation(
            annotation_kind="model_assisted",
            title="修改后的标注",
            review_status="approved",
            reviewer_id="reviewer-1",
            reviewed_at="2026-11-29T12:00:00Z",
            reviewed_content_sha256=content_hash,
        )
        stale = validate_annotation(changed)
        self.assertFalse(stale["review"]["valid"])
        self.assertFalse(stale["review"]["gold_eligible"])

    def test_synthetic_annotation_cannot_be_promoted_to_gold(self):
        base = annotation(annotation_kind="synthetic")
        content_hash = validate_annotation(base)["review"]["content_sha256"]
        spec = validate_annotation(
            annotation(
                review_status="approved",
                reviewer_id="reviewer-1",
                reviewed_at="2026-11-29T12:00:00+00:00",
                reviewed_content_sha256=content_hash,
            )
        )
        self.assertTrue(spec["review"]["valid"])
        self.assertFalse(spec["review"]["gold_eligible"])

    def test_approved_review_requires_complete_and_typed_metadata(self):
        bad = [
            annotation(review_status="approved"),
            annotation(
                review_status="approved",
                reviewer_id="reviewer-1",
                reviewed_at="2026-11-29T12:00:00",
                reviewed_content_sha256="a" * 64,
            ),
            annotation(
                review_status="approved",
                reviewer_id=1,
                reviewed_at="2026-11-29T12:00:00Z",
                reviewed_content_sha256="a" * 64,
            ),
            annotation(
                review_status="approved",
                reviewer_id="reviewer-1",
                reviewed_at=1,
                reviewed_content_sha256="a" * 64,
            ),
            annotation(
                review_status="approved",
                reviewer_id="reviewer-1",
                reviewed_at="2026-11-29T12:00:00Z",
                reviewed_content_sha256=1,
            ),
            annotation(
                review_status="approved",
                reviewer_id="reviewer-1",
                reviewed_at="2026-11-29T12:00:00Z",
                reviewed_content_sha256="a" * 64,
                review_notes=1,
            ),
            annotation(review_status="unknown"),
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(AnnotationError):
                validate_annotation(value)

    def test_json_parse_error_is_annotation_error(self):
        with self.assertRaisesRegex(AnnotationError, "JSON"):
            load_annotation("{bad")


class VideoEventEvaluationTests(unittest.TestCase):
    def test_perfect_timeline_passes_with_timestamp_distances(self):
        result = evaluate_timeline(
            timeline(
                [
                    ("start", 0.4, 0.9),
                    ("jump", 2.1, 0.8),
                ]
            ),
            annotation(),
        )
        self.assertEqual(result["status"], "passed")
        self.assertTrue(result["passed"])
        self.assertEqual(result["metrics"]["f1"], 1.0)
        self.assertEqual([row["distance_s"] for row in result["matched"]], [0.2, 0.3])

    def test_missing_and_unexpected_events_affect_precision_recall(self):
        result = evaluate_timeline(
            timeline(
                [
                    ("start", 0.2, 0.9),
                    ("teleport", 3.0, 0.9),
                ]
            ),
            annotation(),
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual([row["name"] for row in result["missed"]], ["jump"])
        self.assertEqual([row["event"] for row in result["unexpected"]], ["teleport"])
        self.assertEqual(result["metrics"]["precision"], 0.5)
        self.assertEqual(result["metrics"]["recall"], 0.5)

    def test_forbidden_event_fails_even_when_expected_events_match(self):
        result = evaluate_timeline(
            timeline(
                [
                    ("start", 0.2, 0.9),
                    ("jump", 2.4, 0.9),
                    ("wall_clip", 3.0, 0.9),
                ]
            ),
            annotation(forbidden_events=["wall_clip"]),
        )
        self.assertFalse(result["checks"]["no_forbidden_events"])
        self.assertEqual([row["event"] for row in result["forbidden"]], ["wall_clip"])

    def test_low_confidence_and_invalid_observed_events_fail_closed(self):
        result = evaluate_timeline(
            timeline(
                [
                    ("start", 0.2, 0.2),
                    ("jump", 2.4, 0.9),
                ]
            ),
            annotation(min_confidence=0.5),
        )
        self.assertFalse(result["checks"]["confidence_floor"])
        self.assertEqual([row["name"] for row in result["missed"]], ["start"])
        bad = timeline([("start", 0.2, 0.9), ("jump", 2.4, 0.9)])
        bad["events"][0]["confidence"] = True
        result = evaluate_timeline(bad, annotation())
        self.assertFalse(result["checks"]["observed_events_valid"])

    def test_order_is_enforced_even_when_tolerance_windows_overlap(self):
        spec = annotation(
            [
                {"name": "start", "timestamp_s": 0.5, "tolerance_s": 1.0},
                {"name": "jump", "timestamp_s": 1.0, "tolerance_s": 1.0},
            ]
        )
        result = evaluate_timeline(
            timeline(
                [
                    ("jump", 0.4, 0.9),
                    ("start", 0.6, 0.9),
                ]
            ),
            spec,
        )
        self.assertEqual(
            [row["expected"]["name"] for row in result["matched"]], ["start"]
        )
        self.assertEqual([row["name"] for row in result["missed"]], ["jump"])

    def test_one_observed_event_cannot_satisfy_two_expected_events(self):
        spec = annotation(
            [
                {"name": "jump", "timestamp_s": 1.0, "tolerance_s": 0.6},
                {"name": "jump", "timestamp_s": 2.0, "tolerance_s": 0.6},
            ]
        )
        result = evaluate_timeline(timeline([("jump", 1.5, 0.9)]), spec)
        self.assertEqual(result["metrics"]["true_positives"], 1)
        self.assertEqual(result["metrics"]["false_negatives"], 1)

    def test_optional_event_can_be_missed_without_failing_required_recall(self):
        spec = annotation(
            [
                {"name": "start", "timestamp_s": 0.2},
                {"name": "bonus", "timestamp_s": 2.0, "required": False},
            ]
        )
        result = evaluate_timeline(timeline([("start", 0.2, 0.9)]), spec)
        self.assertTrue(result["passed"])
        self.assertEqual(result["expected_required_count"], 1)
        self.assertEqual(result["metrics"]["recall"], 1.0)

    def test_allow_unannotated_events_changes_check_not_metrics(self):
        spec = annotation(allow_unannotated_events=True)
        result = evaluate_timeline(
            timeline(
                [
                    ("start", 0.2, 0.9),
                    ("jump", 2.4, 0.9),
                    ("idle", 3.0, 0.9),
                ]
            ),
            spec,
        )
        self.assertTrue(result["checks"]["no_unannotated_events"])
        self.assertEqual(result["metrics"]["false_positives"], 1)

    def test_inconclusive_timeline_stays_inconclusive(self):
        result = evaluate_timeline(
            timeline(
                [
                    ("start", 0.2, 0.9),
                    ("jump", 2.4, 0.9),
                ],
                status="inconclusive",
            ),
            annotation(),
        )
        self.assertEqual(result["status"], "inconclusive")
        self.assertFalse(result["passed"])

    def test_missing_timeline_is_explicit(self):
        result = evaluate_timeline(None, annotation())
        self.assertEqual(result["reason"], "timeline_unavailable")

    def test_required_match_has_priority_over_optional_match(self):
        spec = annotation(
            [
                {
                    "name": "jump",
                    "timestamp_s": 1.0,
                    "tolerance_s": 1.0,
                    "required": False,
                },
                {
                    "name": "jump",
                    "timestamp_s": 2.0,
                    "tolerance_s": 1.0,
                    "required": True,
                },
            ]
        )
        result = evaluate_timeline(timeline([("jump", 1.5, 0.9)]), spec)
        self.assertEqual(result["metrics"]["true_positives"], 1)
        self.assertEqual(result["metrics"]["optional_matched"], 0)
        self.assertEqual(result["metrics"]["optional_missed"], 1)
        self.assertEqual(result["matched"][0]["expected_index"], 1)

    def test_optional_hits_do_not_inflate_required_metrics(self):
        optional = [
            {"name": f"bonus_{index}", "timestamp_s": index + 0.1, "required": False}
            for index in range(10)
        ]
        spec = annotation(
            [{"name": "start", "timestamp_s": 0.05}] + optional, duration_s=12.0
        )
        observed = [(f"bonus_{index}", index + 0.1, 0.9) for index in range(10)]
        result = evaluate_timeline(timeline(observed), spec)
        self.assertEqual(result["metrics"]["optional_matched"], 10)
        self.assertEqual(result["metrics"]["true_positives"], 0)
        self.assertEqual(result["metrics"]["recall"], 0.0)
        self.assertEqual(result["metrics"]["f1"], 0.0)

    def test_tolerance_and_confidence_use_unrounded_values(self):
        spec = annotation(
            [
                {"name": "start", "timestamp_s": 1.0, "tolerance_s": 0.5},
            ],
            min_confidence=0.5,
        )
        outside = evaluate_timeline(timeline([("start", 1.5004, 0.9)]), spec)
        self.assertEqual(outside["metrics"]["true_positives"], 0)
        equal = evaluate_timeline(timeline([("start", 1.5, 0.9)]), spec)
        self.assertEqual(equal["metrics"]["true_positives"], 1)
        low = evaluate_timeline(timeline([("start", 1.0, 0.4996)]), spec)
        self.assertEqual(low["metrics"]["true_positives"], 0)
        self.assertFalse(low["checks"]["confidence_floor"])

    def test_huge_observed_integer_is_invalid_not_an_exception(self):
        bad = timeline([])
        bad["events"] = [{"event": "start", "timestamp": 10**400, "confidence": 0.9}]
        result = evaluate_timeline(bad, annotation())
        self.assertFalse(result["checks"]["observed_events_valid"])

    def test_invalid_events_container_fails_closed(self):
        bad = timeline([])
        bad["events"] = {"event": "start"}
        result = evaluate_timeline(bad, annotation())
        self.assertFalse(result["checks"]["observed_events_valid"])

    def test_optional_hits_count_against_required_precision_but_are_not_unannotated(
        self,
    ):
        spec = annotation(
            [
                {"name": "start", "timestamp_s": 0.2},
                {"name": "bonus", "timestamp_s": 2.0, "required": False},
            ]
        )
        allowed = evaluate_timeline(
            timeline(
                [
                    ("start", 0.2, 0.9),
                    ("bonus", 2.0, 0.9),
                ]
            ),
            spec,
        )
        self.assertTrue(allowed["passed"])
        self.assertEqual(allowed["metrics"]["precision"], 0.5)
        self.assertEqual(allowed["unannotated"], [])
        result = evaluate_timeline(
            timeline(
                [
                    ("start", 0.2, 0.9),
                    ("bonus", 2.0, 0.9),
                    ("extra", 3.0, 0.9),
                ]
            ),
            spec,
        )
        self.assertEqual(result["metrics"]["precision"], 0.3333)
        self.assertEqual(
            [row["event"] for row in result["unexpected"]], ["bonus", "extra"]
        )
        self.assertEqual([row["event"] for row in result["unannotated"]], ["extra"])

    def test_explicit_invalid_events_containers_do_not_pass_as_empty(self):
        spec = annotation(events=[])
        for value in (0, False, "", {}, None):
            with self.subTest(value=value):
                bad = timeline([], status="passed")
                bad["events"] = value
                result = evaluate_timeline(bad, spec)
                self.assertFalse(result["passed"])
                self.assertFalse(result["checks"]["observed_events_valid"])

    def test_render_evaluation_lists_missed_and_unexpected(self):
        result = evaluate_timeline(timeline([("start", 0.2, 0.9)]), annotation())
        text = render_evaluation(result)
        self.assertIn("漏报：jump", text)
        self.assertIn("精确率", text)


if __name__ == "__main__":
    unittest.main()
