"""持续视觉帧入口的输入、限流和桌面只读捕获。"""
import base64
import asyncio
import json
import time
import threading
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import pytest

import api

# 协议 v1 的握手包：网关在收到当前项目的 hello 之前会关掉连接。
HELLO = json.dumps({
    "v": api.PROTOCOL_VERSION, "type": "hello", "project_id": "stream-test",
    "capabilities": ["video.frame", "audio.chunk", "interrupt"],
})


def test_live_stream_delivers_timestamped_model_observation_without_chat_history():
    seen = []

    async def analyze(file, previous_observation="", focused_region=""):
        seen.append((await file.read(), previous_observation, focused_region, api._ctx_project_id()))
        return {"ok": True, "observations": ["看到桌面画面"], "anomalies": [], "audit": {"mode": "native"}}

    captured_at = int(time.time() * 1000)
    payload = json.dumps({"v": api.PROTOCOL_VERSION, "type": "video.frame", "sequence": 1,
                          "captured_at": captured_at, "focused": True}).encode() + b"\n" + b"jpeg-frame"
    with patch.object(api.projects, "get_project", return_value={"root": "test-root"}), \
            patch.object(api, "analyze_live_frame_ep", side_effect=analyze):
        # 带 origin 连，且必须是**本机同源**对：`_origin_allowed` 只放
        # 「origin == host 且 host 是本机」或 `DOCMIND_CORS_ORIGINS` 里显式列出的来源。
        # 原来这里写死 `http://testserver`（TestClient 的默认 host 不是本机地址），
        # 于是握手直接被 1008「origin not allowed」关掉 —— CI 与本机同形复现，
        # 而它把 lane 步骤判红后，workflow 后面的全量 discover 根本不执行。
        with TestClient(api.app).websocket_connect(
                "/api/vision/live-stream?project_id=stream-test",
                headers={"origin": "http://127.0.0.1:8000",
                         "host": "127.0.0.1:8000"}) as socket:
            socket.send_text(HELLO)
            hello = socket.receive_json()
            assert hello["type"] == "hello.ok"
            assert hello["video_min_interval_ms"] >= api._LIVE_VISION_MIN_INTERVAL * 1000
            socket.send_bytes(payload)
            event = socket.receive_json()
    assert event["type"] == "video.observation"
    assert event["captured_at"] == captured_at
    assert event["sequence"] == 1
    assert event["observations"] == ["看到桌面画面"]
    assert seen == [(b"jpeg-frame", "", "1", "stream-test")]


def test_live_stream_rejects_unregistered_project():
    with patch.object(api.projects, "get_project", return_value=None):
        with TestClient(api.app) as client:
            try:
                with client.websocket_connect("/api/vision/live-stream?project_id=missing"):
                    assert False, "unregistered project was accepted"
            except WebSocketDisconnect as exc:
                assert exc.code == 1008


def test_live_stream_rejects_foreign_origin():
    with patch.object(api.projects, "get_project", return_value={"root": "test-root"}):
        with TestClient(api.app) as client:
            try:
                with client.websocket_connect(
                        "/api/vision/live-stream?project_id=stream-test",
                        headers={"origin": "https://foreign.example"}):
                    assert False, "foreign origin was accepted"
            except WebSocketDisconnect as exc:
                assert exc.code == 1008


def test_live_stream_discards_intermediate_frames_while_model_is_busy():
    entered = threading.Event()
    release = threading.Event()
    seen = []

    async def analyze(file, previous_observation="", focused_region=""):
        seen.append(await file.read())
        if len(seen) == 1:
            entered.set()
            await asyncio.to_thread(release.wait, 2)
        return {"ok": True, "observations": [str(len(seen))], "anomalies": [], "audit": {"mode": "native"}}

    def packet(sequence, value):
        return json.dumps({"v": api.PROTOCOL_VERSION, "type": "video.frame",
                           "sequence": sequence, "captured_at": int(time.time() * 1000),
                           "focused": False}).encode() + b"\n" + value

    with patch.object(api.projects, "get_project", return_value={"root": "test-root"}), \
            patch.object(api, "analyze_live_frame_ep", side_effect=analyze):
        with TestClient(api.app).websocket_connect("/api/vision/live-stream?project_id=stream-test") as socket:
            socket.send_text(HELLO)
            assert socket.receive_json()["type"] == "hello.ok"
            socket.send_bytes(packet(1, b"first"))
            assert entered.wait(2)
            socket.send_bytes(packet(2, b"intermediate"))
            socket.send_bytes(packet(3, b"latest"))
            time.sleep(0.05)
            release.set()
            assert socket.receive_json()["sequence"] == 1
            assert socket.receive_json()["sequence"] == 3
    assert seen == [b"first", b"latest"]


def test_video_endpoint_uses_adaptive_keyframes_and_returns_timestamps():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"sampling": "adaptive_scene", "timestamps": [0.0, 9.5],
            "src_indices": [0, 228], "frame_count": 1}
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)) as extract, \
            patch.object(api, "analyze_video_keyframes",
                         return_value=(None, (), {"mode": "unavailable"})), \
            patch.object(api, "analyze_images", return_value=(None, ("关键帧观察",), {"mode": "harness"})):
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4")})
    assert response.status_code == 200
    assert response.json()["info"]["timestamps"] == [0.0, 9.5]
    assert response.json()["context"] == ["关键帧观察"]
    extract.assert_called_once()


def test_video_endpoint_returns_timestamped_event_timeline():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"sampling": "adaptive_scene", "timestamps": [0.0],
            "src_indices": [0], "frame_count": 1, "duration": 1.0}
    timeline = {"status": "passed", "passed": True, "event_count": 1,
                "events": [{"timestamp": 0.0, "event": "start"}]}
    srt = "1\n00:00:00,000 --> 00:00:01,000\n开始游戏\n"
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api, "analyze_video_keyframes", return_value=(
                None, ("【视频时间线】",),
                {"mode": "harness_video_timeline", "timeline": timeline})) as analyze, \
            patch.object(api, "analyze_images") as fallback:
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4"),
                                        "subtitles": ("clip.srt", srt.encode(), "application/x-subrip")})
    assert response.status_code == 200
    assert response.json()["timeline"]["event_count"] == 1
    assert response.json()["context"] == ["【视频时间线】"]
    assert response.json()["subtitle_alignment"]["coverage"] == 1.0
    assert analyze.call_args.kwargs["subtitles"][0]["text"] == "开始游戏"
    fallback.assert_not_called()


def test_video_endpoint_evaluates_timestamped_event_annotations():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"timestamps": [0.4, 2.1], "duration": 3.0}
    timeline = {"status": "passed", "passed": True, "event_count": 2,
                "events": [
                    {"timestamp": 0.4, "event": "start", "confidence": 0.9, "evidence": "menu"},
                    {"timestamp": 2.1, "event": "jump", "confidence": 0.8, "evidence": "airborne"},
                ]}
    annotation = json.dumps({
        "schema_version": "video-events-v1", "id": "clip-v1", "title": "测试片段",
        "duration_s": 3.0, "events": [
            {"name": "start", "timestamp_s": 0.2, "tolerance_s": 0.5},
            {"name": "jump", "timestamp_s": 2.4, "tolerance_s": 0.6},
        ],
    })
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api, "analyze_video_keyframes", return_value=(
                None, ("【视频时间线】",),
                {"mode": "harness_video_timeline", "timeline": timeline})):
        response = TestClient(api.app).post(
            "/api/vision/video", files={
                "file": ("clip.mp4", b"video", "video/mp4"),
                "expectations": ("events.json", annotation.encode(), "application/json"),
            })
    assert response.status_code == 200
    evaluation = response.json()["event_evaluation"]
    assert evaluation["status"] == "passed"
    assert evaluation["metrics"]["f1"] == 1.0
    assert [row["distance_s"] for row in evaluation["matched"]] == [0.2, 0.3]


def test_video_endpoint_rejects_malformed_event_annotation():
    response = TestClient(api.app).post(
        "/api/vision/video", files={
            "file": ("clip.mp4", b"video", "video/mp4"),
            "expectations": ("events.json", b"{bad", "application/json"),
        })
    assert response.status_code == 400
    assert "事件标注无法解析" in response.json()["error"]


def test_video_endpoint_rejects_oversized_numeric_annotation_without_500():
    annotation = json.dumps({
        "schema_version": "video-events-v1", "id": "huge", "title": "超大整数",
        "duration_s": 10 ** 400, "events": [],
    })
    response = TestClient(api.app).post(
        "/api/vision/video", files={
            "file": ("clip.mp4", b"video", "video/mp4"),
            "expectations": ("events.json", annotation.encode(), "application/json"),
        })
    assert response.status_code == 400
    assert "事件标注无法解析" in response.json()["error"]


def test_video_endpoint_event_evaluation_is_inconclusive_without_timeline():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"timestamps": [0.0], "duration": 1.0}
    annotation = json.dumps({
        "schema_version": "video-events-v1", "id": "clip-v1", "title": "测试片段",
        "duration_s": 1.0, "events": [{"name": "start", "timestamp_s": 0.0}],
    })
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api, "analyze_video_keyframes",
                         return_value=(None, (), {"mode": "unavailable"})), \
            patch.object(api, "analyze_images", return_value=(None, ("画面",), {"mode": "harness"})):
        response = TestClient(api.app).post(
            "/api/vision/video", files={
                "file": ("clip.mp4", b"video", "video/mp4"),
                "expectations": ("events.json", annotation.encode(), "application/json"),
            })
    assert response.status_code == 200
    assert response.json()["event_evaluation"]["reason"] == "timeline_unavailable"


def test_video_endpoint_auto_transcribes_audio_into_timestamped_context():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"sampling": "adaptive_scene", "timestamps": [1.5], "duration": 3.0}
    cues = [{"start": 1.0, "end": 2.0, "text": "角色跳跃"}]
    timeline = {"status": "passed", "passed": True, "event_count": 0,
                "events": [], "observations": []}
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api, "effective_voice_config", return_value={
                "url": "https://stt.example/v1", "model": "whisper-x", "provider": "custom"}), \
            patch.object(api, "_voice_key", return_value=("", "none")), \
            patch.object(api.audio_transcript, "transcribe_video", return_value=(
                cues, {"status": "transcribed", "cue_count": 1})) as transcribe, \
            patch.object(api, "analyze_video_keyframes", return_value=(
                None, ("【视频时间线】",),
                {"mode": "harness_video_timeline", "timeline": timeline})) as analyze:
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4")},
            data={"auto_transcribe": "true"})
    assert response.status_code == 200
    body = response.json()
    assert body["audio_transcript"]["available"] is True
    assert body["audio_transcript"]["cues"] == cues
    assert "角色跳跃" in body["context"][0]
    assert analyze.call_args.kwargs["subtitles"] == cues
    transcribe.assert_called_once()


def test_video_endpoint_reports_unconfigured_auto_transcription_without_blocking_vision():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"timestamps": [0.0], "duration": 1.0}
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api, "effective_voice_config", return_value={
                "url": "", "model": "", "provider": "custom"}), \
            patch.object(api.audio_transcript, "local_model_available", return_value=False), \
            patch.object(api.audio_transcript, "transcribe_video") as transcribe, \
            patch.object(api, "analyze_video_keyframes",
                         return_value=(None, (), {"mode": "unavailable"})), \
            patch.object(api, "analyze_images", return_value=(None, ("画面",), {"mode": "harness"})):
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4")},
            data={"auto_transcribe": "true"})
    assert response.status_code == 200
    assert response.json()["context"] == ["画面"]
    assert response.json()["audio_transcript"]["audit"]["reason"] == "stt_not_configured"
    transcribe.assert_not_called()


def test_video_endpoint_uses_local_whisper_when_no_remote_stt():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"timestamps": [0.0], "duration": 1.0}
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api, "effective_voice_config", return_value={
                "url": "", "model": "", "provider": "custom"}), \
            patch.object(api.audio_transcript, "local_model_available", return_value=True), \
            patch.object(api.audio_transcript, "transcribe_video", return_value=(
                [{"start": 0.0, "end": 2.6, "text": "Open the chat."}],
                {"status": "transcribed", "cue_count": 1})) as transcribe, \
            patch.object(api, "analyze_video_keyframes",
                         return_value=(None, (), {"mode": "unavailable"})), \
            patch.object(api, "analyze_images", return_value=(None, ("画面",), {"mode": "harness"})):
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4")},
            data={"auto_transcribe": "true"})
    assert response.status_code == 200
    audit = response.json()["audio_transcript"]["audit"]
    assert audit["source"] == "stt_local"
    transcribe.assert_called_once()


def test_video_endpoint_cloud_stt_without_key_is_not_called():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"timestamps": [0.0], "duration": 1.0}
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api, "effective_voice_config", return_value={
                "url": "https://api.example/v1", "model": "whisper-x", "provider": "OpenAI"}), \
            patch.object(api, "_voice_key", return_value=("", "none")) as voice_key, \
            patch.object(api.audio_transcript, "transcribe_video") as transcribe, \
            patch.object(api, "analyze_video_keyframes",
                         return_value=(None, (), {"mode": "unavailable"})), \
            patch.object(api, "analyze_images", return_value=(None, ("画面",), {"mode": "harness"})):
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4")},
            data={"auto_transcribe": "true"})
    assert response.status_code == 200
    assert response.json()["audio_transcript"]["audit"]["reason"] == "stt_credentials_missing"
    assert voice_key.call_args.args == ("stt", "openai")
    assert voice_key.call_args.kwargs["allow_generic_env_key"] is False
    transcribe.assert_not_called()


def test_video_endpoint_user_subtitles_take_precedence_over_auto_transcription():
    from PIL import Image
    frames = [Image.new("RGB", (8, 8), "red")]
    info = {"timestamps": [0.5], "duration": 1.0}
    srt = "1\n00:00:00,000 --> 00:00:01,000\n开始游戏\n"
    with patch.object(api.asset_gen, "extract_keyframes", return_value=(frames, info)), \
            patch.object(api.audio_transcript, "transcribe_video") as transcribe, \
            patch.object(api, "analyze_video_keyframes",
                         return_value=(None, (), {"mode": "unavailable"})), \
            patch.object(api, "analyze_images", return_value=(None, ("画面",), {"mode": "harness"})):
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4"),
                                        "subtitles": ("clip.srt", srt.encode(), "application/x-subrip")},
            data={"auto_transcribe": "true"})
    assert response.status_code == 200
    assert response.json()["audio_transcript"]["audit"]["reason"] == "user_transcript_provided"
    transcribe.assert_not_called()


def test_video_endpoint_rejects_malformed_subtitle_without_500():
    bad = b"1\n00:00:00,000 --> \nempty end\n"
    response = TestClient(api.app).post(
        "/api/vision/video", files={"file": ("clip.mp4", b"video", "video/mp4"),
                                    "subtitles": ("clip.srt", bad, "application/x-subrip")})
    assert response.status_code == 400
    assert "有效时间轴条目" in response.json()["error"]


def test_video_endpoint_rejects_oversize_upload():
    with patch.object(api, "CHAT_VIDEO_MAX_BYTES", 4):
        response = TestClient(api.app).post(
            "/api/vision/video", files={"file": ("clip.mp4", b"12345", "video/mp4")})
    assert response.status_code == 400
    assert "超过" in response.json()["error"]


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScL/nwAAAABJRU5ErkJggg=="
)


def test_live_frame_accepts_valid_image_without_chat_history():
    api._LIVE_VISION_LAST.clear()
    api._LIVE_VISION_BUSY.clear()
    with patch.object(api, "_get_cockpit_llm", return_value=(None, None)), \
            patch.object(api, "_agent_for", return_value=type("Agent", (), {"llm": type("Model", (), {"capability": {"vision": "none"}})()})()), \
            patch.object(api, "analyze_images", return_value=(None, ("观察到一个按钮",), {"mode": "harness"})) as analyze:
        response = TestClient(api.app).post(
            "/api/vision/frame", files={"file": ("frame.png", PNG, "image/png")})
    assert response.status_code == 200
    assert response.json()["observations"] == ["观察到一个按钮"]
    analyze.assert_called_once()


def test_live_frame_throttles_next_request():
    api._LIVE_VISION_LAST.clear()
    api._LIVE_VISION_BUSY.clear()
    with patch.object(api, "_get_cockpit_llm", return_value=(None, None)), \
            patch.object(api, "_agent_for", return_value=type("Agent", (), {"llm": type("Model", (), {"capability": {"vision": "none"}})()})()), \
            patch.object(api, "analyze_images", return_value=(None, ("画面",), {"mode": "harness"})):
        client = TestClient(api.app)
        first = client.post("/api/vision/frame", files={"file": ("frame.png", PNG, "image/png")})
        second = client.post("/api/vision/frame", files={"file": ("frame.png", PNG, "image/png")})
    assert first.json()["accepted"] is True
    assert second.json()["throttled"] is True


def test_live_frame_uses_native_vision_model_when_available():
    api._LIVE_VISION_LAST.clear()
    api._LIVE_VISION_BUSY.clear()
    class VisionModel:
        capability = {"vision": "native"}

        def chat(self, messages, **kwargs):
            assert messages[0]["images"]
            return "画面显示一个窗口"

    with patch.object(api, "_get_cockpit_llm", return_value=(None, None)), \
            patch.object(api, "_agent_for", return_value=type("Agent", (), {"llm": VisionModel()})()):
        response = TestClient(api.app).post(
            "/api/vision/frame", files={"file": ("frame.png", PNG, "image/png")})
    assert response.status_code == 200
    assert response.json()["observations"] == ["画面显示一个窗口"]
    assert response.json()["audit"]["mode"] == "native"


def test_live_frame_compares_previous_observation_without_trusting_it():
    api._LIVE_VISION_LAST.clear()
    api._LIVE_VISION_BUSY.clear()

    class VisionModel:
        capability = {"vision": "native"}

        def chat(self, messages, **kwargs):
            prompt = messages[0]["content"]
            assert "上一条视觉观察" in prompt
            assert "血条仍有一半" in prompt
            assert "仅供比较" in prompt
            return "当前血条已空；与上一观察相比有变化"

    with patch.object(api, "_get_cockpit_llm", return_value=(None, None)), \
            patch.object(api, "_agent_for", return_value=type("Agent", (), {"llm": VisionModel()})()):
        response = TestClient(api.app).post(
            "/api/vision/frame",
            data={"previous_observation": "血条仍有一半"},
            files={"file": ("frame.png", PNG, "image/png")},
        )
    assert response.status_code == 200
    assert "当前血条已空" in response.json()["observations"][0]


def test_focused_frame_prompt_identifies_partial_view():
    api._LIVE_VISION_LAST.clear()
    api._LIVE_VISION_BUSY.clear()

    class VisionModel:
        capability = {"vision": "native"}

        def chat(self, messages, **kwargs):
            prompt = messages[0]["content"]
            assert "不是整个界面" in prompt
            assert "勿推断区域外状态" in prompt
            return "局部有红色警告"

    with patch.object(api, "_get_cockpit_llm", return_value=(None, None)), \
            patch.object(api, "_agent_for", return_value=type("Agent", (), {"llm": VisionModel()})()):
        response = TestClient(api.app).post(
            "/api/vision/frame",
            data={"focused_region": "1"},
            files={"file": ("focus.png", PNG, "image/png")},
        )
    assert response.status_code == 200
    assert response.json()["observations"] == ["局部有红色警告"]


def test_live_frame_returns_structured_anomaly_candidates():
    api._LIVE_VISION_LAST.clear()
    api._LIVE_VISION_BUSY.clear()

    class VisionModel:
        capability = {"vision": "native"}

        def chat(self, messages, **kwargs):
            assert "anomalies" in messages[0]["content"]
            return ('{"observation":"错误弹窗可见","anomalies":['
                    '{"type":"error_message","target":"Error 404",'
                    '"evidence":"弹窗显示 Error 404","confidence":0.94}]}')

    with patch.object(api, "_get_cockpit_llm", return_value=(None, None)), \
            patch.object(api, "_agent_for", return_value=type("Agent", (), {"llm": VisionModel()})()):
        response = TestClient(api.app).post(
            "/api/vision/frame", files={"file": ("frame.png", PNG, "image/png")})
    assert response.status_code == 200
    assert response.json()["observations"] == ["错误弹窗可见"]
    assert response.json()["anomalies"][0]["target"] == "Error 404"


def test_live_frame_rejects_non_image():
    api._LIVE_VISION_LAST.clear()
    api._LIVE_VISION_BUSY.clear()
    response = TestClient(api.app).post(
        "/api/vision/frame", files={"file": ("frame.png", b"not an image", "image/png")})
    assert response.status_code == 400


def test_desktop_frame_returns_real_capture_only():
    image = "data:image/jpeg;base64," + base64.b64encode(b"jpeg").decode("ascii")
    with patch("screen_capture.grab_embedded", return_value=(b"pixels", 1, 1, 123)) as capture, \
            patch("screen_capture.encode_frame", return_value=image):
        response = TestClient(api.app).post("/api/vision/desktop-frame", json={"target": "embedded"})
    assert response.status_code == 200
    assert response.json()["image"] == image
    capture.assert_called_once()


def test_desktop_frame_strict_project_never_uses_default_window():
    with patch.object(api, "_ctx_project_id", return_value="project-test"), \
            patch("screen_capture.grab_embedded", return_value=None) as capture:
        response = TestClient(api.app, headers={"X-DocMind-Project": "project-test"}).post(
            "/api/vision/desktop-frame", json={"target": "embedded", "strict_project": True})
    assert response.status_code == 200
    assert response.json()["ok"] is False
    capture.assert_called_once_with("project-test", strict_project=True)


def test_desktop_frame_falls_back_to_project_engine_window():
    """浏览器模式无嵌入宿主：embedded 抓不到时应回退抓本项目引擎独立窗口，而不是报错/截前台。"""
    image = "data:image/jpeg;base64," + base64.b64encode(b"jpeg").decode("ascii")
    with patch.object(api, "_ctx_project_id", return_value="project-test"), \
            patch.object(api, "_request_project_id", return_value="project-test"), \
            patch.object(api, "_project_root_for", return_value="D:/proj"), \
            patch("screen_capture.grab_embedded", return_value=None), \
            patch.object(api, "_engine_window_frame_safe",
                         return_value=((b"px", 2, 2, 99), "StarVoyager (DEBUG)")) as eng, \
            patch("screen_capture.encode_frame", return_value=image):
        response = TestClient(api.app, headers={"X-DocMind-Project": "project-test"}).post(
            "/api/vision/desktop-frame", json={"target": "embedded"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["source"] == "engine"
    assert body["image"] == image
    eng.assert_called_once_with("D:/proj")


def test_desktop_frame_strict_project_does_not_fall_back_to_engine_window():
    """strict_project 明确只要登记过的嵌入宿主：宁可无画面，也不回退抓独立引擎窗口（防串窗）。"""
    with patch.object(api, "_ctx_project_id", return_value="project-test"), \
            patch.object(api, "_request_project_id", return_value="project-test"), \
            patch("screen_capture.grab_embedded", return_value=None), \
            patch.object(api, "_engine_window_frame_safe") as eng:
        response = TestClient(api.app, headers={"X-DocMind-Project": "project-test"}).post(
            "/api/vision/desktop-frame", json={"target": "embedded", "strict_project": True})
    assert response.status_code == 200
    assert response.json()["ok"] is False
    eng.assert_not_called()

def test_foreign_origin_live_stream_socket_is_closed():
    """反向守卫：非本机同源的 origin 必须被 1008 关掉。

    上面那条正例改的是**夹具**（原来发了个 `http://testserver`，不是本机同源对），
    不是放宽守卫。这条钉住守卫本身还咬人 —— 否则"把测试改绿"会变成"把守卫改松"。
    """
    with pytest.raises(WebSocketDisconnect) as info:
        with patch.object(api.projects, "get_project", return_value={"root": "test-root"}):
            # 必须先把项目做成有效的：这条端点**先查项目再查 origin**，
            # 不 patch 的话关掉原因是 "unknown project"，测的就不是 origin 那道门了。
            with TestClient(api.app).websocket_connect(
                    "/api/vision/live-stream?project_id=stream-test",
                    headers={"origin": "http://evil.example.com",
                             "host": "127.0.0.1:8000"}) as socket:
                socket.send_text(HELLO)
                socket.receive_json()
    assert info.value.code == 1008, info.value.code
    # 只断言"被关掉"是不够的：关掉它的可能是另一条策略（实测放宽 origin 守卫后
    # 这条仍然绿，因为握手阶段另有 1008 关闭路径）。必须钉住**原因**是 origin。
    assert "origin" in (info.value.reason or "").lower(), info.value.reason

