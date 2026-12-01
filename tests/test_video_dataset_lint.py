import unittest

from agent_runtime import video_dataset_lint as lint
from agent_runtime import video_events


def case(cues=None, events=None, forbidden=None, duration=6.0):
    return {
        "id": "case-1",
        "annotation": {
            "schema_version": "video-events-v1",
            "id": "annotation-1",
            "title": "测试",
            "annotation_kind": "synthetic",
            "duration_s": duration,
            "events": events
            if events is not None
            else [
                {
                    "name": "start",
                    "timestamp_s": 0.2,
                    "tolerance_s": 0.5,
                    "required": True,
                    "min_confidence": 0.0,
                },
                {
                    "name": "jump",
                    "timestamp_s": 2.4,
                    "tolerance_s": 0.6,
                    "required": True,
                    "min_confidence": 0.0,
                },
            ],
            "forbidden_events": forbidden or [],
        },
        "cues": cues or [],
    }


class VideoDatasetLintTests(unittest.TestCase):
    def test_matching_events_and_subtitles_pass(self):
        result = lint.audit_case(
            case(
                cues=[
                    {"start": 0.0, "end": 1.0, "text": "开始"},
                    {"start": 2.0, "end": 3.0, "text": "跳跃"},
                ]
            )
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["subtitle_coverage"], 1.0)
        self.assertEqual(result["cue_coverage"], 1.0)

    def test_missing_optional_subtitles_are_not_a_failure(self):
        result = lint.audit_case(case())
        self.assertTrue(result["passed"])
        self.assertIsNone(result["subtitle_coverage"])
        self.assertIsNone(result["cue_coverage"])

    def test_required_event_without_subtitle_fails(self):
        result = lint.audit_case(
            case(
                cues=[
                    {"start": 0.0, "end": 1.0, "text": "开始"},
                ]
            )
        )
        self.assertFalse(result["passed"])
        self.assertEqual(
            [row["name"] for row in result["required_events_without_subtitle"]],
            ["jump"],
        )

    def test_subtitle_without_event_fails(self):
        result = lint.audit_case(
            case(
                cues=[
                    {"start": 0.0, "end": 1.0, "text": "开始"},
                    {"start": 2.0, "end": 3.0, "text": "跳跃"},
                    {"start": 4.0, "end": 5.0, "text": "未标注内容"},
                ]
            )
        )
        self.assertFalse(result["checks"]["subtitles_have_events"])
        self.assertEqual(result["subtitles_without_event"][0]["text"], "未标注内容")

    def test_subtitle_outside_duration_fails(self):
        result = lint.audit_case(
            case(
                cues=[
                    {"start": 0.0, "end": 7.0, "text": "越界"},
                ]
            )
        )
        self.assertFalse(result["checks"]["subtitles_within_duration"])

    def test_forbidden_expected_event_conflict_fails(self):
        result = lint.audit_case(case(forbidden=["jump"]))
        self.assertFalse(result["checks"]["no_forbidden_conflicts"])
        self.assertEqual(result["forbidden_conflicts"][0]["name"], "jump")

    def test_tolerance_boundary_uses_epsilon(self):
        result = lint.audit_case(
            case(
                events=[
                    {
                        "name": "start",
                        "timestamp_s": 0.3,
                        "tolerance_s": 0.1,
                        "required": True,
                        "min_confidence": 0.0,
                    }
                ],
                cues=[{"start": 0.4, "end": 0.5, "text": "开始"}],
            )
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["subtitle_coverage"], 1.0)
        self.assertEqual(result["cue_coverage"], 1.0)

    def test_review_quality_is_reported_without_promoting_unreviewed_data(self):
        value = case()
        value["annotation"]["annotation_kind"] = "model_assisted"
        report = lint.audit_dataset(
            {"id": "dataset-v1", "version": "1", "cases": [value]}
        )
        self.assertTrue(report["passed"])
        self.assertFalse(report["annotation_quality"]["gold_eligible"])
        self.assertEqual(report["annotation_quality"]["model_assisted_cases"], 1)
        self.assertEqual(report["annotation_quality"]["gold_eligible_cases"], 0)
        self.assertIn("金标准：0/1", lint.render_lint(report))

    def test_valid_review_promotes_assisted_data_and_stale_review_fails(self):
        value = case()
        value["annotation"]["annotation_kind"] = "model_assisted"
        content_hash = video_events.validate_annotation(value["annotation"])["review"][
            "content_sha256"
        ]
        value["annotation"].update(
            review_status="approved",
            reviewer_id="reviewer-1",
            reviewed_at="2026-11-29T12:00:00Z",
            reviewed_content_sha256=content_hash,
        )
        report = lint.audit_case(value)
        self.assertTrue(report["passed"])
        self.assertTrue(report["gold_eligible"])
        value["annotation"]["title"] = "审核后修改"
        stale = lint.audit_case(value)
        self.assertFalse(stale["passed"])
        self.assertFalse(stale["gold_eligible"])
        self.assertEqual(stale["issues"][0]["kind"], "annotation_review_stale")

    def test_empty_dataset_is_rejected(self):
        with self.assertRaises(lint.LintError):
            lint.audit_dataset({"id": "empty", "version": "1", "cases": []})

    def test_dataset_aggregation_and_render(self):
        report = lint.audit_dataset(
            {
                "id": "dataset-v1",
                "version": "1",
                "dataset_hash": "a" * 64,
                "cases": [
                    case(),
                    case(cues=[{"start": 4.0, "end": 5.0, "text": "孤儿"}]),
                ],
            }
        )
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["counts"]["failed"], 1)
        self.assertIn("subtitle_without_event", lint.render_lint(report))


if __name__ == "__main__":
    unittest.main()
