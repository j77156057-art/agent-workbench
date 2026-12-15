"""分区开发（Region-based Development）路由。

从 api.py 按域迁出，覆盖三类端点：
- 分区初始化与可视化（/api/init_regions、/api/regions*、/api/region_git/*）；
- Agent 研判与应用（/api/propose_regions、/api/apply_regions、/api/add_region）；
- 分区开发 2.0（契约校验 / 索引重算 / 单区校验 / 跨区提交 / 变更集 / 素材与 bug 台账）。

行为与迁移前逐字一致：路径、方法、请求模型字段、响应结构与状态码不变；
相对注册顺序保持原样。`ctx` 即 `api` 模块，处理器运行期一律经 `ctx.<name>`
动态取用服务与配置（含 `ctx.get_runtime` / `ctx.CODE_ROOT` / `ctx.set_runtime`
及 regions 域函数），保留既有测试对 api 模块属性的打桩点。
"""
from __future__ import annotations

import json
import os

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class CreateRegionReq(BaseModel):
    key: str


class ApplyRegionsReq(BaseModel):
    regions: list


class AddRegionReq(BaseModel):
    key: str
    dir: str = ""
    name: str = ""
    desc: str = ""
    access: str = ""
    depends_on: list = []
    exports: list = []


class RegionReq(BaseModel):
    region: str


class RegionCommitReq(BaseModel):
    region: str
    message: str = "docmind: update"


class AssetReq(BaseModel):
    asset_id: str = ""
    path: str = ""
    consumer_region: str = ""
    type: str = ""
    license: str = ""
    tags: str = ""


class BugReq(BaseModel):
    error: str = ""
    exception: str = ""
    traceback: str = ""
    source_region: str = ""
    reproduction: str = ""
    severity: str = "error"
    title: str = ""


class BugStatusReq(BaseModel):
    bug_id: str
    status: str


class CommitAllReq(BaseModel):
    message: str = "docmind: update"


class RollbackReq(BaseModel):
    changeset: str


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def init_regions_ep():
        ok, msg = await run_in_threadpool(ctx.init_regions)
        if not ok:
            return JSONResponse({"ok": False, "error": msg}, status_code=400)
        # 把分区契约（DOCMIND_RULES.md）重新注入运行时，使 Agent 立即按分区约束工作
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if root:
            rules = await run_in_threadpool(ctx.load_project_rules, os.path.abspath(root))
            ctx.set_runtime("project_rules", rules)
        return {"ok": True, "message": msg,
                "regions": await run_in_threadpool(ctx.list_regions)}

    async def regions_ep():
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        return {"code_root": root, "regions": await run_in_threadpool(ctx.list_regions)}

    async def create_region_ep(req: CreateRegionReq):
        """分区可视化一键创建：为缺失分区补建目录 + 声明的导出接口桩/README。"""
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, detail = await run_in_threadpool(ctx.scaffold_region, root, req.key.strip())
        if not ok:
            return JSONResponse({"ok": False, "error": detail}, status_code=400)
        return {"ok": True, **detail, "regions": await run_in_threadpool(ctx.list_regions)}

    async def fill_exports_ep(req: CreateRegionReq):
        """分区可视化补齐导出桩：为已存在但缺导出文件的分区生成缺失桩文件。"""
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, detail = await run_in_threadpool(ctx.fill_region_exports, root, req.key.strip())
        if not ok:
            return JSONResponse({"ok": False, "error": detail}, status_code=400)
        return {"ok": True, **detail, "regions": await run_in_threadpool(ctx.list_regions)}

    async def region_git_ep(region: str):
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root: return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, data = await run_in_threadpool(ctx.region_git_info, root, region)
        return {"ok": ok, **data}

    async def propose_regions_ep():
        """依据真实代码库结构研判分区方案（默认 8 区仅作初始建议）。"""
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        res = await run_in_threadpool(ctx.propose_regions, root)
        if not res.get("ok"):
            return JSONResponse({"ok": False, "error": res.get("error", "研判失败")}, status_code=400)
        return {"ok": True, **res}

    async def apply_regions_ep(req: ApplyRegionsReq):
        """应用 Agent 研判后的自定义分区方案：写入 regions.json 并初始化（建目录/每区 git/规则）。"""
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, msg = await run_in_threadpool(ctx.init_regions, root, req.regions)
        if not ok:
            if isinstance(msg, dict) and msg.get("blocked"):
                return JSONResponse({"ok": False, **msg}, status_code=403)
            return JSONResponse({"ok": False, "error": msg}, status_code=400)
        # 把新分区契约（DOCMIND_RULES.md）重新注入运行时，使 Agent 立即按新分区约束工作
        rules = await run_in_threadpool(ctx.load_project_rules, os.path.abspath(root)) if root else ""
        ctx.set_runtime("project_rules", rules)
        return {"ok": True, "message": msg,
                "regions": await run_in_threadpool(ctx.list_regions)}

    async def add_region_ep(req: AddRegionReq):
        """向现有分区配置追加（或覆盖同名）一个分区，并立即初始化。"""
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        cur = ctx.load_region_config(root)
        new_r = {
            "key": req.key,
            "dir": (req.dir or req.key).strip("/\\").replace("\\", "/"),
            "name": req.name or req.key,
            "desc": req.desc,
            "access": req.access,
            "depends_on": req.depends_on or [],
            "exports": req.exports or [],
            "verify": "",
        }
        cur = [r for r in cur if (r.get("key") or "") != req.key]
        cur.append(new_r)
        ok, msg = await run_in_threadpool(ctx.init_regions, root, cur)
        if not ok:
            if isinstance(msg, dict) and msg.get("blocked"):
                return JSONResponse({"ok": False, **msg}, status_code=403)
            return JSONResponse({"ok": False, "error": msg}, status_code=400)
        rules = await run_in_threadpool(ctx.load_project_rules, os.path.abspath(root)) if root else ""
        ctx.set_runtime("project_rules", rules)
        return {"ok": True, "message": msg,
                "regions": await run_in_threadpool(ctx.list_regions)}

    async def verify_contracts_ep():
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        r = await run_in_threadpool(ctx.verify_contracts, root)
        return {"ok": r["ok"], "errors": r["errors"], "graph": r["graph"]}

    async def rebuild_index_ep():
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, msg = await run_in_threadpool(ctx.rebuild_dev_index, root)
        return {"ok": ok, "message": msg}

    async def dev_asset_get_ep(req: AssetReq):
        fields = req.model_dump() if hasattr(req, "model_dump") else req.dict()
        payload = "\n".join(f"{k}: {v}" for k, v in fields.items() if v)
        result = ctx.dev_asset_get(payload)
        try:
            data = json.loads(result)
            return data if isinstance(data, dict) else {"ok": False, "error": result}
        except Exception:
            return JSONResponse({"ok": False, "error": result}, status_code=400)

    async def dev_asset_register_ep(req: AssetReq):
        fields = req.model_dump() if hasattr(req, "model_dump") else req.dict()
        payload = "\n".join(f"{k}: {v}" for k, v in fields.items() if v)
        result = ctx.dev_asset_register(payload)
        try: return json.loads(result)
        except Exception: return JSONResponse({"ok": False, "error": result}, status_code=400)

    async def dev_capture_bug_ep(req: BugReq):
        fields = req.model_dump() if hasattr(req, "model_dump") else req.dict()
        payload = "\n".join(f"{k}: {v}" for k, v in fields.items() if v)
        result = ctx.dev_capture_bug(payload)
        try:
            data = json.loads(result)
            return data if isinstance(data, dict) else {"ok": False, "error": result}
        except Exception:
            return JSONResponse({"ok": False, "error": result}, status_code=400)

    async def bugs_ep(status: str = "", source_region: str = ""):
        result = ctx.dev_list_bugs("")
        try:
            data = json.loads(result)
            bugs = data.get("bugs", [])
            if status: bugs = [b for b in bugs if b.get("status") == status]
            if source_region: bugs = [b for b in bugs if b.get("source_region") == source_region]
            data["bugs"] = bugs
            return data
        except Exception:
            return {"ok": False, "bugs": [], "error": result}

    async def bug_status_ep(req: BugStatusReq):
        result = ctx.dev_update_bug(f"bug_id: {req.bug_id}\nstatus: {req.status}")
        try: return json.loads(result)
        except Exception: return JSONResponse({"ok": False, "error": result}, status_code=400)

    async def region_verify_ep(req: RegionReq):
        """校验单个分区：执行其 verify 命令，或检查导出接口是否齐全。"""
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        from regions import get_region_map, run_verify
        rmap = get_region_map(root)
        if req.region not in rmap:
            return JSONResponse({"ok": False, "error": f"未知分区：{req.region}"}, status_code=400)
        region_abs = os.path.join(root, rmap[req.region]["dir"])
        verify_cmd = (rmap[req.region].get("verify") or "").strip()
        if verify_cmd:
            ok, output = await run_in_threadpool(run_verify, region_abs, verify_cmd)
            if ok is not None or output is not None:
                return {"ok": ok, "verified_by": "builtin", "command": verify_cmd, "output": output[:2000]}
            output = await run_in_threadpool(ctx._run_region_cmd, region_abs, verify_cmd)
            ok = "[exit code 0]" in output
            return {"ok": ok, "verified_by": "command", "command": verify_cmd, "output": output[:2000]}
        exports = rmap[req.region].get("exports") or []
        if not exports:
            return {"ok": True, "verified_by": "none", "output": "未配置 verify 命令，也无导出接口，跳过。"}
        miss = [ex for ex in exports if not os.path.isfile(os.path.join(region_abs, ex))]
        if miss:
            return {"ok": False, "verified_by": "exports", "output": f"导出接口缺失：{', '.join(miss)}"}
        return {"ok": True, "verified_by": "exports", "output": f"导出接口齐全：{', '.join(exports)}"}

    async def commit_all_ep(req: CommitAllReq):
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, info = await run_in_threadpool(ctx.commit_all, root, req.message)
        if isinstance(info, dict) and info.get("blocked"):
            return JSONResponse({"ok": False, **info}, status_code=403)
        payload = {"ok": ok, "id": info.get("id"), "commits": info.get("commits", {})}
        if info.get("message"):
            payload["message"] = info["message"]
        if info.get("errors"):
            payload["errors"] = info["errors"]
        return payload

    async def rollback_changeset_ep(req: RollbackReq):
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, detail = await run_in_threadpool(ctx.rollback_changeset, root, req.changeset)
        if isinstance(detail, dict) and detail.get("blocked"):
            return JSONResponse({"ok": False, **detail}, status_code=403)
        return {"ok": ok, "detail": detail}

    async def changesets_ep():
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return {"changesets": []}
        return {"changesets": ctx.list_changesets(root)}

    async def dev_commit_ep(req: RegionCommitReq):
        """提交单个分区的改动（该分区独立 git 仓库内 commit）。"""
        root = ctx.get_runtime("code_root") or ctx.CODE_ROOT
        if not root:
            return JSONResponse({"ok": False, "error": "未配置代码库根目录。"}, status_code=400)
        ok, out = await run_in_threadpool(ctx.commit_region, root, req.region, req.message)
        if isinstance(out, dict) and out.get("blocked"):
            return JSONResponse({"ok": False, **out}, status_code=403)
        return {"ok": ok, "region": req.region, "output": out}

    return {
        "init_regions_ep": init_regions_ep,
        "regions_ep": regions_ep,
        "create_region_ep": create_region_ep,
        "fill_exports_ep": fill_exports_ep,
        "region_git_ep": region_git_ep,
        "propose_regions_ep": propose_regions_ep,
        "apply_regions_ep": apply_regions_ep,
        "add_region_ep": add_region_ep,
        "verify_contracts_ep": verify_contracts_ep,
        "rebuild_index_ep": rebuild_index_ep,
        "dev_asset_get_ep": dev_asset_get_ep,
        "dev_asset_register_ep": dev_asset_register_ep,
        "dev_capture_bug_ep": dev_capture_bug_ep,
        "bugs_ep": bugs_ep,
        "bug_status_ep": bug_status_ep,
        "region_verify_ep": region_verify_ep,
        "commit_all_ep": commit_all_ep,
        "rollback_changeset_ep": rollback_changeset_ep,
        "changesets_ep": changesets_ep,
        "dev_commit_ep": dev_commit_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/init_regions", "POST", "init_regions_ep"),
    ("/api/regions", "GET", "regions_ep"),
    ("/api/regions/create", "POST", "create_region_ep"),
    ("/api/regions/fill_exports", "POST", "fill_exports_ep"),
    ("/api/region_git/{region}", "GET", "region_git_ep"),
    ("/api/propose_regions", "POST", "propose_regions_ep"),
    ("/api/apply_regions", "POST", "apply_regions_ep"),
    ("/api/add_region", "POST", "add_region_ep"),
    ("/api/verify_contracts", "GET", "verify_contracts_ep"),
    ("/api/rebuild_index", "POST", "rebuild_index_ep"),
    ("/api/dev_asset_get", "POST", "dev_asset_get_ep"),
    ("/api/dev_asset_register", "POST", "dev_asset_register_ep"),
    ("/api/dev_capture_bug", "POST", "dev_capture_bug_ep"),
    ("/api/bugs", "GET", "bugs_ep"),
    ("/api/bugs/status", "POST", "bug_status_ep"),
    ("/api/region_verify", "POST", "region_verify_ep"),
    ("/api/commit_all", "POST", "commit_all_ep"),
    ("/api/rollback_changeset", "POST", "rollback_changeset_ep"),
    ("/api/changesets", "GET", "changesets_ep"),
    ("/api/dev_commit", "POST", "dev_commit_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配分区开发路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["regions"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "AddRegionReq",
    "ApplyRegionsReq",
    "AssetReq",
    "BugReq",
    "BugStatusReq",
    "CommitAllReq",
    "CreateRegionReq",
    "RegionCommitReq",
    "RegionReq",
    "RollbackReq",
    "build_router",
    "make_handlers",
]
