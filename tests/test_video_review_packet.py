import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import imageio
import numpy as np

from agent_runtime import video_annotation_review as review
from agent_runtime import video_event_benchmark as benchmark
from agent_runtime import video_review_packet as packet


def make_dataset(root):
    root.mkdir(parents=True, exist_ok=True)
    media = root / "clip.mp4"
    writer = imageio.get_writer(
        str(media), fps=24, codec="libx264", macro_block_size=None
    )
    for index in range(48):
        frame = np.zeros((90, 160, 3), dtype=np.uint8)
        frame[..., 0] = index * 5
        frame[..., 1] = 255 - index * 5
        writer.append_data(frame)
    writer.close()
    annotation = {
        "schema_version": "video-events-v1",
        "id": "annotation-1",
        "title": "<script>alert(1)</script>",
        "annotation_kind": "model_assisted",
        "media_sha256": benchmark.sha256_file(media),
        "duration_s": 2.0,
        "events": [
            {"name": "start", "timestamp_s": 0.5, "tolerance_s": 0.25},
            {"name": "jump", "timestamp_s": 1.5, "tolerance_s": 0.25},
        ],
    }
    annotation_path = root / "case.json"
    annotation_path.write_text(json.dumps(annotation), encoding="utf-8")
    manifest = {
        "schema_version": benchmark.DATASET_SCHEMA_VERSION,
        "id": "packet-dataset",
        "version": "1",
        "cases": [
            {
                "id": "case/1",
                "media": media.name,
                "annotation": annotation_path.name,
                "media_sha256": benchmark.sha256_file(media),
                "source": {
                    "media": media.name,
                    "sha256": benchmark.sha256_file(media),
                    "start_s": 10.0,
                    "end_s": 12.0,
                },
            }
        ],
    }
    (root / "dataset.json").write_text(json.dumps(manifest), encoding="utf-8")


class VideoReviewPacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="video-packet-")
        self.root = Path(self.tmp.name) / "dataset"
        make_dataset(self.root)
        self.output = Path(self.tmp.name) / "packet"
        self.addCleanup(self.tmp.cleanup)

    def test_packet_extracts_event_boundaries_and_source_times(self):
        manifest = packet.build_packet(self.root, self.output)
        self.assertEqual(manifest["schema_version"], packet.PACKET_SCHEMA_VERSION)
        self.assertEqual(len(manifest["cases"]), 1)
        case = manifest["cases"][0]
        self.assertEqual(case["source"]["start_s"], 10.0)
        self.assertNotIn("media_path", case["source"])
        self.assertGreaterEqual(len(case["frames"]), 8)
        centers = [row for row in case["frames"] if row["requested_s"] == 0.5]
        self.assertEqual(centers[0]["frame_index"], 12)
        self.assertEqual(centers[0]["source_s"], 10.5)
        self.assertEqual(case["media_info"]["frame_count"], 48)
        self.assertEqual(
            case["media_info"]["timestamp_basis"], "ffmpeg_showinfo_pts_time"
        )
        self.assertEqual(case["frames"][-1]["frame_index"], 47)
        self.assertTrue((self.output / "packet.json").is_file())
        self.assertTrue((self.output / "index.html").is_file())
        self.assertTrue((self.output / case["contact_sheet"]).is_file())

    def test_packet_is_offline_and_escapes_html(self):
        with patch(
            "agent_runtime.vision.analyze_video_keyframes",
            side_effect=AssertionError("must not call vision model"),
        ) as analyzer:
            packet.build_packet(self.root, self.output)
        analyzer.assert_not_called()
        page = (self.output / "index.html").read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)

    def test_frame_limit_fails_without_partial_output(self):
        with self.assertRaisesRegex(packet.PacketError, "超过上限"):
            packet.build_packet(self.root, self.output, max_frames_per_case=2)
        self.assertFalse(self.output.exists())

    def test_existing_output_is_not_overwritten(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(packet.PacketError, "已存在"):
            packet.build_packet(self.root, self.output)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")

    def test_reparse_point_attribute_fallback_works_without_is_junction(self):
        with (
            patch.object(Path, "is_junction", return_value=False, create=True),
            patch.object(
                packet.os,
                "lstat",
                return_value=SimpleNamespace(st_file_attributes=0x400),
            ),
        ):
            with self.assertRaisesRegex(packet.PacketError, "junction"):
                packet._reject_output_links(Path("packet"))

    def test_cli_packet_subcommand(self):
        with patch("builtins.print"):
            code = review.main(
                [
                    "--dataset",
                    str(self.root),
                    "packet",
                    "--output",
                    str(self.output),
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue((self.output / "index.html").is_file())


if __name__ == "__main__":
    unittest.main()
