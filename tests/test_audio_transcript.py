import os
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from agent_runtime import audio_transcript


class AudioTranscriptTests(unittest.TestCase):
    def test_normalize_segments_rejects_invalid_rows_and_clamps_to_duration(self):
        segments = [
            {"start": 3.0, "end": 4.0, "text": "跳跃"},
            {"start": 0.0, "end": 9.0, "text": "开始"},
            {"start": True, "end": 2.0, "text": "布尔时间"},
            {"start": 2.0, "end": 1.0, "text": "倒序"},
            {"start": float("nan"), "end": 2.0, "text": "非有限值"},
            {"start": 5.0, "end": 6.0, "text": "  "},
            {"start": 8.0, "end": 9.0, "text": "越界"},
        ]
        cues, dropped = audio_transcript.normalize_segments(segments, duration=6.0)
        self.assertEqual([row["text"] for row in cues], ["开始", "跳跃"])
        self.assertEqual(cues[0]["end"], 6.0)
        self.assertEqual(dropped, 5)

    def test_render_transcript_marks_truncation(self):
        with patch.object(audio_transcript, "MAX_RENDERED_CHARS", 80):
            text = audio_transcript.render_transcript([
                {"start": 0.0, "end": 1.0, "text": "开始"},
                {"start": 2.0, "end": 3.0, "text": "然后" * 100},
            ])
        self.assertIn("00:00:00.000 --> 00:00:01.000", text)
        self.assertIn("已截断", text)
        self.assertNotIn("然后然后", text)

    def test_transcribe_video_returns_timed_cues_and_cleans_audio(self):
        paths = []

        def extract(_video, output, **_kwargs):
            paths.append(output)
            with open(output, "wb") as handle:
                handle.write(b"audio")

        def transcribe(audio, filename, language):
            self.assertEqual(audio, b"audio")
            self.assertTrue(filename.endswith(".m4a"))
            self.assertEqual(language, "zh")
            return {"ok": True, "segments": [
                {"start": 1.0, "end": 2.0, "text": "角色跳跃"}]}

        with patch.object(audio_transcript, "extract_audio", side_effect=extract):
            cues, audit = audio_transcript.transcribe_video(
                "clip.mp4", 3.0, transcribe, language="zh")
        self.assertEqual(cues[0]["text"], "角色跳跃")
        self.assertEqual(audit["status"], "transcribed")
        self.assertEqual(audit["cue_count"], 1)
        self.assertFalse(os.path.exists(paths[0]))

    def test_long_video_is_skipped_without_extracting_audio(self):
        with patch.object(audio_transcript, "extract_audio") as extract:
            cues, audit = audio_transcript.transcribe_video(
                "clip.mp4", audio_transcript.MAX_TRANSCRIBE_DURATION_S + 1,
                lambda *_args: {"ok": True, "segments": []})
        self.assertEqual(cues, [])
        self.assertEqual(audit["reason"], "duration_exceeded")
        extract.assert_not_called()

    def test_no_audio_is_explicit_and_does_not_call_stt(self):
        def extract(_video, _output, **_kwargs):
            raise audio_transcript.AudioExtractionError(
                "no_audio", "视频没有可用的音轨。")

        transcriber = Mock()
        with patch.object(audio_transcript, "extract_audio", side_effect=extract):
            cues, audit = audio_transcript.transcribe_video(
                "clip.mp4", 3.0, transcriber)
        self.assertEqual(cues, [])
        self.assertEqual(audit["status"], "unavailable")
        self.assertEqual(audit["reason"], "no_audio")
        transcriber.assert_not_called()

    def test_stt_failure_is_audited_without_blocking_visual_path(self):
        def extract(_video, output, **_kwargs):
            with open(output, "wb") as handle:
                handle.write(b"audio")

        with patch.object(audio_transcript, "extract_audio", side_effect=extract):
            cues, audit = audio_transcript.transcribe_video(
                "clip.mp4", 3.0, lambda *_args: {"ok": False, "error": "模型不可用"})
        self.assertEqual(cues, [])
        self.assertEqual(audit["status"], "error")
        self.assertEqual(audit["reason"], "stt_failed")

    def test_submillisecond_segment_is_dropped_after_rounding(self):
        cues, dropped = audio_transcript.normalize_segments([
            {"start": 0.0001, "end": 0.0002, "text": "过短"},
            {"start": 0.0, "end": 0.0001, "text": "同样过短"},
        ], 1.0)
        self.assertEqual(cues, [])
        self.assertEqual(dropped, 2)

    def test_nonfinite_duration_cannot_bypass_limits(self):
        with patch.object(audio_transcript, "extract_audio") as extract:
            cues, audit = audio_transcript.transcribe_video(
                "clip.mp4", float("nan"), lambda *_args: {"ok": True, "segments": []})
        self.assertEqual(cues, [])
        self.assertEqual(audit["reason"], "duration_unknown")
        extract.assert_not_called()

    def test_temporary_file_failure_is_audited_without_blocking(self):
        with patch.object(audio_transcript.tempfile, "NamedTemporaryFile",
                          side_effect=OSError("disk full")):
            cues, audit = audio_transcript.transcribe_video(
                "clip.mp4", 3.0, lambda *_args: {"ok": True, "segments": []})
        self.assertEqual(cues, [])
        self.assertEqual(audit["status"], "error")
        self.assertEqual(audit["reason"], "transcription_failed")

    def test_concurrency_limit_skips_without_starting_ffmpeg(self):
        with patch.object(audio_transcript, "_STT_SLOTS",
                          threading.BoundedSemaphore(0)), \
                patch.object(audio_transcript, "extract_audio") as extract:
            cues, audit = audio_transcript.transcribe_video(
                "clip.mp4", 3.0, lambda *_args: {"ok": True, "segments": []})
        self.assertEqual(cues, [])
        self.assertEqual(audit["reason"], "transcription_busy")
        extract.assert_not_called()

    def test_extract_audio_classifies_missing_stream(self):
        proc = unittest.mock.Mock(returncode=1,
                                  stderr="Stream map '0:a:0' matches no streams.")
        with patch.object(audio_transcript.subprocess, "run", return_value=proc) as run:
            with self.assertRaises(audio_transcript.AudioExtractionError) as info:
                audio_transcript.extract_audio("clip.mp4", "audio.m4a")
        self.assertEqual(info.exception.reason, "no_audio")
        command = run.call_args.args[0]
        self.assertIn("-map", command)
        self.assertIn("0:a:0", command)
        self.assertIsInstance(command, list)

    def test_local_transcribe_unavailable_without_model(self):
        with patch.object(audio_transcript, "local_model_available", return_value=False):
            result = audio_transcript.local_transcribe(b"x", "a.m4a")
        self.assertFalse(result["ok"])
        self.assertEqual(result.get("fallback"), "browser")

    def test_local_model_available_requires_runtime_stack_not_only_weights(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("config.json", "model.safetensors"):
                with open(os.path.join(tmp, name), "wb") as handle:
                    handle.write(b"stub")
            with patch.dict(os.environ, {"DOCMIND_STT_MODEL": tmp}):
                with patch.object(audio_transcript, "local_runtime_available", return_value=False):
                    self.assertFalse(audio_transcript.local_model_available())
                with patch.object(audio_transcript, "local_runtime_available", return_value=True):
                    self.assertTrue(audio_transcript.local_model_available())

    def test_local_runtime_available_rejects_missing_transformers(self):
        real_find_spec = audio_transcript.importlib.util.find_spec

        def fake_find_spec(name, package=None):
            if name == "transformers":
                return None
            return real_find_spec(name, package)

        with patch.object(audio_transcript.importlib.util, "find_spec", side_effect=fake_find_spec):
            self.assertFalse(audio_transcript.local_runtime_available())

    def test_local_transcribe_maps_pipeline_chunks_to_segments(self):
        pipe = unittest.mock.Mock(return_value={
            "text": " Open the chat.",
            "chunks": [{"timestamp": (0.0, 2.6), "text": " Open the chat."}],
        })
        with patch.object(audio_transcript, "local_model_available", return_value=True), \
                patch.object(audio_transcript, "_decode_to_float32", return_value=[0.0] * 1600), \
                patch.object(audio_transcript, "_load_local_pipeline", return_value=pipe):
            result = audio_transcript.local_transcribe(b"x", "a.m4a", timestamped=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "Open the chat.")
        self.assertEqual(result["segments"],
                         [{"start": 0.0, "end": 2.6, "text": "Open the chat."}])

    def test_local_transcribe_skips_chunk_with_open_timestamp(self):
        pipe = unittest.mock.Mock(return_value={
            "text": "hi", "chunks": [{"timestamp": (0.0, None), "text": "hi"}],
        })
        with patch.object(audio_transcript, "local_model_available", return_value=True), \
                patch.object(audio_transcript, "_decode_to_float32", return_value=[0.0] * 1600), \
                patch.object(audio_transcript, "_load_local_pipeline", return_value=pipe):
            result = audio_transcript.local_transcribe(b"x", "a.m4a", timestamped=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "hi")


if __name__ == "__main__":
    unittest.main()
