"""MCP 连接器与自装配路由（/api/mcp/*）。

从 api.py 按域迁出：
- 连接器配置 / 探测 / 工具调用 / 能力校验（/api/mcp/servers、probe、tools、call、close、status、
  pending-proposals、catalog/search、capabilities、discover、capabilities/decision）；
- 自装配向导（/api/mcp/autoconnect/*）。

行为与迁移前逐字一致：路径、方法、请求模型字段、响应结构与状态码均未改动，
相对注册顺序保持原样（连接器段在前，自装配段在后）。

依赖注入约定：`ctx` 即 `api` 模块（组合根）。处理器运行期一律经 `ctx.<name>`
动态取用服务/配置（如 `ctx._project_root_or_error`、`ctx.mcp_client`、
`ctx.mcp_capabilities`、`ctx.approval`、`ctx.project_state`），不在此模块静态绑定，
保证测试对 `api` 模块属性的打桩点继续有效。

`make_handlers(ctx)` 返回处理器字典，api.py 借它把同一批函数挂回模块命名空间
（若干测试直接调用 `api.mcp_status_ep()` 等）；`build_router` 只负责按原顺序注册。
"""
from __future__ import annotations

import os

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class McpServerReq(BaseModel):
    key: str
    config: dict


class McpServerKeyReq(BaseModel):
    key: str


class McpProbeReq(BaseModel):
    key: str


class McpDiscoverReq(BaseModel):
    key: str
    web_enabled: bool = False


class McpDirectorySearchReq(BaseModel):
    query: str
    web_enabled: bool = True


class McpCapabilityDecisionReq(BaseModel):
    key: str
    approved: bool = True


class McpCallReq(BaseModel):
    key: str
    name: str
    arguments: dict = {}


class McpAutoConnectSearchReq(BaseModel):
    query: str
    web_enabled: bool = True


class McpAutoConnectProbeReq(BaseModel):
    config: dict


class McpAutoConnectConfirmReq(BaseModel):
    key: str
    config: dict
    user_ack: bool = False


class McpRegisterStartReq(BaseModel):
    key: str
    config: dict
    provider: str


class McpRegisterResumeReq(BaseModel):
    task_id: str


class McpRegisterCommitReq(BaseModel):
    task_id: str
    credentials: dict = {}


class VisionExtractReq(BaseModel):
    image_base64: str


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def mcp_servers_ep():
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        return {"ok": True, "servers": ctx.mcp_client.server_configs(root)}

    async def mcp_pending_proposals_ep():
        """Agent 经 dev_mcp_add 触发审批门、等待用户在设置页一键确认的待装配连接器提案。

        每条含 target（审批绑定哈希）+ key + config（逐字连接参数），前端据此渲染
        『待装配连接器』确认卡片：点确认即调 POST /api/mcp/servers 用相同 config 落盘，
        从而写入 hash 匹配的审批，dev_mcp_add 重试即放行。已放行/过期的不再返回。
        """
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库", "items": []}
        return {"ok": True, "items": ctx.list_mcp_proposals(root)}

    async def mcp_server_save_ep(req: McpServerReq):
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try:
            result = ctx.mcp_client.save_server(root, req.key, req.config)
            # 该端点只由设置页的用户确认操作调用；记录与具体连接参数绑定的
            # 用户审批，使 Agent 后续重试 dev_mcp_add 时不能绕过确认。
            target = ctx._mcp_server_approval_target(req.key, req.config)
            ctx.approval(root, "mcp_server", "workbench-user",
                         approved=True, target=target)
            # 该 target 的待装配提案已被这份逐字相同的配置满足，清理掉避免重复展示。
            ctx.remove_mcp_proposal(root, target)
            return result
        except ctx.mcp_client.MCPError as e: return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def mcp_server_remove_ep(req: McpServerKeyReq):
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try:
            ctx.mcp_client.close_server(root, req.key)
            result = ctx.mcp_client.remove_server(root, req.key)
            ctx.approval(root, "mcp_server", "workbench-user", approved=True, target=req.key)
            return result
        except ctx.mcp_client.MCPError as e: return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def mcp_probe_ep(req: McpProbeReq):
        # stdio 冷启动（uvx 首次构建环境）可能耗时数分钟，放线程池避免阻塞事件循环
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try: return await run_in_threadpool(ctx.mcp_client.probe_server, root, req.key)
        except ctx.mcp_client.MCPError as e: return JSONResponse({"ok": False, "error": str(e)}, status_code=200)

    async def mcp_catalog_search_ep(req: McpDirectorySearchReq):
        root = ctx._project_root_or_error()
        return await run_in_threadpool(
            ctx.mcp_capabilities.search_directory, req.query,
            web_enabled=req.web_enabled, search_fn=ctx.web_search,
            registry_fn=ctx.registry_fn_for(root) if root and req.web_enabled else None,
        )

    async def mcp_capabilities_ep():
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        return ctx.mcp_capabilities.list_capabilities(root)

    async def mcp_discover_ep(req: McpDiscoverReq):
        """生成能力候选；联网结果仅作为来源，候选不会自动进入路由。"""
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try:
            return await run_in_threadpool(
                ctx.mcp_capabilities.discover, root, req.key,
                web_enabled=req.web_enabled, search_fn=ctx.web_search,
            )
        except ctx.mcp_client.MCPError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=200)

    async def mcp_capability_decision_ep(req: McpCapabilityDecisionReq):
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        result = ctx.mcp_capabilities.approve(root, req.key, req.approved)
        if req.approved and result.get("ok"):
            # 能力路由的用户点击是 Agent 自助装配流程的第二道确认门。
            ctx.approval(root, "mcp_capability", "workbench-user", approved=True, target=req.key)
        return result

    async def mcp_tools_ep(key: str):
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try: return await run_in_threadpool(ctx.mcp_client.list_tools, root, key)
        except ctx.mcp_client.MCPError as e: return JSONResponse({"ok": False, "error": str(e)}, status_code=200)

    async def mcp_call_ep(req: McpCallReq):
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try:
            return await run_in_threadpool(ctx.mcp_client.call_tool, root, req.key, req.name, req.arguments)
        except ctx.mcp_client.MCPError as e: return JSONResponse({"ok": False, "error": str(e)}, status_code=200)

    async def mcp_close_ep(req: McpServerKeyReq):
        """断开一个已连接的服务器（仅关闭长驻会话，保留配置；HTTP 无状态服务无会话可关）。"""
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try:
            return ctx.mcp_client.close_server(root, req.key)
        except ctx.mcp_client.MCPError as e: return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def mcp_status_ep():
        """返回当前有活跃（已连接并保持）会话的服务器 key 列表，供前端反映真实连接状态。"""
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        return {"ok": True, "active": ctx.mcp_client.active_servers(root)}

    async def mcp_autoconnect_search_ep(req: McpAutoConnectSearchReq):
        """搜索→抓官方正文→抽取→校验，返回候选（不执行、不写盘）。

        web_enabled=False 时不联网：不传 search_fn/fetch_fn/registry_fn，管线仅走离线路径
        （当前会返回空候选 + 说明），绝不因用户关了联网还去请求网络。
        web_enabled=True 时优先查官方 Registry（自主发现主路径），再回落精选索引 / 联网抓取。
        """
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        if req.web_enabled:
            return await run_in_threadpool(
                ctx.auto_connect_pipeline, root, req.query,
                search_fn=ctx.web_search, fetch_fn=ctx.web_fetch,
                registry_fn=ctx.registry_fn_for(root),
            )
        return await run_in_threadpool(ctx.auto_connect_pipeline, root, req.query)

    async def mcp_autoconnect_probe_ep(req: McpAutoConnectProbeReq):
        """临时进程 initialize + tools/list，用毕即关（受控命令，已通过 R3/R4/R8）。"""
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try: return await run_in_threadpool(ctx.probe_candidate, root, req.config)
        except ctx.mcp_client.MCPError as e:
            msg = str(e)
            # 试连 404：多为 registry 收录条目失效（服务下线/地址变更），给可行动提示而非裸状态码。
            if "404" in msg or "端点不存在" in msg:
                url = (req.config or {}).get("url") or ""
                msg = (f"连接地址返回 404，连接失败。该端点可能已下线或地址已变更"
                       f"{('（' + url + '）') if url else ''}。"
                       f"建议换一个候选，或在下方「手动添加连接器」填入正确的连接地址/命令。")
            return {"ok": True, "probe_ok": False, "tools": [], "error": msg}

    async def mcp_autoconnect_confirm_ep(req: McpAutoConnectConfirmReq):
        """写盘闸门：必须 user_ack=True 才写 .docmind_mcp.json。"""
        root = ctx._project_root_or_error()
        if not root: return JSONResponse({"ok": False, "error": "未配置代码库"}, status_code=400)
        if not req.user_ack:
            return JSONResponse({"ok": False, "error": "写入 .docmind_mcp.json 需显式确认"}, status_code=400)
        # 候选层元数据（provenance/command_unresolved）不入库，避免污染 .docmind_mcp.json
        _meta = ("provenance", "command_unresolved", "trust", "validation_errors")
        clean = {k: v for k, v in (req.config or {}).items() if k not in _meta}
        try: return await run_in_threadpool(ctx.mcp_client.save_server, root, req.key, clean)
        except ctx.mcp_client.MCPError as e: return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def mcp_autoconnect_register_start_ep(req: McpRegisterStartReq):
        """起浏览器代管注册后台任务，返 task_id + tier（L0/L1/L2）。"""
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        try: return await run_in_threadpool(ctx.browser_register, root, req.key, req.config, req.provider)
        except ctx.AutoConnectError as e: return {"ok": False, "tier": "L2", "error": str(e)}

    async def mcp_autoconnect_register_status_ep(task_id: str):
        """L1 轮询当前档/态/用户提示/resume_token。"""
        path = ctx.project_state.path(os.getcwd(), "autoconnect_sessions.json", legacy=".docmind_autoconnect_sessions.json")
        data = {}
        if os.path.exists(path):
            try:
                data = await run_in_threadpool(ctx._read_json_file, path)
            except Exception: data = {}
        return {"ok": True, **data.get(task_id, {})}

    async def mcp_autoconnect_register_resume_ep(req: McpRegisterResumeReq):
        """L1 用户点「继续」后续跑：复用 live context / 按 context_dir 重开 → 回 L0 判定。

        返回 {ok, task_id, tier, status, user_prompt?, url?, step?, error?}。
        """
        try: return await run_in_threadpool(ctx.register_resume, req.task_id)
        except ctx.AutoConnectError as e: return {"ok": False, "task_id": req.task_id, "tier": "L2", "error": str(e)}

    async def mcp_autoconnect_register_commit_ep(req: McpRegisterCommitReq):
        """把用户回填 / L1 捕获的凭证写入 secrets_store（不落明文），返回已存 provider 列表。"""
        root = ctx._project_root_or_error()
        if not root: return JSONResponse({"ok": False, "error": "未配置代码库"}, status_code=400)
        try:
            return await run_in_threadpool(ctx.register_commit, root, req.task_id, req.credentials)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    async def mcp_autoconnect_vision_extract_ep(req: VisionExtractReq):
        """视觉读图提参：图→vision 观察文本→parse+信任闸门（同规则，绝不因来自图片放行）。"""
        root = ctx._project_root_or_error()
        if not root: return {"ok": False, "error": "未配置代码库"}
        return await run_in_threadpool(ctx.vision_extract_params, req.image_base64, root)

    return {
        "mcp_servers_ep": mcp_servers_ep,
        "mcp_pending_proposals_ep": mcp_pending_proposals_ep,
        "mcp_server_save_ep": mcp_server_save_ep,
        "mcp_server_remove_ep": mcp_server_remove_ep,
        "mcp_probe_ep": mcp_probe_ep,
        "mcp_catalog_search_ep": mcp_catalog_search_ep,
        "mcp_capabilities_ep": mcp_capabilities_ep,
        "mcp_discover_ep": mcp_discover_ep,
        "mcp_capability_decision_ep": mcp_capability_decision_ep,
        "mcp_tools_ep": mcp_tools_ep,
        "mcp_call_ep": mcp_call_ep,
        "mcp_close_ep": mcp_close_ep,
        "mcp_status_ep": mcp_status_ep,
        "mcp_autoconnect_search_ep": mcp_autoconnect_search_ep,
        "mcp_autoconnect_probe_ep": mcp_autoconnect_probe_ep,
        "mcp_autoconnect_confirm_ep": mcp_autoconnect_confirm_ep,
        "mcp_autoconnect_register_start_ep": mcp_autoconnect_register_start_ep,
        "mcp_autoconnect_register_status_ep": mcp_autoconnect_register_status_ep,
        "mcp_autoconnect_register_resume_ep": mcp_autoconnect_register_resume_ep,
        "mcp_autoconnect_register_commit_ep": mcp_autoconnect_register_commit_ep,
        "mcp_autoconnect_vision_extract_ep": mcp_autoconnect_vision_extract_ep,
    }


# 路由表按原 api.py 注册顺序排列（连接器段在前，自装配段在后）。
_ROUTES = [
    ("/api/mcp/servers", "GET", "mcp_servers_ep"),
    ("/api/mcp/pending-proposals", "GET", "mcp_pending_proposals_ep"),
    ("/api/mcp/servers", "POST", "mcp_server_save_ep"),
    ("/api/mcp/servers/remove", "POST", "mcp_server_remove_ep"),
    ("/api/mcp/probe", "POST", "mcp_probe_ep"),
    ("/api/mcp/catalog/search", "POST", "mcp_catalog_search_ep"),
    ("/api/mcp/capabilities", "GET", "mcp_capabilities_ep"),
    ("/api/mcp/discover", "POST", "mcp_discover_ep"),
    ("/api/mcp/capabilities/decision", "POST", "mcp_capability_decision_ep"),
    ("/api/mcp/tools", "GET", "mcp_tools_ep"),
    ("/api/mcp/call", "POST", "mcp_call_ep"),
    ("/api/mcp/close", "POST", "mcp_close_ep"),
    ("/api/mcp/status", "GET", "mcp_status_ep"),
    ("/api/mcp/autoconnect/search", "POST", "mcp_autoconnect_search_ep"),
    ("/api/mcp/autoconnect/probe", "POST", "mcp_autoconnect_probe_ep"),
    ("/api/mcp/autoconnect/confirm", "POST", "mcp_autoconnect_confirm_ep"),
    ("/api/mcp/autoconnect/register/start", "POST", "mcp_autoconnect_register_start_ep"),
    ("/api/mcp/autoconnect/register/status", "GET", "mcp_autoconnect_register_status_ep"),
    ("/api/mcp/autoconnect/register/resume", "POST", "mcp_autoconnect_register_resume_ep"),
    ("/api/mcp/autoconnect/register/commit", "POST", "mcp_autoconnect_register_commit_ep"),
    ("/api/mcp/autoconnect/vision/extract", "POST", "mcp_autoconnect_vision_extract_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配 MCP 路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["mcp"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "McpAutoConnectConfirmReq",
    "McpAutoConnectProbeReq",
    "McpAutoConnectSearchReq",
    "McpCallReq",
    "McpCapabilityDecisionReq",
    "McpDirectorySearchReq",
    "McpDiscoverReq",
    "McpProbeReq",
    "McpRegisterCommitReq",
    "McpRegisterResumeReq",
    "McpRegisterStartReq",
    "McpServerKeyReq",
    "McpServerReq",
    "VisionExtractReq",
    "build_router",
    "make_handlers",
]
