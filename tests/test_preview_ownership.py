"""预览地址的归属校验：地址通、画面真，但不属于本项目 = 假绿灯。

前端 dev 注入 `<meta name="docmind-project" content="<项目指纹>">` 后，
`capture_project_preview` 在拿到本机 url 时用 `owns_port` 校验归属：

* 指纹一致 -> 认领
* 指纹属于另一个项目（另一个 worktree 撞端口）-> 拒绝
* 页面没有指纹（普通项目 / 生产构建）-> 不猜、不误杀，注明无法判归属
"""
from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_runtime import visual_acceptance as V  # noqa: E402
from agent_runtime.visual_acceptance import VisualAcceptanceError  # noqa: E402


def _serve(body: str):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            payload = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def stop() -> None:
        srv.shutdown()
        srv.server_close()

    return srv.server_address[1], stop


def _page(fingerprint: str) -> str:
    return (
        '<!doctype html><html><head>'
        '<meta name="docmind-project" content="%s">'
        '</head><body>ok</body></html>' % fingerprint
    )


def test_matching_fingerprint_is_owned(tmp_path):
    digest = V.project_identity(tmp_path)
    port, stop = _serve(_page(digest))
    try:
        owned, note = V.verify_preview_ownership(tmp_path, "http://127.0.0.1:%d/" % port)
    finally:
        stop()
    assert owned is True, note
    assert "指纹一致" in note, note


def test_another_projects_fingerprint_is_rejected(tmp_path):
    """两个 worktree 撞端口时，页面是别人的指纹 —— 必须拒绝，不是报成功。"""
    port, stop = _serve(_page("ffffffffffff"))
    try:
        owned, note = V.verify_preview_ownership(tmp_path, "http://127.0.0.1:%d/" % port)
    finally:
        stop()
    assert owned is False, "页面上是另一个项目的指纹却认领了 —— 假绿灯"
    assert "另一个项目" in note and "ffffffffffff" in note, note
    assert V.project_identity(tmp_path) in note, note


def test_page_without_fingerprint_is_not_rejected(tmp_path):
    """普通项目 / 生产构建没有注入指纹：不猜归属，但也不误杀。"""
    port, stop = _serve("<html><head><title>plain</title></head></html>")
    try:
        owned, note = V.verify_preview_ownership(tmp_path, "http://127.0.0.1:%d/" % port)
    finally:
        stop()
    assert owned is True, note
    assert "无法判归属" in note, note


def test_capture_fails_fast_on_foreign_fingerprint(tmp_path):
    """行为级接线：截图之前就因归属不符失败，不会去开浏览器拍别人的画面。"""
    port, stop = _serve(_page("ffffffffffff"))
    try:
        try:
            V.capture_project_preview(tmp_path, url="http://127.0.0.1:%d/" % port)
        except VisualAcceptanceError as exc:
            assert "另一个项目" in str(exc), str(exc)
        else:
            raise AssertionError("归属不符却没有失败 —— 它去截了别人的画面")
    finally:
        stop()
