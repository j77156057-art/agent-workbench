import json
import os
import unittest
from typing import ClassVar
from unittest.mock import patch

from agent_runtime import vision


class _Client:
    capability: ClassVar = {"vision": "native"}

    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts = []

    def chat(self, messages, **_kwargs):
        self.prompts.append(messages[0]["content"])
        value = self.responses.pop(0)
        if isinstance(value, Exception):
            raise value
        return json.dumps(value, ensure_ascii=False)


def _obs(state, event=None):
    return {"state": state, "event": event, "confidence": 0.9,
            "evidence": state + " visible"}


class VideoTimelineVisionTests(unittest.TestCase):
    def test_per_frame_observations_build_timestamped_events(self):
        client = _Client([_obs("menu", "start"), _obs("menu", "start"),
                          _obs("playing", "jump")])
        with patch.dict(os.environ, {"DOCMIND_VISION_PROVIDER": "fake",
                                     "DOCMIND_VISION_MODEL": "vision"}, clear=False), \
                patch.object(vision, "LLMClient", return_value=client):
            _images, context, audit = vision.analyze_video_keyframes(
                ["a", "b", "c"], [0.0, 1.0, 2.0], duration=3.0)
        self.assertEqual(audit["mode"], "harness_video_timeline")
        self.assertEqual(audit["timeline"]["event_count"], 2)
        self.assertEqual(audit["timeline"]["status"], "passed")
        self.assertIn("2.000s", context[0])

    def test_subtitle_is_aligned_and_sent_with_frame(self):
        client = _Client([_obs("menu", "start")])
        cues = [{"start": 0.0, "end": 1.0, "text": "开始游戏"}]
        with patch.dict(os.environ, {"DOCMIND_VISION_PROVIDER": "fake",
                                     "DOCMIND_VISION_MODEL": "vision"}, clear=False), \
                patch.object(vision, "LLMClient", return_value=client):
            _images, _context, audit = vision.analyze_video_keyframes(
                ["a"], [0.5], duration=1.0, subtitles=cues)
        self.assertIn("开始游戏", client.prompts[0])
        self.assertEqual(audit["timeline"]["observations"][0]["subtitle"], "开始游戏")
        self.assertEqual(audit["subtitle_alignment"]["coverage"], 1.0)

    def test_subtitles_map_by_timestamp_when_frames_are_unordered(self):
        client = _Client([_obs("playing"), _obs("menu")])
        cues = [{"start": 0.0, "end": 1.0, "text": "开始"},
                {"start": 2.0, "end": 3.0, "text": "跳跃"}]
        with patch.dict(os.environ, {"DOCMIND_VISION_PROVIDER": "fake",
                                     "DOCMIND_VISION_MODEL": "vision"}, clear=False), \
                patch.object(vision, "LLMClient", return_value=client):
            vision.analyze_video_keyframes(["a", "b"], [2.0, 0.0],
                                           duration=3.0, subtitles=cues)
        self.assertIn("跳跃", client.prompts[0])
        self.assertIn("开始", client.prompts[1])

    def test_malformed_frame_makes_timeline_inconclusive(self):
        client = _Client([_obs("menu"), "not json", _obs("playing")])
        with patch.dict(os.environ, {"DOCMIND_VISION_PROVIDER": "fake",
                                     "DOCMIND_VISION_MODEL": "vision"}, clear=False), \
                patch.object(vision, "LLMClient", return_value=client):
            _images, _context, audit = vision.analyze_video_keyframes(
                ["a", "b", "c"], [0.0, 1.0, 2.0], duration=3.0)
        self.assertEqual(audit["timeline"]["status"], "inconclusive")
        self.assertEqual(len(audit["timeline"]["errors"]), 1)

    def test_frame_timestamp_count_mismatch_fails_closed(self):
        with patch.object(vision, "LLMClient") as client:
            _images, _context, audit = vision.analyze_video_keyframes(
                ["a", "b"], [0.0], duration=1.0)
        self.assertEqual(audit["mode"], "error")
        self.assertEqual(audit["reason"], "frame_timestamp_count_mismatch")
        client.assert_not_called()

    def test_missing_model_is_explicit_unavailable(self):
        # 显式未配视觉模型、且解析不到可用视觉来源 → 明确不可用（不伪造）。
        with patch.dict(os.environ, {"DOCMIND_VISION_MODEL": ""}, clear=False), patch.object(
            vision, "_vision_source", return_value=("ollama", "", "")
        ):
            _images, context, audit = vision.analyze_video_keyframes(
                ["a"], [0.0], duration=1.0)
        self.assertEqual(audit["mode"], "unavailable")
        self.assertEqual(context, ())

    def test_vision_falls_back_to_native_main_model(self):
        # 未显式配视觉模型，但解析出的来源是主模型（native）→ 用主模型，不判不可用。
        with patch.object(
            vision, "_vision_source", return_value=("ollama", "qwen3.6:35b", "main")
        ), patch.object(
            vision, "LLMClient", lambda **_kw: _Client(["帧1：登录界面"])
        ), patch.object(vision, "video_alignment") as align:
            align.align_cues.return_value = {"frames": []}
            _images, _context, audit = vision.analyze_video_keyframes(
                ["a"], [0.0], duration=1.0)
        self.assertEqual(audit["mode"], "harness_video_timeline")
        self.assertEqual(audit["model"], "qwen3.6:35b")

    def test_vision_source_explicit_wins_over_fallback(self):
        # 显式配 DOCMIND_VISION_MODEL 时，来源必须是 explicit，不被主模型回落覆盖。
        with patch.dict(
            os.environ,
            {"DOCMIND_VISION_PROVIDER": "ollama", "DOCMIND_VISION_MODEL": "llava"},
            clear=False,
        ):
            self.assertEqual(vision._vision_source(), ("ollama", "llava", "explicit"))

    def test_explicit_non_native_model_is_blocked(self):
        # 显式配了非原生视觉模型 → 被能力判定拦下，不误用文本/嵌入模型读图。
        class _UnknownCap:
            capability: ClassVar = {"vision": "unknown"}

        with patch.dict(
            os.environ,
            {"DOCMIND_VISION_PROVIDER": "ollama", "DOCMIND_VISION_MODEL": "bge-m3"},
            clear=False,
        ), patch.object(vision, "LLMClient", lambda **_kw: _UnknownCap()):
            _images, _context, audit = vision.analyze_video_keyframes(
                ["a"], [0.0], duration=1.0)
        self.assertEqual(audit["mode"], "unavailable")
        self.assertEqual(audit["reason"], "vision_capability_unverified")

    def test_auth_failure_root_cause_is_surfaced_and_redacted(self):
        # 帧调用抛认证异常时：timeline 记录真实根因，且不泄露密钥原文。
        # 显式固定视觉来源，避免依赖运行环境的主模型配置（否则干净环境会先报 vision_model_missing）。
        client = _Client([Exception("Error code: 401 - key expired sk-secret123456")])
        with patch.object(vision, "_vision_source",
                          return_value=("ollama", "qwen3.6:35b", "explicit")), \
                patch.object(vision, "LLMClient", lambda **_kw: client):
            _images, context, audit = vision.analyze_video_keyframes(
                ["a"], [0.0], duration=1.0)
        errors = audit["timeline"]["errors"]
        self.assertEqual(len(errors), 1)
        self.assertIn("认证失败", errors[0]["detail"])
        # 失败原因要渲染进上下文，且脱敏后的文本里不能出现密钥片段。
        joined = context[0]
        self.assertIn("失败原因", joined)
        self.assertIn("认证失败", joined)
        self.assertNotIn("sk-secret123456", joined)

    def test_generic_frame_error_is_classified(self):
        client = _Client([ConnectionError("connection refused")])
        with patch.object(vision, "_vision_source",
                          return_value=("ollama", "qwen3.6:35b", "explicit")), \
                patch.object(vision, "LLMClient", lambda **_kw: client):
            _images, context, audit = vision.analyze_video_keyframes(
                ["a"], [0.0], duration=1.0)
        self.assertIn("连接失败", audit["timeline"]["errors"][0]["detail"])


if __name__ == "__main__":
    unittest.main()
