"""视觉 HTTP 端点（不含 WebSocket 网关）。

从 api.py 迁出 5 条非 WebSocket 视觉端点：
- `/api/vision/realtime-status`（连接前模式说明）与 `/api/vision/realtime/status`（只读时间线/指标）；
- `/api/vision/desktop-frame`（原生桌面帧，内存编码）；
- `/api/vision/locate-click` 与 `/api/vision/execute-click`（一次性视觉提案 + 审批后执行）。

**WebSocket 网关 `/api/vision/live-stream` 与 `/api/vision/video|frame` 已迁到
`api_routes/vision_live.py`**（与本模块同属视觉族，注册顺序保持原样）。

行为与迁移前逐字一致：路径、方法、状态码、响应结构不变。
`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用
（`realtime_bridge` / `_http_origin_allowed` / `_vision_action_project` / `visual_click` 等），
保证测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def realtime_vision_status_ep():
        """Describe the configured realtime mode before a WebSocket session starts."""
        from agent_runtime.realtime_provider import describe, resolve

        catalog = describe()
        configured = str(catalog.get("configured") or "")
        resolved = resolve(configured) if configured else {
            "ok": False,
            "reason": "未配置原生实时模型",
            "degraded_to": "sampled-frames",
        }
        native_available = bool(resolved.get("ok"))
        mode = "native-realtime" if native_available else "sampled-frames"
        limitations = ([
            "当前会话会把音频和视频交给原生实时模型；真实设备联验仍需确认厂商事件和打断语义。",
            "模型连接失败时自动降级为兼容抽帧模式。",
        ] if native_available else [
            "当前只处理最新视频帧，不提供原生音频流回复。",
            "视频持续播放与 AI 画面理解是两条独立链路，理解结果可能晚于画面。",
            "原生实时模型不可用时继续使用兼容抽帧模式。",
        ])
        return {
            "ok": True,
            "mode": mode,
            "mode_label": "原生实时" if native_available else "兼容抽帧",
            "mode_reason": ("已配置原生 provider；最终会话模式以 hello.ok 返回值为准。"
                            if native_available else str(resolved.get("reason") or "未配置原生实时模型")),
            "native_provider": configured or None,
            "native_available": native_available,
            "native_reason": "" if resolved.get("ok") else str(resolved.get("reason") or "不可用"),
            "limitations": limitations,
        }

    async def realtime_status(project_id: str = ""):
        """R5/R10 的只读状态：多模态时间线与性能指标。

        只读、无副作用。`project_id` 为空时只回进程级视图（时间线项目列表与指标）。

        **模式不在这里报**：模式只有两个来源，`/api/vision/realtime-status`（R13，连接前）
        与每次会话的 `hello.ok.mode`（R4，连接后）。本端点再报一份会产生互相矛盾的 mode。
        """
        return JSONResponse(ctx.realtime_bridge.status_snapshot(project_id))

    async def capture_live_desktop_frame(payload: dict | None = None):
        """持续视觉观察的原生桌面帧入口，内存编码，不污染项目截图目录。"""
        target = str((payload or {}).get("target") or "embedded").strip().lower()
        if target not in {"embedded", "foreground"}:
            return JSONResponse({"ok": False, "error": "target 只能是 embedded 或 foreground。"}, status_code=400)
        # 严格项目隔离：调用方（如桌面视觉复验）要求只抓本项目登记的嵌入宿主，
        # 缺宿主时必须明确无画面，绝不静默回退到遗留默认宿主而造成跨项目串画面。
        strict_project = bool((payload or {}).get("strict_project"))
        try:
            import screen_capture
            pid = ctx._request_project_id() or None
            frame = await run_in_threadpool(
                screen_capture.grab_embedded, pid, strict_project=strict_project) if target == "embedded" else await run_in_threadpool(
                    screen_capture.grab_foreground)
            source = "embedded" if target == "embedded" else "foreground"
            # 浏览器模式没有桌面宿主：引擎以独立窗口跑，grab_embedded 抓不到。
            # 直接报错会让"让 AI 观察当前画面 / 桌面视觉复验"看不见刚起的引擎，
            # 而退回前台又会截到聊天应用。所以回退到**本项目自己启动的引擎独立窗口**
            # （与 game_screenshot 共用 game_workbench.engine_window_frame 这条生命线）。
            # strict_project 时不回退：调用方明确只要登记过的嵌入宿主，宁可无画面也不串窗。
            if frame is None and target == "embedded" and not strict_project:
                root = ctx._project_root_for(pid) if pid else ""
                hit = await run_in_threadpool(ctx._engine_window_frame_safe, root)
                if hit:
                    frame, _title = hit
                    source = "engine"
            if not frame:
                return {"ok": False, "error": "当前没有可捕获的目标窗口，请启动并嵌入项目窗口，或使用屏幕共享。"}
            raw, width, height, _ = frame
            image = await run_in_threadpool(screen_capture.encode_frame, raw, width, height)
            if not image:
                return {"ok": False, "error": "桌面帧编码失败。"}
            return {"ok": True, "image": image, "target": target, "source": source,
                    "captured_at": datetime.now().isoformat(timespec="seconds")}
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"桌面画面捕获失败：{type(exc).__name__}: {str(exc)[:240]}"}, status_code=502)

    async def locate_click_ep(request: Request, payload: dict | None = None):
        """让视觉模型在嵌入窗口里定位一个可点击目标，产出**一次性**提案。

        本端点只定位、不点击。执行走 `/api/vision/execute-click`，审批后用同一提案重试。
        捕获用 `strict_project`：点错窗口的代价远高于「找不到窗口」，所以这里绝不
        回退到遗留默认宿主。

        实现本体在 `agent_runtime/visual_click.py` —— agent 工具（`vision_locate_click`）
        与本端点共用同一份实现，所以「UI 定位的提案」与「模型定位的提案」是同一种东西，
        谁都能执行；改一处逻辑不会让另一处悄悄过期。
        """
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        pid, error = ctx._vision_action_project(request)
        if error:
            return JSONResponse({"ok": False, "error": error}, status_code=400)
        body = payload if isinstance(payload, dict) else {}
        description = str(body.get("description") or "").strip()[:200]
        if not description:
            return JSONResponse({"ok": False, "error": "description 不能为空。"}, status_code=400)
        goal = str(body.get("goal") or "").strip()[:200]
        try:
            result = await run_in_threadpool(
                ctx.visual_click.locate, pid, description=description, goal=goal)
        except Exception as exc:  # noqa: BLE001 - 视觉/编码失败都要变成可读错误
            return JSONResponse(
                {"ok": False, "error": f"定位失败：{type(exc).__name__}: {str(exc)[:200]}"}, status_code=502)
        if not result.get("ok"):
            return JSONResponse({"ok": False, "error": result.get("error") or "定位失败。"},
                                status_code=int(result.get("status") or 400))
        return result

    async def execute_click_ep(request: Request, payload: dict | None = None):
        """审批后执行一次性视觉提案；客户端 confirmed 不再是授权凭据。

        strict/user/model 统一走 execute_desktop_action。pending 返回 202 和稳定 ticket，
        批准后用同一 proposal_id 重试；终态按 ticket 幂等，视觉 used 再兜住单次执行。
        """
        if not ctx._http_origin_allowed(request):
            return JSONResponse({"ok": False, "error": "请求来源不被允许。"}, status_code=403)
        pid, error = ctx._vision_action_project(request)
        if error:
            return JSONResponse({"ok": False, "error": error}, status_code=400)
        body = payload if isinstance(payload, dict) else {}
        proposal_id = str(body.get("proposal_id") or "").strip()
        root = ctx._project_root_or_error()
        from agent_runtime.enterprise_sandbox import execute_desktop_action
        try:
            from agent_runtime.tools import stage_origin_root
            ledger_root = stage_origin_root() or root
        except Exception:
            ledger_root = root
        ticket_id = "vision-" + proposal_id

        async def run_boundary():
            return await run_in_threadpool(
                execute_desktop_action,
                root=ledger_root, channel="vision", action="click", target="embedded",
                details=ctx.visual_click.execution_details(proposal_id), ticket=ticket_id,
                executor=lambda: ctx.visual_click.execute(
                    pid, root, proposal_id=proposal_id, confirmed=True, gate=False,
                    approval_actor="desktop_boundary"))

        try:
            result = await run_boundary()
            if result.get("renewal_required"):
                renewal = result
                # 旧 strict 批准已消费；用包含 renewal 的新摘要重新签票，不能直接点击。
                result = await run_boundary()
                result = {**result, "renewed": True, "renewal": renewal["renewal"],
                          "renewal_message": renewal["message"]}
        except Exception as exc:  # noqa: BLE001
            return JSONResponse(
                {"ok": False, "error": f"点击失败：{type(exc).__name__}: {str(exc)[:200]}"}, status_code=502)
        if result.get("approval_required"):
            return JSONResponse({**result, "ok": False, "state": "pending", "pending": True,
                                 "ticket_id": ticket_id, "proposal_id": proposal_id,
                                 "executed": False, "result": None}, status_code=202)
        if not result.get("ok"):
            return JSONResponse({**result, "state": "error", "pending": False,
                                 "ticket_id": ticket_id}, status_code=int(result.get("status") or 400))
        return {**result, "state": "completed", "pending": False, "ticket_id": ticket_id}

    return {
        "realtime_vision_status_ep": realtime_vision_status_ep,
        "realtime_status": realtime_status,
        "capture_live_desktop_frame": capture_live_desktop_frame,
        "locate_click_ep": locate_click_ep,
        "execute_click_ep": execute_click_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/vision/realtime-status", "GET", "realtime_vision_status_ep"),
    ("/api/vision/realtime/status", "GET", "realtime_status"),
    ("/api/vision/desktop-frame", "POST", "capture_live_desktop_frame"),
    ("/api/vision/locate-click", "POST", "locate_click_ep"),
    ("/api/vision/execute-click", "POST", "execute_click_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配视觉 HTTP 路由族（持续视觉/实时网关见 api_routes/vision_live.py）。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["vision"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = ["build_router", "make_handlers"]
