"""端口归属：`通不通` 不足以证明「这个端口上跑的是我的项目」。

## 真事故

5173 上站着**另一个 worktree 项目**的 vite，于是 `preview_project`
拍到了**别人的画面**并报成功 —— 一个假绿灯。

而 `probe()` 只判「端口通不通、能不能应答」。通不通与归属是两件事。

端口漂移让这件事更容易发生：vite 撞了 5173 会自动挪到 5174，于是日志里有多行
地址、第一个是死的。模型若照着一个**写死**的端口去访问，撞上的可能是任何服务。

## 判据

`owns_port(port, markers=...)`：页面上有没有调用方给的项目指纹。

**没给标记时不做归属判断**，只返回「无法判归属」—— 不猜。宁可让调用方多传
一个标记，也不要静默把别人的服务认成自己的：那是**假绿灯**，比报错更难发现。

## 与漂移契约的关系

**这一族不动漂移契约。** `parse_port_hint` 的「取最后一个」、漂移用例
（5173 -> 5174）、变异电池里的 5173 fallback，全部原样保留 ——
那套机制的存在理由是「vite 会漂移」，与「谁在那个端口上」是两个问题。
"""
from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent_runtime import dev_server as D  # noqa: E402


def _serve(body: str):
    """起一个只回固定 body 的本机服务，返回 (端口, 关停函数)。"""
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
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    def stop() -> None:
        # `shutdown()` 只停循环，**不关监听套接字**；不调 server_close 的话那个
        # 已绑定的 socket 会活到 gc，留一条 `unclosed <socket.socket … laddr=(…)>`。
        srv.shutdown()
        srv.server_close()

    return srv.server_address[1], stop


def test_it_recognises_a_matching_marker():
    port, stop = _serve("<html><title>workbench</title></html>")
    try:
        ok, why = D.owns_port(port, markers=["workbench"])
    finally:
        stop()
    assert ok is True, why
    assert "workbench" in why


def test_it_rejects_a_page_without_the_marker():
    """反向守卫：别人的服务即使正常应答，也不认领。

    这是本条守卫存在的全部理由 —— 「通不通」被误当成「是我的」。
    """
    port, stop = _serve("<html><title>another-project</title></html>")
    try:
        ok, why = D.owns_port(port, markers=["workbench"])
    finally:
        stop()
    assert ok is False, (
        "页面上没有我的标记却认领了 —— 这正是那个假绿灯事故"
    )
    assert "another-project" in why, why


def test_without_markers_it_refuses_to_guess():
    """反向守卫：没给标记时**不猜**，如实说「无法判归属」。

    宁可返回「不知道」，也不要把别人的服务认成自己的。
    """
    port, stop = _serve("<html>hi</html>")
    try:
        ok, why = D.owns_port(port)
    finally:
        stop()
    assert ok is False, "没给标记却下了归属结论"
    assert "无法判归属" in why, why


def test_a_dead_port_is_not_owned():
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    dead = s.getsockname()[1]
    s.close()
    ok, why = D.owns_port(dead, markers=["workbench"])
    assert ok is False, why


def test_it_is_wired_into_preview_ownership():
    """守卫：`owns_port` 必须真的接在预览链路上，而不是躺在模块里。

    它曾经没有生产调用点 —— 不是忘了接线，而是页面里没有只属于本项目的
    指纹（`docs/known-defect-port-ownership-has-no-fingerprint.md`）。
    前端 `frontend/projectIdentity.ts` 在 dev 注入 `<meta name="docmind-project">`
    后，由 `visual_acceptance.verify_preview_ownership()` 接入。

    用 **AST** 判断而不是正则/逐行：只有 `Call` 节点算调用，注释与散文里的
    `owns_port()` 不会造成误判。
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    found = []
    # 用 **AST** 而不是正则或逐行形态判断。
    #
    # 前两版都栽在同一个地方：
    #   1) 正则 `(?<![\w.])owns_port\s*\(` 的 `.` 否定断言把 `dev_server.owns_port(...)`
    #      整个排除 —— 它**从来没匹配过任何真实调用**，而我当时用**无效变异**
    #      （插在 docstring 里的语句，语法合法但永���执行）验出「7 passed」，
    #      误以为守卫有效。
    #   2) 放开前导 `模块.` 后逐行排除 docstring —— 结果又把
    #      「要判归属用 `owns_port()`」这句散文算成调用。
    #
    # AST 没有这些歧义：只有 `Call` 节点是调用，字符串里的散文根本不是。
    import ast as _ast

    path = root / "agent_runtime" / "visual_acceptance.py"
    tree = _ast.parse(path.read_text(encoding="utf-8"))
    for node in _ast.walk(tree):
        if not isinstance(node, _ast.Call):
            continue
        func = node.func
        name = getattr(func, "attr", None) or getattr(func, "id", None)
        if name == "owns_port":
            found.append("%s:%d" % (path.name, node.lineno))
    assert found, (
        "owns_port 没有生产调用点 —— 归属校验又断线了："
        "地址通、但不是本项目时仍会拍到别人的画面并报成功（假绿灯）")


def test_project_fingerprint_matches_the_frontend_contract():
    """指纹必须与前端用同一套归一化：正斜杠 + Windows 小写。"""
    import hashlib
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    raw = str(root.resolve()).replace("\\", "/")
    if sys.platform == "win32":
        raw = raw.lower()
    expected = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    assert D.project_fingerprint(root) == expected
    assert len(expected) == 12
    if sys.platform == "win32":
        variant = str(root).replace("\\", "/").lower()
        assert D.project_fingerprint(variant) == expected, "大小写/斜杠写法不该改变指纹"
    assert D.project_fingerprint(root) != D.project_fingerprint(root / "sub")


def test_page_project_marker_reads_the_meta_tag():
    digest = "0123456789ab"
    port, stop = _serve(
        '<html><head><meta name="docmind-project" content="%s"></head></html>' % digest)
    try:
        marker, err = D.page_project_marker(port)
    finally:
        stop()
    assert err == "", err
    assert marker == digest


def test_page_project_marker_is_empty_when_page_has_no_marker():
    port, stop = _serve("<html><head><title>plain project</title></head></html>")
    try:
        marker, err = D.page_project_marker(port)
    finally:
        stop()
    assert err == "", err
    assert marker == ""


def test_probe_still_only_answers_reachability():
    """**记录边界**：`probe()` 仍然只判「通不通」，它没有被改成判归属。

    有意如此：改它会动到既有契约（`dev_server` 的多处消费点按「通不通」用）。
    归属判断是**新增能力**，走 `owns_port()`。
    """
    import inspect

    doc = inspect.getdoc(D.probe) or ""
    assert "不判" in doc and "owns_port" in doc, (
        "probe 的文档应当明说它不判归属、判归属用 owns_port —— "
        "否则下一个人会以为 probe 已经足够"
    )


# --------------------------------------------------------------------------
# 漂移契约不许被这次改动碰到
# --------------------------------------------------------------------------

def test_the_drift_contract_is_untouched():
    """反向守卫：`parse_port_hint` 仍取**最后一个**匹配。

    那是另一族问题（「vite 会漂移」），与归属判断无关。这次不该顺手动它 ——
    它的用例（`test_it_takes_the_last_one_when_the_port_moved`）与变异电池
    都钉着这个行为。
    """
    assert D.parse_port_hint(
        "  ➜  Local:   http://127.0.0.1:5173/\n"
        "  ➜  Network: http://127.0.0.1:5174/\n") == 5174