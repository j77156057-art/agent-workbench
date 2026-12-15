"""静态页面与桌面壳：页面入口、试玩产物、桌面宿主登记、场景/运行时桥接。

从 api.py 迁出 24 条路由（顺序与原文件一致）：
- `/api/desktop/host` POST/GET：桌面宿主登记与查询（每项目一个宿主 + 全局兜底桶）；
- `/play/{token}`、`/play/{token}/{file_path:path}`：试玩产物服务（COOP/COEP 头）；
- `/api/fs/scene-tree`、`/api/runtime/*`、`/api/scene/*`、`/api/performance`、`/api/approval`：
  场景树 / 运行时事件 / 受控场景编辑 / 性能采样 / 审批台账的 HTTP 桥；
- `/trace`、`/trace.html`、`/favicon.ico`、`/`：静态页与入口；
- `/api/dev/browser/pages|live|shot`：内置浏览器实况面板；
- `/workbench`、`/workbench.html`：开发工作台页与别名。

行为与迁移前逐字一致：路径、方法、状态码、响应结构、重定向目标不变。
`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用
（`_DESKTOP_HOSTS` / `web_export` / `scene_graph` / `runtime_events` /
`performance_sample` / `approval` / `PROJECT_WEB_DIR` 等），
保证测试对 api 模块属性的 monkeypatch 继续生效
（如 `tests/test_desktop_entry.py` 打桩 `api.PROJECT_WEB_DIR`）。

请求模型（`DesktopHostReq` / `CommandReq` / `SceneOpReq` 等）刻意留在 api.py：
它们被多条其它域路由共用（`api_routes/engine.py` 的 `ctx.CommandReq`），
不属于本域私有。

**注意**：本模块不用 `from __future__ import annotations`。请求体模型的注解写成
`req: ctx.DesktopHostReq`，FastAPI 需要在**定义时**拿到真实类来绑定 body；
延迟求值的字符串注解只能按模块全局名解析，`ctx` 是闭包参数解析不到，
会被当成 query 参数（实测直接 422）。
"""
import os

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

_COOP_HEADERS = {
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Embedder-Policy": "require-corp",
    "Cross-Origin-Resource-Policy": "same-origin",
    # 试玩产物文件名固定（index.pck/index.js 无哈希），重新导出后必须重新验证；
    # no-cache 配合 FileResponse 的 ETag：未变走 304，变了立即拉新。
    "Cache-Control": "no-cache",
}


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def desktop_host_ep(req: ctx.DesktopHostReq):
        # 登记桶**只认显式 project_id**：显式给了就登记到该项目（每项目一个宿主），
        # 否则落到全局默认键（None）。**绝不**用 _request_project_id() 兜底——旧桌面壳只传
        # {hwnd}（无 body project_id），必须稳定登记到全局桶，否则会绑到「登记当刻的当前项目」，
        # 一旦用户切项目，读取路径找不到该宿主 → 生命线（无头 ≡ 旧行为）被破坏。
        # 新桌面壳 / 多窗口模式下由调用方在 body 里显式传 project_id 来登记项目宿主。
        pid = req.project_id or None
        host = int(req.hwnd)
        ctx._DESKTOP_HOSTS[pid] = host
        return {'ok': True, 'host_hwnd': host, 'project_id': pid}

    async def desktop_host_get_ep(project_id: str = ''):
        """桌面宿主信息。浏览器模式下 host_hwnd 为 null，前端据此降级（不显示"自动嵌入"）。

        ``?project_id=`` 可选：查该项目宿主；**项目桶查不到则回落全局桶**（``_desktop_host_for``），
        因此单窗口模式下桌面壳只登记了一次全局宿主，用户切项目后本接口仍返回同一宿主——
        与改造前「查询全局宿主」行为一致（生命线）。不传 ``project_id`` 时按全局桶处理。
        响应附 ``source``（``'project'`` / ``'global'`` / ``'none'``）便于排查宿主来源。
        """
        pid = project_id or None
        host = ctx._desktop_host_for(pid)
        info = {'ok': True, 'host_hwnd': host, 'project_id': pid, 'source': ctx._desktop_host_source(pid),
                'hosts': dict(ctx._DESKTOP_HOSTS)}
        try:
            from desktop_bridge import (client_rect, dpi_awareness, dpi_of, embedded_children,
                                        is_window)
            info['desktop'] = bool(host) and is_window(host)
            info['dpi_awareness'] = dpi_awareness()
            if info['desktop']:
                info['client'] = client_rect(host)
                info['dpi'] = dpi_of(host)
            info['embedded'] = embedded_children()
        except Exception as e:  # noqa: BLE001  桥接层不可用时保持最小响应
            info['desktop'] = False
            info['bridge_error'] = str(e)
        return info

    async def play_file_ep(token: str, file_path: str = "index.html"):
        # 试玩产物服务：token 绑定工程根目录，隔离不同项目；带 COOP/COEP 以启用 SharedArrayBuffer。
        # 浏览器 iframe GET 不会带 X-DocMind-Project，不能依赖 _project_root_or_error() 的当前上下文，
        # 必须按 token 反查 root（导出时缓存 / 项目注册表 + code_root 兜底）。
        root = ctx.web_export.root_for_token(token)
        if not root or token != ctx.web_export.play_token(root):
            return JSONResponse({"ok": False, "error": "未知试玩会话。"}, status_code=404)
        target = ctx.web_export.resolve_play_file(root, file_path)
        if not target:
            return JSONResponse({"ok": False, "error": "文件不存在。"}, status_code=404)
        ext = os.path.splitext(target)[1].lower()
        media = ctx.web_export.PLAY_MIME.get(ext, "application/octet-stream")
        if ext == ".js" and target.endswith(".worker.js"):
            media = "application/javascript; charset=utf-8"
        return FileResponse(target, media_type=media, headers=_COOP_HEADERS)

    async def scene_tree_ep(path: str):
        root = ctx._project_root_or_error()
        return ctx.scene_tree(root, path) if root else {"ok": False, "error": "未配置代码库"}

    async def runtime_events_get_ep(from_ts: str = "", to_ts: str = "", types: str = "", sources: str = "",
                                    keyword: str = "", limit: int = 0, sessions: bool = False):
        """运行时事件检索：支持时间区间、类型/来源多选、关键字与条数上限。"""
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        return ctx.runtime_events(root, None, from_ts=from_ts or None, to_ts=to_ts or None,
                                  types=[x for x in types.split(",") if x],
                                  sources=[x for x in sources.split(",") if x],
                                  keyword=keyword or None, limit=limit or None, with_sessions=sessions)

    async def runtime_sessions_ep(gap: int = 120):
        """把运行时事件按时间间隔切成会话（前端时间线的会话分组）。"""
        root = ctx._project_root_or_error()
        return ctx.runtime_sessions(root, gap) if root else {"ok": False, "error": "未配置代码库"}

    async def runtime_clear_ep(req: ctx.RuntimeClearReq):
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        try:
            return ctx.runtime_clear(root, req.scope)
        except ctx.workbench_fs.FsError as e:
            return ctx.workbench_fs._err(e)

    async def scene_property_ep(req: ctx.ScenePropertyReq):
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        try:
            return ctx.set_scene_property(root, req.path, req.node, req.property, req.value)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def scene_main_ep():
        """项目主场景路径（读 project.godot 的 run/main_scene）——场景画布打开时自动加载用。"""
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        return ctx.main_scene(root)

    async def scene_graph_ep(path: str):
        """场景画布图模型：节点 + 外部引用 + 层级/脚本/实例化边 + 写护栏。"""
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        try:
            return ctx.scene_graph(root, path)
        except ctx.workbench_fs.FsError as e:
            return ctx.workbench_fs._err(e)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def scene_op_ep(req: ctx.SceneOpReq):
        """场景受控编辑。写前过双层沙箱，写后自检，结构非法自动回滚，并回传 undo 描述。"""
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        payload = req.model_dump(exclude={"path", "op"})
        try:
            return ctx.scene_op(root, req.path, req.op, **payload)
        except ctx.workbench_fs.FsError as e:
            return ctx.workbench_fs._err(e)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def runtime_events_post_ep(req: ctx.RuntimeEventsReq):
        root = ctx._project_root_or_error()
        return ctx.runtime_events(root, req.events) if root else {"ok": False, "error": "未配置代码库"}

    async def performance_ep(req: ctx.CommandReq):
        root = ctx._project_root_or_error()
        return (await run_in_threadpool(ctx.performance_sample, root, req.command)) if root else {"ok": False, "error": "未配置代码库"}

    async def approval_ep(req: ctx.ApprovalReq):
        root = ctx._project_root_or_error()
        if not root:
            return {"ok": False, "error": "未配置代码库"}
        # check 模式：仅查询是否已审批，不落记录
        if req.check:
            return {"ok": True, **ctx.approval_status(root, req.action, req.target)}
        return {"ok": True, "approval": ctx.approval(root, req.action, req.user, req.approved, req.target)}

    async def trace_page():
        """trace 查看页（静态 HTML，页面内拉 /api/trace 渲染）。"""
        page = os.path.join(ctx.PROJECT_WEB_DIR, "trace.html")
        if not os.path.isfile(page):
            return JSONResponse({"ok": False, "error": "trace 页面缺失"}, status_code=404)
        return FileResponse(page, media_type="text/html")

    async def trace_html():
        """`/trace.html` 别名 → 307 到 `/trace`（与 `/workbench.html` 同理）。"""
        return RedirectResponse(url="/trace", status_code=307)

    async def favicon():
        """浏览器默认会去根路径要图标；不接这个路由每个页面都留一条 404 噪音。

        图标取自 web/（Vite 会把 frontend/public/ 原样拷进去，所以打包后也在），
        缺失时返回 204 而不是 404——"没有图标"不该被记成错误。
        """
        path = os.path.join(ctx.PROJECT_WEB_DIR, "favicon.ico")
        if os.path.isfile(path):
            return FileResponse(path, media_type="image/x-icon")
        return Response(status_code=204)

    async def index():
        """RAG 问答页（Vite 多页构建产物 web/index.html，由 frontend/ 工程构建）。

        源码态若尚未构建前端，返回明确提示而不是让 FileResponse 抛 500 ——
        空白机器按 README 先起后端、后构建前端时，默认打开的 `/` 会先被访问到。
        """
        page = os.path.join(ctx.PROJECT_WEB_DIR, "index.html")
        if not os.path.isfile(page):
            return JSONResponse(
                {"ok": False, "error": "问答页前端未构建：请先在 frontend/ 目录执行 npm ci && npm run build（或直接运行 启动DocMind.bat）。"},
                status_code=404,
            )
        # 入口 HTML 不带 hash，必须每次回源校验：否则浏览器按启发式缓存可能继续用
        # 旧 HTML，而它引用的旧 assets 已被下一次构建删掉（表现就是黑屏/无样式）。
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    async def browser_pages():
        """当前开着的浏览器会话摘要（公网 + 回环）。

        实况面板先问这个拿到 page id，再按 id 拉帧；没有它就只能等模型在
        对话里报出 id，面板在第一步之前永远是黑的。
        """
        from agent_runtime import page_action
        return JSONResponse({"ok": True, "pages": page_action.live_pages()},
                            headers={"Cache-Control": "no-store"})

    async def browser_live(page: str = ""):
        """内置浏览器的实况采样：最新画面帧 + 当前地址/标题 + 最近动作。

        前端面板轮询这个接口（帧以 base64 放在 JSON 里，按 `frame_version`
        判断要不要换图）。只读，不触发任何页面动作。
        """
        page_id = (page or "").strip()
        if not page_id:
            return JSONResponse({"ok": False, "error": "缺少 page"}, status_code=400,
                                headers={"Cache-Control": "no-store"})
        from agent_runtime import page_action
        try:
            snap = page_action.live_snapshot(page_id)
        except page_action.PageActionError as exc:
            # 会话已关闭不是错误：面板据此收起实况窗，不必让前端弹红条。
            return JSONResponse({"ok": False, "state": "closed", "page": page_id,
                                 "error": str(exc)}, headers={"Cache-Control": "no-store"})
        return JSONResponse(snap, headers={"Cache-Control": "no-store"})

    async def browser_shot(path: str = ""):
        """回放用的截图文件：只允许 `.docmind/page-action/` 下的图片。

        走文件而不是"从活动会话里现取"，这样会话关闭之后流程行里的
        前后缩略图依然能打开 —— 留痕本来就该比会话活得久。
        """
        root = ctx._project_root_or_error()
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库"}, status_code=400)
        relative = (path or "").strip().replace("\\", "/")
        if not relative or relative.startswith("/") or ".." in relative.split("/"):
            return JSONResponse({"ok": False, "error": "非法路径"}, status_code=400)
        if not relative.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            return JSONResponse({"ok": False, "error": "只允许图片"}, status_code=400)
        base = os.path.realpath(os.path.join(root, ".docmind", "page-action"))
        target = os.path.realpath(os.path.join(root, relative))
        try:
            inside = os.path.commonpath([base, target]) == base
        except ValueError:      # 跨盘符
            inside = False
        if not inside or not os.path.isfile(target):
            return JSONResponse({"ok": False, "error": "截图不存在"}, status_code=404)
        media = "image/jpeg" if target.lower().endswith((".jpg", ".jpeg")) else (
            "image/webp" if target.lower().endswith(".webp") else "image/png")
        return FileResponse(target, media_type=media,
                            headers={"Cache-Control": "private, max-age=3600"})

    async def workbench():
        """开发工作台页（Vite 多页构建产物 web/workbench.html，由 frontend/ 工程构建）。

        源码态若尚未执行 npm run build，返回明确提示而不是 500。
        """
        page = os.path.join(ctx.PROJECT_WEB_DIR, "workbench.html")
        if not os.path.isfile(page):
            return JSONResponse(
                {"ok": False, "error": "工作台前端未构建：请先在 frontend/ 目录执行 npm ci && npm run build（或直接运行 启动DocMind.bat）。"},
                status_code=404,
            )
        # 同 `/`：入口 HTML 不哈希，no-cache 让每次导航都回源，避免旧 HTML 粘住旧 assets。
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    async def workbench_html():
        """`/workbench.html` 别名 → 307 到 `/workbench`。

        手写页（web/index.html、web/trace.html）的「代码工作台 →」入口链接用的是
        `/workbench.html`：在纯静态托管（如 IGA Pages）下该文件真实存在、链 `.html`
        才有效；而 FastAPI 服务端只有无后缀路由 `/workbench`。此别名让同一份链接在
        两种托管方式下都能打开，不必改链接、也不破坏静态发布。
        """
        return RedirectResponse(url="/workbench", status_code=307)

    return {
        "desktop_host_ep": desktop_host_ep,
        "desktop_host_get_ep": desktop_host_get_ep,
        "play_file_ep": play_file_ep,
        "scene_tree_ep": scene_tree_ep,
        "runtime_events_get_ep": runtime_events_get_ep,
        "runtime_sessions_ep": runtime_sessions_ep,
        "runtime_clear_ep": runtime_clear_ep,
        "scene_property_ep": scene_property_ep,
        "scene_main_ep": scene_main_ep,
        "scene_graph_ep": scene_graph_ep,
        "scene_op_ep": scene_op_ep,
        "runtime_events_post_ep": runtime_events_post_ep,
        "performance_ep": performance_ep,
        "approval_ep": approval_ep,
        "trace_page": trace_page,
        "trace_html": trace_html,
        "favicon": favicon,
        "index": index,
        "browser_pages": browser_pages,
        "browser_live": browser_live,
        "browser_shot": browser_shot,
        "workbench": workbench,
        "workbench_html": workbench_html,
    }


# 与原 api.py 中的相对注册顺序一致（桌面宿主 → 试玩 → 场景/运行时 → 静态页 → 浏览器面板 → 工作台）。
_ROUTES = [
    ("/api/desktop/host", "POST", "desktop_host_ep"),
    ("/api/desktop/host", "GET", "desktop_host_get_ep"),
    ("/play/{token}", "GET", "play_file_ep"),
    ("/play/{token}/{file_path:path}", "GET", "play_file_ep"),
    ("/api/fs/scene-tree", "GET", "scene_tree_ep"),
    ("/api/runtime/events", "GET", "runtime_events_get_ep"),
    ("/api/runtime/sessions", "GET", "runtime_sessions_ep"),
    ("/api/runtime/clear", "POST", "runtime_clear_ep"),
    ("/api/fs/scene-property", "POST", "scene_property_ep"),
    ("/api/scene/main", "GET", "scene_main_ep"),
    ("/api/scene/graph", "GET", "scene_graph_ep"),
    ("/api/scene/op", "POST", "scene_op_ep"),
    ("/api/runtime/events", "POST", "runtime_events_post_ep"),
    ("/api/performance", "POST", "performance_ep"),
    ("/api/approval", "POST", "approval_ep"),
    ("/trace", "GET", "trace_page"),
    ("/trace.html", "GET", "trace_html"),
    ("/favicon.ico", "GET", "favicon"),
    ("/", "GET", "index"),
    ("/api/dev/browser/pages", "GET", "browser_pages"),
    ("/api/dev/browser/live", "GET", "browser_live"),
    ("/api/dev/browser/shot", "GET", "browser_shot"),
    ("/workbench", "GET", "workbench"),
    ("/workbench.html", "GET", "workbench_html"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配静态页与桌面壳路由族。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["shell"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = ["build_router", "make_handlers"]
