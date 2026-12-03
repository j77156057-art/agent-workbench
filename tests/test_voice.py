import asyncio
import email.message
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import api
import config
import projects
import secrets_store
import voice
import voice_dialogue


class _FakeVoiceLlm:
    def __init__(self):
        self.messages = None

    def chat(self, messages, stream=False, temperature=0.2):
        self.messages = messages
        return "主 Agent 还在执行，我已记下你的反馈。"


class VoiceBridgeTests(unittest.TestCase):
    def test_unconfigured_stt_explicitly_returns_browser_fallback(self):
        with patch.dict("os.environ", {
            "DOCMIND_STT_URL": "", "DOCMIND_STT_API_KEY": "",
        }, clear=False):
            self.assertFalse(voice.configured("STT"))
            result = voice.transcribe(b"audio", "voice.webm")
            self.assertFalse(result["ok"])
            self.assertEqual(result["fallback"], "browser")

    def test_companion_has_no_tool_context_and_keeps_reply_short(self):
        llm = _FakeVoiceLlm()
        result = voice_dialogue.reply("这里不对，请记下来", "主 Agent 已完成第一版", llm=llm)
        self.assertIn("已记下", result)
        self.assertEqual(len(llm.messages), 2)
        self.assertIn("不能修改文件", llm.messages[0]["content"])
        self.assertIn("这里不对", llm.messages[1]["content"])

    def test_voice_status_and_dialogue_api(self):
        import api
        from starlette.testclient import TestClient
        fake = lambda text, main_result="": "收到：" + text
        with patch("voice_dialogue.reply", side_effect=fake):
            with TestClient(api.app) as client:
                status = client.get("/api/voice/status").json()
                self.assertTrue(status["ok"])
                response = client.post("/api/voice/dialogue", json={"text": "这里不对", "main_result": "执行中"})
                self.assertTrue(response.json()["ok"])
                self.assertIn("这里不对", response.json()["text"])


class _FakeResponse:
    def __init__(self, body=b"", content_type="application/json"):
        self._body = body
        self.headers = email.message.Message()
        self.headers["Content-Type"] = content_type

    def read(self, size=-1):
        return self._body if size is None or size < 0 else self._body[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class VoiceBridgeEndpointTests(unittest.TestCase):
    """显式传入的服务商配置必须真正进入请求，而不是被环境变量盖掉。"""

    _ENV = (
        "DOCMIND_STT_URL", "DOCMIND_STT_API_KEY", "DOCMIND_STT_MODEL",
        "DOCMIND_TTS_URL", "DOCMIND_TTS_API_KEY", "DOCMIND_TTS_MODEL",
        "DOCMIND_TTS_VOICE",
    )

    def setUp(self):
        self._saved = {key: os.environ.get(key) for key in self._ENV}
        for key in self._ENV:
            os.environ[key] = ""

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_base_url_is_completed_to_audio_endpoint(self):
        self.assertEqual(
            voice._endpoint("https://api.openai.com/v1", "/audio/transcriptions"),
            "https://api.openai.com/v1/audio/transcriptions")
        self.assertEqual(
            voice._endpoint("https://api.openai.com/v1/", "/audio/speech"),
            "https://api.openai.com/v1/audio/speech")
        self.assertEqual(
            voice._endpoint("https://host/compatible-mode/v1", "/audio/speech"),
            "https://host/compatible-mode/v1/audio/speech")
        self.assertEqual(
            voice._endpoint("https://host/v1/audio/speech", "/audio/speech"),
            "https://host/v1/audio/speech")

    def test_invalid_endpoint_is_not_reported_as_configured(self):
        self.assertFalse(voice.configured("STT", "ftp://host/v1"))
        self.assertFalse(voice.configured("STT", "http://"))
        with patch.dict(os.environ, {"DOCMIND_STT_URL": "ftp://host/v1"}):
            self.assertFalse(voice.configured("STT"))

    def test_redirect_is_not_followed_with_authorization(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path == "/sink":
                    seen.append(self.headers.get("Authorization"))
                    payload = b'{"text":"leaked"}'
                    self.send_response(200)
                else:
                    payload = b""
                    self.send_response(302)
                    self.send_header("Location", "/sink")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError):
                voice.transcribe(
                    b"audio", key="secret",
                    url=f"http://127.0.0.1:{server.server_port}/audio/transcriptions")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(seen, [])

    def test_tts_response_size_is_bounded(self):
        response = _FakeResponse(b"12345", "audio/mpeg")
        with patch.object(voice, "MAX_TTS_RESPONSE_BYTES", 4), \
                patch("voice._open_no_redirect", return_value=response):
            with self.assertRaisesRegex(ValueError, "25MB"):
                voice.speech_request("你好", url="https://api.example.com/v1")

    def test_transcribe_uses_explicit_configuration(self):
        response = _FakeResponse(json.dumps({"text": "你好"}).encode())
        with patch("voice._open_no_redirect", return_value=response) as opener:
            result = voice.transcribe(b"audio-bytes", "voice.webm", "zh",
                                      url="https://api.example.com/v1",
                                      key="sk-stt", model="whisper-x")
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "你好")
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url,
                         "https://api.example.com/v1/audio/transcriptions")
        self.assertEqual(request.get_header("Authorization"), "Bearer sk-stt")
        self.assertIn(b'name="model"\r\n\r\nwhisper-x', request.data)
        self.assertIn(b'name="language"\r\n\r\nzh', request.data)

    def test_timestamped_transcribe_requests_and_returns_segments(self):
        response = _FakeResponse(json.dumps({
            "text": "开始游戏", "segments": [
                {"start": 0.5, "end": 1.5, "text": "开始游戏"}],
        }).encode())
        with patch("voice._open_no_redirect", return_value=response) as opener:
            result = voice.transcribe(b"audio-bytes", "clip.m4a", "zh",
                                      url="https://api.example.com/v1",
                                      model="whisper-x", timestamped=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["segments"][0]["start"], 0.5)
        request = opener.call_args.args[0]
        self.assertIn(b'name="response_format"\r\n\r\nverbose_json', request.data)
        self.assertIn(b'name="timestamp_granularities[]"\r\n\r\nsegment', request.data)
        self.assertIn(b'filename="clip.m4a"', request.data)

    def test_timestamped_transcribe_rejects_text_only_response(self):
        response = _FakeResponse(json.dumps({"text": "开始游戏"}).encode())
        with patch("voice._open_no_redirect", return_value=response):
            result = voice.transcribe(b"audio", url="https://api.example.com/v1",
                                      timestamped=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["segments"], [])
        self.assertIn("时间戳", result["error"])

    def test_transcribe_sanitizes_multipart_filename(self):
        response = _FakeResponse(json.dumps({"text": "你好"}).encode())
        with patch("voice._open_no_redirect", return_value=response) as opener:
            voice.transcribe(b"audio", 'clip"\r\nX-Injected: yes.m4a',
                             url="https://api.example.com/v1")
        request = opener.call_args.args[0]
        self.assertNotIn(b"\r\nX-Injected", request.data)
        self.assertIn(b'filename="clipX-Injected: yes.m4a"', request.data)
        self.assertIn(b"Content-Type: audio/mp4", request.data)

    def test_explicit_url_does_not_inherit_environment_model_or_key(self):
        os.environ["DOCMIND_STT_MODEL"] = "env-model"
        os.environ["DOCMIND_STT_API_KEY"] = "env-secret"
        response = _FakeResponse(json.dumps({"text": "你好"}).encode())
        with patch("voice._open_no_redirect", return_value=response) as opener:
            voice.transcribe(b"audio", url="https://custom.example/v1")
        request = opener.call_args.args[0]
        self.assertIn(b'name="model"\r\n\r\nwhisper-1', request.data)
        self.assertNotIn(b"env-model", request.data)
        self.assertIsNone(request.get_header("Authorization"))

    def test_timestamped_response_size_and_segment_count_are_bounded(self):
        response = _FakeResponse(b"x" * (voice.MAX_TRANSCRIPTION_RESPONSE_BYTES + 1))
        with patch("voice._open_no_redirect", return_value=response):
            with self.assertRaisesRegex(ValueError, "2MB"):
                voice.transcribe(b"audio", url="https://api.example.com/v1")
        response = _FakeResponse(json.dumps({"segments": [
            {"start": 0, "end": 1, "text": "一"},
            {"start": 1, "end": 2, "text": "二"},
            {"start": 2, "end": 3, "text": "三"},
        ]}).encode())
        with patch.object(voice, "MAX_TRANSCRIPTION_SEGMENTS", 2), \
                patch("voice._open_no_redirect", return_value=response):
            result = voice.transcribe(b"audio", url="https://api.example.com/v1",
                                      timestamped=True)
        self.assertFalse(result["ok"])
        self.assertIn("数量", result["error"])

    def test_explicit_tts_url_does_not_inherit_environment_credentials(self):
        os.environ["DOCMIND_TTS_API_KEY"] = "env-secret"
        os.environ["DOCMIND_TTS_MODEL"] = "env-model"
        os.environ["DOCMIND_TTS_VOICE"] = "env-voice"
        response = _FakeResponse(b"ID3audio", "audio/mpeg")
        with patch("voice._open_no_redirect", return_value=response) as opener:
            voice.speech_request("你好", url="https://custom.example/v1")
        request = opener.call_args.args[0]
        payload = json.loads(request.data.decode("utf-8"))
        self.assertIsNone(request.get_header("Authorization"))
        self.assertEqual(payload["model"], "tts-1")
        self.assertEqual(payload["voice"], "alloy")

    def test_speech_uses_explicit_configuration(self):
        response = _FakeResponse(b"ID3audio", "audio/mpeg")
        with patch("voice._open_no_redirect", return_value=response) as opener:
            audio, mime = voice.speech_request(
                "你好", "nova", url="https://api.example.com/v1",
                key="sk-tts", model="tts-x")
        self.assertEqual(audio, b"ID3audio")
        self.assertEqual(mime, "audio/mpeg")
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.example.com/v1/audio/speech")
        self.assertEqual(request.get_header("Authorization"), "Bearer sk-tts")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["model"], "tts-x")
        self.assertEqual(payload["voice"], "nova")
        self.assertEqual(payload["input"], "你好")


class VoiceConfigPersistenceTests(unittest.TestCase):
    """语音模型选择跨进程恢复；状态文件里不能出现密钥。"""

    _VOICE_ENV = (
        "DOCMIND_STT_URL", "DOCMIND_STT_API_KEY", "DOCMIND_STT_MODEL",
        "DOCMIND_TTS_URL", "DOCMIND_TTS_API_KEY", "DOCMIND_TTS_MODEL",
        "DOCMIND_TTS_VOICE", "DOCMIND_OMNI_MODEL", "DOCMIND_OMNI_VOICE",
        "DOCMIND_OMNI_TRANSCRIPTION_MODEL",
    )

    def setUp(self):
        self._old_state_root = config.STATE_ROOT
        self._old_state_file = config.STATE_FILE
        self._old_runtime = dict(config._RUNTIME)
        self._old_voice = {key: dict(value) for key, value in config._VOICE_CONFIG.items()}
        self._saved_env = {key: os.environ.get(key) for key in self._VOICE_ENV}
        self._tmp = tempfile.TemporaryDirectory(prefix="docmind_voice_config_")
        self._state_root = os.path.join(self._tmp.name, "state")
        os.makedirs(self._state_root)
        config.STATE_ROOT = self._state_root
        config.STATE_FILE = os.path.join(self._state_root, ".docmind_state.json")
        config._RUNTIME.clear()
        config._VOICE_CONFIG.clear()
        for key in self._VOICE_ENV:
            os.environ[key] = ""

    def tearDown(self):
        config.STATE_ROOT = self._old_state_root
        config.STATE_FILE = self._old_state_file
        config._RUNTIME.clear()
        config._RUNTIME.update(self._old_runtime)
        config._VOICE_CONFIG.clear()
        config._VOICE_CONFIG.update(self._old_voice)
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def test_voice_choices_survive_restart(self):
        config.set_voice_config("stt", provider="openai",
                                url="https://api.openai.com/v1",
                                model="gpt-4o-transcribe")
        config.set_voice_config("tts", provider="siliconflow",
                                url="https://api.siliconflow.cn/v1",
                                model="FunAudioLLM/CosyVoice2-0.5B", voice="alex")
        config.set_voice_realtime_config(model="qwen3.5-omni-plus-realtime",
                                         voice="Ryan",
                                         transcription_model="gummy-realtime-v1")
        config._VOICE_CONFIG.clear()
        config._RUNTIME.clear()
        config._apply_persisted_state()

        self.assertEqual(config.get_voice_config("stt")["model"], "gpt-4o-transcribe")
        self.assertEqual(config.get_voice_config("tts")["voice"], "alex")
        realtime = config.get_voice_realtime_config()
        self.assertEqual(realtime["omni_model"], "qwen3.5-omni-plus-realtime")
        self.assertEqual(realtime["omni_voice"], "Ryan")
        self.assertEqual(realtime["omni_transcription_model"], "gummy-realtime-v1")
        with open(config.STATE_FILE, encoding="utf-8") as handle:
            state = json.load(handle)
        self.assertNotIn("api_key", json.dumps(state))

    def test_invalid_url_rejected_without_mutating_state(self):
        with self.assertRaises(ValueError):
            config.set_voice_config("stt", provider="custom",
                                    url="ftp://host/v1", model="m")
        self.assertEqual(config.get_voice_config("stt")["provider"], "env")
        self.assertEqual(config.get_voice_config("stt")["url"], "")

    def test_realtime_override_beats_env_and_can_be_cleared(self):
        os.environ["DOCMIND_OMNI_MODEL"] = "env-model"
        config.set_voice_realtime_config(model="ui-model")
        self.assertEqual(config.get_voice_realtime_config()["omni_model"], "ui-model")
        config.set_voice_realtime_config(model="")
        self.assertEqual(config.get_voice_realtime_config()["omni_model"], "env-model")


class VoiceConfigApiTests(unittest.TestCase):
    """POST /api/voice/config：先校验后落盘、密钥按服务商分槽且永不回显。"""

    _ENV = (
        "DOCMIND_STT_URL", "DOCMIND_STT_API_KEY", "DOCMIND_STT_MODEL",
        "DOCMIND_TTS_URL", "DOCMIND_TTS_API_KEY", "DOCMIND_TTS_MODEL",
        "DOCMIND_TTS_VOICE", "DOCMIND_OMNI_MODEL", "DOCMIND_OMNI_VOICE",
        "DOCMIND_OMNI_TRANSCRIPTION_MODEL", "DOCMIND_OMNI_API_KEY",
        "DOCMIND_REALTIME_PROVIDER", "OPENAI_API_KEY", "SILICONFLOW_API_KEY",
        "DASHSCOPE_API_KEY",
    )

    def setUp(self):
        self._old_state_root = config.STATE_ROOT
        self._old_state_file = config.STATE_FILE
        self._old_runtime = dict(config._RUNTIME)
        self._old_voice = {key: dict(value) for key, value in config._VOICE_CONFIG.items()}
        self._saved_env = {key: os.environ.get(key) for key in self._ENV}
        self._tmp = tempfile.TemporaryDirectory(prefix="docmind_voice_api_")
        self._state_root = os.path.join(self._tmp.name, "state")
        self._project_root = os.path.join(self._tmp.name, "project")
        os.makedirs(self._state_root)
        os.makedirs(self._project_root)
        config.STATE_ROOT = self._state_root
        config.STATE_FILE = os.path.join(self._state_root, ".docmind_state.json")
        config._RUNTIME.clear()
        config._VOICE_CONFIG.clear()
        for key in self._ENV:
            os.environ[key] = ""
        pid = projects.ensure_project(self._project_root)
        self.assertTrue(projects.set_current(pid))

    def tearDown(self):
        config.STATE_ROOT = self._old_state_root
        config.STATE_FILE = self._old_state_file
        config._RUNTIME.clear()
        config._RUNTIME.update(self._old_runtime)
        config._VOICE_CONFIG.clear()
        config._VOICE_CONFIG.update(self._old_voice)
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    def _post(self, **payload):
        return asyncio.run(api.save_voice_config_ep(api.VoiceConfigReq(**payload)))

    @staticmethod
    def _body(response):
        return json.loads(response.body.decode("utf-8"))

    def test_save_and_read_roundtrip_never_exposes_key(self):
        resp = self._post(
            stt=api.VoiceServiceReq(provider="openai",
                                    url="https://api.openai.com/v1",
                                    model="whisper-1", api_key="sk-voice-secret"),
            tts=api.VoiceServiceReq(provider="siliconflow",
                                    url="https://api.siliconflow.cn/v1",
                                    model="FunAudioLLM/CosyVoice2-0.5B",
                                    voice="alex", api_key="sk-tts-secret"),
            realtime=api.VoiceRealtimeReq(model="qwen3.5-omni-plus-realtime",
                                          voice="Ryan",
                                          transcription_model="gummy-realtime-v1"),
        )
        self.assertTrue(resp["ok"])
        serialized = json.dumps(resp)
        self.assertNotIn("sk-voice-secret", serialized)
        self.assertNotIn("sk-tts-secret", serialized)
        self.assertNotIn("api_key", resp["stt"])
        self.assertTrue(resp["stt"]["has_key"])
        self.assertEqual(resp["stt"]["effective_model"], "whisper-1")
        self.assertEqual(resp["tts"]["effective_voice"], "alex")
        self.assertEqual(resp["realtime"]["effective_voice"], "Ryan")

        self.assertEqual(
            secrets_store.load(self._project_root, "voice:stt:openai"),
            "sk-voice-secret")
        self.assertEqual(
            secrets_store.load(self._project_root, "voice:tts:siliconflow"),
            "sk-tts-secret")

        got = asyncio.run(api.voice_config_ep())
        self.assertNotIn("api_key", got["tts"])
        self.assertTrue(got["tts"]["has_key"])
        status = asyncio.run(api.voice_status_ep())
        self.assertTrue(status["stt_configured"])
        self.assertTrue(status["tts_configured"])
        self.assertEqual(status["stt_model"], "whisper-1")
        self.assertEqual(status["tts_voice"], "alex")

        with open(config.STATE_FILE, encoding="utf-8") as handle:
            state = json.load(handle)
        self.assertNotIn("sk-voice-secret", json.dumps(state))
        self.assertNotIn("api_key", json.dumps(state["voice_stt"]))

    def test_provider_case_is_normalized_before_validation_and_storage(self):
        bad = self._post(stt=api.VoiceServiceReq(
            provider="ENV", url="https://host/v1", model="m"))
        self.assertEqual(bad.status_code, 400)
        good = self._post(stt=api.VoiceServiceReq(
            provider="OpenAI", url="https://api.openai.com/v1",
            model="whisper-1", api_key="sk-case"))
        self.assertTrue(good["ok"])
        self.assertEqual(good["stt"]["provider"], "openai")
        self.assertEqual(
            secrets_store.load(self._project_root, "voice:stt:openai"),
            "sk-case")

    def test_invalid_urls_rejected_before_any_write(self):
        bad = self._post(stt=api.VoiceServiceReq(provider="custom",
                                                 url="ftp://host/v1", model="m"))
        self.assertEqual(bad.status_code, 400)
        no_host = self._post(stt=api.VoiceServiceReq(
            provider="custom", url="http://", model="m", api_key="must-not-save"))
        self.assertEqual(no_host.status_code, 400)
        self.assertFalse(
            secrets_store.load(self._project_root, "voice:stt:custom"))
        env = self._post(stt=api.VoiceServiceReq(provider="env",
                                                 url="https://host/v1", model="m"))
        self.assertEqual(env.status_code, 400)
        self.assertEqual(config.get_voice_config("stt")["provider"], "env")
        self.assertEqual(config.get_voice_config("stt")["url"], "")

    def test_switching_back_to_env_clears_runtime_key(self):
        self._post(stt=api.VoiceServiceReq(provider="openai",
                                           url="https://api.openai.com/v1",
                                           model="whisper-1", api_key="sk-temp"))
        self.assertEqual(config.get_runtime("voice_stt_api_key"), "sk-temp")
        resp = self._post(stt=api.VoiceServiceReq(provider="env"))
        self.assertTrue(resp["ok"])
        self.assertIsNone(config.get_runtime("voice_stt_api_key"))
        self.assertIsNone(config.get_runtime("voice_stt_api_key_provider"))
        self.assertEqual(resp["stt"]["provider"], "env")
        self.assertFalse(resp["stt"]["configured"])
        # 切回同一服务商仍能取回原来的项目密钥
        self.assertEqual(
            secrets_store.load(self._project_root, "voice:stt:openai"), "sk-temp")

    def test_explicit_provider_never_uses_generic_environment_key(self):
        os.environ["DOCMIND_STT_API_KEY"] = "env-secret"
        self.assertEqual(
            api._voice_key("stt", "custom", allow_generic_env_key=False),
            ("", "none"))
        self.assertEqual(api._voice_key("stt", "env"), ("env-secret", "env"))
        resp = self._post(stt=api.VoiceServiceReq(
            provider="custom", url="https://custom.example/v1",
            model="local-stt", api_key="saved-custom-key"))
        self.assertTrue(resp["stt"]["has_key"])
        self.assertEqual(
            api._voice_key("stt", "custom", allow_generic_env_key=False),
            ("saved-custom-key", "project"))

    def test_provider_specific_and_llm_keys_remain_available(self):
        os.environ["DOCMIND_STT_API_KEY"] = "generic-secret"
        os.environ["OPENAI_API_KEY"] = "provider-secret"
        self.assertEqual(
            api._voice_key("stt", "openai", allow_generic_env_key=False),
            ("provider-secret", "provider_env"))
        os.environ["OPENAI_API_KEY"] = ""
        api._save_secret(self._project_root, "openai", "llm-secret")
        self.assertEqual(
            api._voice_key("stt", "openai", allow_generic_env_key=False),
            ("llm-secret", "project_llm"))

    def test_nonenv_empty_url_never_falls_back_to_environment_endpoint(self):
        from fastapi.testclient import TestClient
        os.environ["DOCMIND_STT_URL"] = "https://env.example/v1"
        os.environ["DOCMIND_STT_API_KEY"] = "env-secret"
        os.environ["DOCMIND_TTS_URL"] = "https://env.example/v1"
        os.environ["DOCMIND_TTS_API_KEY"] = "env-secret"
        self._post(stt=api.VoiceServiceReq(provider="custom", url="", model=""))
        self._post(tts=api.VoiceServiceReq(provider="custom", url="", model=""))
        with patch.object(api, "voice_transcribe") as transcribe, \
                patch.object(api.audio_transcript, "local_model_available",
                             return_value=False), \
                patch.object(api, "voice_speech_request") as speech:
            with TestClient(api.app) as client:
                stt = client.post(
                    "/api/voice/transcribe",
                    files={"file": ("audio.webm", b"audio", "audio/webm")})
                tts = client.post("/api/voice/speech", json={"text": "你好"})
        self.assertEqual(stt.json()["fallback"], "browser")
        self.assertEqual(tts.status_code, 400)
        transcribe.assert_not_called()
        speech.assert_not_called()

    def test_cloud_voice_endpoints_without_key_do_not_call_models(self):
        from fastapi.testclient import TestClient
        self._post(stt=api.VoiceServiceReq(
            provider="openai", url="https://api.openai.com/v1", model="whisper-1"))
        self._post(tts=api.VoiceServiceReq(
            provider="openai", url="https://api.openai.com/v1",
            model="tts-1", voice="alloy"))
        with patch.object(api, "voice_transcribe") as transcribe, \
                patch.object(api, "voice_speech_request") as speech:
            with TestClient(api.app) as client:
                stt = client.post(
                    "/api/voice/transcribe",
                    files={"file": ("audio.webm", b"audio", "audio/webm")})
                tts = client.post("/api/voice/speech", json={"text": "你好"})
        self.assertEqual(stt.json()["fallback"], "browser")
        self.assertEqual(tts.status_code, 400)
        transcribe.assert_not_called()
        speech.assert_not_called()

    def test_blank_tts_voice_is_rejected_without_defaulting(self):
        from fastapi.testclient import TestClient
        self._post(tts=api.VoiceServiceReq(
            provider="custom", url="http://127.0.0.1:9999/v1", model="local-tts"))
        with patch.object(api, "voice_speech_request") as speech:
            with TestClient(api.app) as client:
                response = client.post("/api/voice/speech", json={"text": "你好"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("音色", response.json()["error"])
        speech.assert_not_called()

    def test_audio_upload_limit_is_enforced_during_chunked_read(self):
        class Reader:
            filename = "large.webm"
            offset = 0
            sizes = []

            async def read(self, size):
                self.sizes.append(size)
                if self.offset >= 25 * 1024 * 1024 + 1:
                    return b""
                length = min(size, 25 * 1024 * 1024 + 1 - self.offset)
                self.offset += length
                return b"x" * length

        reader = Reader()
        response = asyncio.run(api.voice_transcribe_ep(reader, ""))
        self.assertEqual(response.status_code, 400)
        self.assertTrue(reader.sizes)
        self.assertEqual(max(reader.sizes), 1024 * 1024)
        self.assertLessEqual(reader.offset, 25 * 1024 * 1024 + 1024 * 1024)

    def test_secret_save_failure_keeps_previous_config_and_key(self):
        self._post(stt=api.VoiceServiceReq(
            provider="custom", url="https://old.example/v1",
            model="old-model", api_key="old-key"))
        with patch.object(api, "_save_secret", return_value=False):
            failed = self._post(stt=api.VoiceServiceReq(
                provider="custom", url="https://new.example/v1",
                model="new-model", api_key="new-key"))
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(config.get_voice_config("stt")["url"], "https://old.example/v1")
        self.assertEqual(
            secrets_store.load(self._project_root, "voice:stt:custom"), "old-key")

    def test_project_mirror_cannot_mask_global_secret_save_failure(self):
        def save(root, _provider, _value):
            return {"ok": root is not None}

        with patch.object(api.secrets_store, "save", side_effect=save):
            self.assertFalse(api._save_secret(self._project_root, "voice:stt:custom", "key"))

    def test_dual_key_save_failure_rolls_back_first_key(self):
        self._post(stt=api.VoiceServiceReq(
            provider="custom", url="https://old.example/v1",
            model="old-model", api_key="old-stt"))
        real_save = api._save_secret

        def save(root, slot, value):
            if slot == "voice:tts:custom":
                return False
            return real_save(root, slot, value)

        with patch.object(api, "_save_secret", side_effect=save):
            failed = self._post(
                stt=api.VoiceServiceReq(
                    provider="custom", url="https://new.example/v1",
                    model="new-model", api_key="new-stt"),
                tts=api.VoiceServiceReq(
                    provider="custom", url="https://new.example/v1",
                    model="new-tts", voice="nova", api_key="new-tts"))
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(config.get_voice_config("stt")["url"], "https://old.example/v1")
        self.assertEqual(
            secrets_store.load(self._project_root, "voice:stt:custom"), "old-stt")
        self.assertFalse(
            secrets_store.load(self._project_root, "voice:tts:custom"))

    def test_state_write_failure_returns_error_and_keeps_config(self):
        self._post(stt=api.VoiceServiceReq(
            provider="custom", url="https://old.example/v1", model="old-model"))
        with patch.object(config, "save_state_values", side_effect=OSError("read only")):
            failed = self._post(stt=api.VoiceServiceReq(
                provider="custom", url="https://new.example/v1", model="new-model"))
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(config.get_voice_config("stt")["url"], "https://old.example/v1")

    def test_no_project_rollback_restores_global_key_once(self):
        real_save = api._save_secret
        with patch.object(api, "_project_root_or_error", return_value=None):
            self._post(stt=api.VoiceServiceReq(
                provider="custom", url="https://old.example/v1",
                model="old-model", api_key="old-global"))

            def save(root, slot, value):
                if slot == "voice:tts:custom":
                    return False
                return real_save(root, slot, value)

            with patch.object(api, "_save_secret", side_effect=save):
                failed = self._post(
                    stt=api.VoiceServiceReq(
                        provider="custom", url="https://new.example/v1",
                        model="new-model", api_key="new-global"),
                    tts=api.VoiceServiceReq(
                        provider="custom", url="https://new.example/v1",
                        model="new-tts", voice="nova", api_key="new-tts"))
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(
            secrets_store.load(None, "voice:stt:custom"), "old-global")

    def test_global_secret_failure_does_not_write_project_mirror(self):
        def save(root, _provider, _value):
            return {"ok": root is not None}

        with patch.object(api.secrets_store, "save", side_effect=save) as writer:
            self.assertFalse(api._save_secret(
                self._project_root, "voice:stt:custom", "key"))
        self.assertEqual(writer.call_count, 1)
        self.assertIsNone(writer.call_args.args[0])
        self.assertFalse(
            secrets_store.load(self._project_root, "voice:stt:custom"))

    def test_dual_config_write_failure_rolls_back_keys_and_config(self):
        self._post(stt=api.VoiceServiceReq(
            provider="custom", url="https://old.example/v1",
            model="old-model", api_key="old-stt"))
        with patch.object(config, "save_state_values", side_effect=OSError("read only")):
            failed = self._post(
                stt=api.VoiceServiceReq(
                    provider="custom", url="https://new.example/v1",
                    model="new-model", api_key="new-stt"),
                tts=api.VoiceServiceReq(
                    provider="custom", url="https://new.example/v1",
                    model="new-tts", voice="nova", api_key="new-tts"))
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(config.get_voice_config("stt")["url"], "https://old.example/v1")
        self.assertEqual(config.get_voice_config("tts")["provider"], "env")
        self.assertEqual(
            secrets_store.load(self._project_root, "voice:stt:custom"), "old-stt")
        self.assertFalse(
            secrets_store.load(self._project_root, "voice:tts:custom"))

    def test_secret_read_failure_does_not_delete_or_overwrite_keys(self):
        with patch.object(api.secrets_store, "load_strict", side_effect=OSError("unreadable")), \
                patch.object(api, "_save_secret") as save:
            failed = self._post(stt=api.VoiceServiceReq(
                provider="custom", url="https://new.example/v1",
                model="new-model", api_key="new-key"))
        self.assertEqual(failed.status_code, 500)
        self.assertIn("读取失败", json.loads(failed.body)["error"])
        save.assert_not_called()

    def test_strict_secret_load_surfaces_corrupt_store(self):
        path = secrets_store._secrets_path(None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{bad json", encoding="utf-8")
        with self.assertRaises(ValueError):
            secrets_store.load_strict(None, "voice:stt:custom")

    def test_strict_secret_load_surfaces_dpapi_decryption_failure(self):
        path = secrets_store._secrets_path(None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            'voice:stt:custom': {'ciphertext': 'broken', 'scheme': 'dpapi'},
        }), encoding='utf-8')
        with patch.object(secrets_store, '_dpapi_decrypt', return_value=None):
            with self.assertRaisesRegex(ValueError, 'DPAPI'):
                secrets_store.load_strict(None, 'voice:stt:custom')

    def test_concurrent_voice_config_writes_are_serialized(self):
        real_set = api.set_voice_configs
        guard = threading.Lock()
        active = 0
        max_active = 0

        def slow_set(items):
            nonlocal active, max_active
            with guard:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            try:
                return real_set(items)
            finally:
                with guard:
                    active -= 1

        request = api.VoiceConfigReq(stt=api.VoiceServiceReq(
            provider="custom", url="https://host/v1", model="stt"))
        errors = []

        def run():
            try:
                api._save_voice_config_sync(request)
            except Exception as exc:  # noqa: BLE001 - 线程异常需在主线程断言
                errors.append(exc)

        with patch.object(api, "set_voice_configs", side_effect=slow_set):
            threads = [threading.Thread(target=run) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)
        self.assertEqual(errors, [])
        self.assertEqual(max_active, 1)
        self.assertTrue(all(not thread.is_alive() for thread in threads))

    def test_empty_provider_with_url_is_rejected(self):
        response = self._post(stt=api.VoiceServiceReq(
            provider="", url="https://host/v1", model="m"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(config.get_voice_config("stt")["provider"], "env")

    def test_invalid_environment_url_is_not_configured(self):
        os.environ["DOCMIND_STT_URL"] = "ftp://host/v1"
        effective = config.effective_voice_config("stt")
        self.assertEqual(effective["url"], "")
        self.assertFalse(asyncio.run(api.voice_status_ep())["stt_configured"])

    def test_direct_env_config_with_url_is_rejected(self):
        with self.assertRaises(ValueError):
            config.set_voice_config(
                "stt", provider="env", url="https://host/v1", model="m")

    def test_key_is_scoped_to_its_provider(self):
        self._post(stt=api.VoiceServiceReq(provider="openai",
                                           url="https://api.openai.com/v1",
                                           model="whisper-1", api_key="sk-openai"))
        resp = self._post(stt=api.VoiceServiceReq(
            provider="siliconflow", url="https://api.siliconflow.cn/v1",
            model="FunAudioLLM/SenseVoiceSmall"))
        self.assertTrue(resp["ok"])
        self.assertFalse(resp["stt"]["has_key"],
                         "切服务商时不能把上一家的 Key 带过去")

    def test_cloud_preset_without_key_falls_back_to_browser(self):
        """有地址没 Key 的云端预设等于不可用：configured 必须为 False。

        否则 /api/voice/status 会告诉前端「服务端可用」，前端就不走浏览器
        回退，最终带着空 Authorization 去撞厂商 401。
        """
        resp = self._post(tts=api.VoiceServiceReq(
            provider="openai", url="https://api.openai.com/v1",
            model="gpt-4o-mini-tts", voice="alloy"))
        self.assertTrue(resp["ok"])
        self.assertFalse(resp["tts"]["has_key"])
        self.assertFalse(resp["tts"]["configured"])
        status = asyncio.run(api.voice_status_ep())
        self.assertFalse(status["tts_configured"])
        # custom 端点可能是无 Key 的本地服务，仍按地址判断
        custom = self._post(tts=api.VoiceServiceReq(
            provider="custom", url="http://127.0.0.1:9999/v1",
            model="local-tts", voice="default"))
        self.assertTrue(custom["ok"])
        self.assertTrue(custom["tts"]["configured"])

    def test_status_exposes_local_stt_availability(self):
        # 本机有 Whisper 时，status 必须显式告诉前端，避免误报「回退浏览器」。
        with patch.object(api.audio_transcript, "local_model_available",
                          return_value=True):
            status = asyncio.run(api.voice_status_ep())
        self.assertFalse(status["stt_configured"])
        self.assertTrue(status["stt_local_available"])

        with patch.object(api.audio_transcript, "local_model_available",
                          return_value=False):
            status = asyncio.run(api.voice_status_ep())
        self.assertFalse(status["stt_local_available"])

    def test_transcribe_endpoint_uses_local_whisper_when_no_remote(self):
        # 未配置远程 STT、本机有 Whisper → 走本地转写，返回 stt_local 来源。
        from fastapi.testclient import TestClient
        fake = {"ok": True, "text": "开始游戏", "segments": []}
        with patch.object(api.audio_transcript, "local_model_available",
                          return_value=True), \
                patch.object(api.audio_transcript, "local_transcribe",
                             return_value=fake) as local:
            with TestClient(api.app) as client:
                stt = client.post(
                    "/api/voice/transcribe",
                    files={"file": ("audio.webm", b"audio", "audio/webm")})
        body = stt.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["text"], "开始游戏")
        self.assertEqual(body["source"], "stt_local")
        local.assert_called_once()

    def test_transcribe_endpoint_falls_back_when_local_whisper_fails(self):
        from fastapi.testclient import TestClient
        with patch.object(api.audio_transcript, "local_model_available",
                          return_value=True), \
                patch.object(api.audio_transcript, "local_transcribe",
                             return_value={"ok": False, "error": "本地音频解码为空。"}):
            with TestClient(api.app) as client:
                stt = client.post(
                    "/api/voice/transcribe",
                    files={"file": ("audio.webm", b"audio", "audio/webm")})
        body = stt.json()
        self.assertFalse(body["ok"])
        self.assertEqual(body["fallback"], "browser")


if __name__ == "__main__":
    unittest.main()
