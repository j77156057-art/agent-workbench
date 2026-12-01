import unittest

from agent_runtime.video_alignment import (
    align_cues,
    annotate_timeline,
    parse_cues,
)


class VideoAlignmentTests(unittest.TestCase):
    def test_parses_srt_and_vtt_with_chinese(self):
        srt = (
            "1\n00:00:00,500 --> 00:00:02,000\n开始游戏\n\n"
            "2\n00:00:03,000 --> 00:00:04,500\n角色跳跃\n"
        )
        cues = parse_cues(srt, "srt")
        self.assertEqual(len(cues), 2)
        self.assertEqual(cues[0]["text"], "开始游戏")
        self.assertEqual(cues[1]["start"], 3.0)
        vtt = "WEBVTT\n\n00:00:00.500 --> 00:00:02.000\n开始游戏\n"
        self.assertEqual(parse_cues(vtt, "vtt")[0]["end"], 2.0)

    def test_parses_json_transcript_segments(self):
        text = (
            '{"segments":[{"start_time":0.5,"end_time":2,"text":"开始"},'
            '{"start":3,"end":4,"content":"跳跃"}]}'
        )
        cues = parse_cues(text, "json")
        self.assertEqual([row["text"] for row in cues], ["开始", "跳跃"])

    def test_aligns_overlaps_and_reports_orphans(self):
        cues = [
            {"start": 0.0, "end": 1.0, "text": "开始"},
            {"start": 2.0, "end": 3.0, "text": "跳跃"},
            {"start": 8.0, "end": 9.0, "text": "结束"},
        ]
        aligned = align_cues(cues, [0.5, 2.5, 5.0])
        self.assertEqual(aligned["frames"][0]["cues"][0]["text"], "开始")
        self.assertEqual(aligned["frames"][1]["cues"][0]["text"], "跳跃")
        self.assertEqual(aligned["frames"][2]["cues"], [])
        self.assertEqual([row["text"] for row in aligned["orphan_cues"]], ["结束"])
        self.assertAlmostEqual(aligned["coverage"], 2 / 3, places=3)

    def test_annotates_timeline_with_subtitles(self):
        timeline = {
            "observations": [
                {
                    "timestamp": 0.5,
                    "state": "menu",
                    "event": "start",
                    "confidence": 0.9,
                    "evidence": "menu",
                },
            ]
        }
        aligned = align_cues([{"start": 0.0, "end": 1.0, "text": "开始游戏"}], [0.5])
        got = annotate_timeline(timeline, aligned)
        self.assertEqual(got["observations"][0]["subtitle"], "开始游戏")
        self.assertEqual(got["subtitle_alignment"]["coverage"], 1.0)

    def test_json_numeric_timestamps_reject_negative_nonfinite_and_huge_values(self):
        text = (
            '{"segments":['
            '{"start":-1,"end":1,"text":"负数"},'
            '{"start":NaN,"end":1,"text":"NaN"},'
            '{"start":0,"end":Infinity,"text":"Infinity"},'
            '{"start":0,"end":' + str(10**400) + ',"text":"超大整数"}]}'
        )
        self.assertEqual(parse_cues(text, "json"), [])

    def test_invalid_cues_are_ignored(self):
        self.assertEqual(
            parse_cues("1\n00:00:03,000 --> 00:00:02,000\n倒序\n", "srt"), []
        )
        self.assertEqual(parse_cues("1\n00:00:00,000 --> \n空结束\n", "srt"), [])
        self.assertEqual(align_cues([], [0.0])["available"], False)


if __name__ == "__main__":
    unittest.main()
