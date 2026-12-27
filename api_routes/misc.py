"""跨域杂项路由：存活探针 / 待确认队列 / PTC 桥接写 / trace / 代码根状态 / 编排。

从 api.py 迁出 15 条不属于单一业务域的端点。行为与迁移前逐字一致：
路径、方法、请求模型字段、状态码不变；相对注册顺序保持原样。

`ctx` 即 `api` 模块；处理器运行期一律经 `ctx.<name>` 动态取用
（`_agent_for` / `list_pending_edits` / `bridge_write_context` / `agent_trace` /
`orchestration` 等），保证测试对 api 模块属性的 monkeypatch 继续生效。
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool


class PendingId(BaseModel):
    id: str


class BridgeWriteReq(BaseModel):
    id: str
    session: str = ""


class OrchestrateReq(BaseModel):
    tasks: list = []
    synth: bool = True
    replan: bool = True
    max_replans: int = -1
    max_parallel: int = 0


def make_handlers(ctx) -> dict:
    """构造绑定 ctx（api 模块）的端点处理器；调用方可用同一份处理器注册路由。"""

    async def trace_ep(limit: int = 50, page: int | None = None, page_size: int | None = None,
                       source: str | None = None, result: str | None = None, q: str | None = None):
        """逐轮 trace 账本。

        旧调用（只传 limit）：最近 limit 条按时间正序 + 全账本 summary，供聊天/工作台等旧组件使用。
        新查询模式（出现 page / page_size / source / result / q 任意参数）：
          source=all|real|unknown|test，result=all|ok|issue，q 按会话/轮次/模型/provider 字面搜索；
          最新在前、每页 page_size（默认 50，1–100）；source_counts 为全账本分类计数，
          summary 是当前筛选后全部记录的聚合。参数非法时归一为安全默认值，不抛 500。
        """
        if any(v is not None for v in (page, page_size, source, result, q)):
            found = ctx.agent_trace.query_trace(
                source=source or "all",
                result=result or "all",
                q=q or "",
                page=1 if page is None else page,
                page_size=50 if page_size is None else page_size,
            )
            return {"ok": True, **found}
        lim = max(1, min(int(limit or 50), 1000))
        return {"ok": True, "items": ctx.agent_trace.recent(lim),
                "summary": ctx.agent_trace.summary()}

    async def insights_overview_ep(limit: int = 1000, session_id: str = ""):
        """运行洞察聚合（只读）：当前对话统计 + 历史账本 + 多 Agent 编队。

        数据全部来自持久化会话/轨迹、本机账本（agent_trace）、花名册与委派树，不产生写入：
          · conversation / session：当前对话自己的轮次、正文字符、轨迹步骤与工具调用；当前上下文只看本会话；
          · trace：本机历史账本（跨对话）的 Token/耗时/注入/结果/趋势；前端仅作「历史账本」范围展示；
          · fleet：当前对话成员（include_restored=False）与项目档案（include_restored=True）、委派树、历史子运行。
        返回体不含完整注入原文，只带最近一次注入的截断预览，避免把大账本整包发给前端。
        """
        import datetime as _dt
        lim = max(1, min(int(limit or 1000), 1000))
        rows = list(ctx.agent_trace.recent(lim) or [])
        summary = ctx.agent_trace.summary() or {}
        layer_labels = {
            "rule": "常驻守则", "shared": "共享记忆", "legacy": "项目长期记忆",
            "project": "晋升候选", "hook": "会话钩子",
        }
        outcome_labels = {
            "completed": "正常完成", "verbatim": "直接答复", "failed": "失败",
            "error": "出错", "format_stall": "格式停滞", "empty": "空回答",
            "verification_incomplete": "尚未复核", "deadline_exceeded": "超时",
            "max_steps": "步数上限", "truncated": "回答截断",
        }
        action_labels = {
            "apply_edit": "编辑文件", "python_exec": "执行 Python", "delegate": "委派子 Agent",
            "calculate": "计算", "run_command": "运行命令", "dev_commit": "提交改动",
            "stage_pending": "暂存待审", "gen_video_prompt": "生成视频提示词",
            "dev_plan": "生成开发计划", "fake_tool": "测试工具",
            "list_dir": "列目录", "read_file": "读取文件", "read_files": "批量读取",
            "grep": "代码检索", "search_code": "代码检索", "search_knowledge": "知识库检索",
            "search_docs": "资料检索", "edit_file": "编辑文件", "write_file": "写入文件",
            "delete_file": "删除文件", "list_files": "列文件", "get_file_info": "文件信息",
            "task_list": "任务清单", "task_update": "更新任务", "web_search": "联网搜索",
            "web_fetch": "抓取网页", "patch": "应用补丁", "run_tests": "运行测试",
            "execute_code": "执行代码", "inspect_symbol": "查看符号",
            "create_file": "创建文件", "dev_glob": "遍历文件", "dev_search": "工程检索",
            "dev_apply_edits": "批量改文件", "dev_read_files": "批量读文件",
            "dev_list_files": "列工程文件", "dev_run_command": "运行工程命令",
            "parse_file": "解析文件", "analyze_code": "分析代码",
            "search_symbol": "查符号", "find_references": "查引用",
            "todo_write": "更新任务清单",
        }
        cat_labels = {
            "inspect": "读取与检索", "edit": "文件改动", "exec": "执行与计算",
            "delegate": "委派子 Agent", "other": "其他工具",
        }

        def _i(v):
            try:
                return int(v or 0)
            except (TypeError, ValueError):
                return 0

        def _tool_cat(action):
            a = str(action or "").lower()
            if a in ("delegate", "delegate_task"):
                return "delegate"
            if any(x in a for x in ("read", "list", "grep", "search", "glob", "find", "look")):
                return "inspect"
            if any(x in a for x in ("edit", "write", "create", "apply", "patch", "delete")):
                return "edit"
            if any(x in a for x in ("run", "exec", "shell", "cmd", "python", "calculate", "commit")):
                return "exec"
            return "other"

        def _compact_turn(r):
            elapsed = _i(r.get("elapsed_ms"))
            llm = _i(r.get("llm_ms"))
            inj = r.get("injection") or []
            return {
                "turn_id": str(r.get("turn_id") or ""),
                "ts": str(r.get("ts") or ""),
                "provider": str(r.get("provider") or ""),
                "model": str(r.get("model") or ""),
                "elapsed_ms": elapsed,
                "llm_ms": llm,
                "orchestration_ms": max(0, elapsed - llm),
                "prompt_tokens": _i(r.get("prompt_tokens")),
                "completion_tokens": _i(r.get("completion_tokens")),
                "total_tokens": _i(r.get("total_tokens")),
                "steps": _i(r.get("n_steps")),
                "outcome": str(r.get("outcome") or ""),
                "outcome_label": outcome_labels.get(str(r.get("outcome") or ""), str(r.get("outcome") or "未记录")),
                "injected_chars": sum(_i(x.get("chars")) for x in inj),
                "injected_blocks": len(inj),
                "error": (str(r.get("error") or "")[:180] or None),
            }

        tokens = {"prompt": 0, "completion": 0, "cache_read": 0, "cache_creation": 0, "total": 0}
        totals = {
            "turns": 0, "steps": 0, "model_replies": 0, "delegation_calls": 0,
            "elapsed_ms": 0, "llm_ms": 0, "orchestration_ms": 0,
            "errors": 0, "aborted": 0, "verified": 0,
            "question_chars": 0, "final_chars": 0, "injection_chars": 0, "injection_blocks": 0,
            "tool_latency_ms": 0, "tool_obs_chars": 0, "tool_arg_chars": 0,
        }
        outcome_counts = {}
        provider_map = {}
        layer_map = {}
        action_map = {}
        cat_map = {}
        timeline = []
        sub_rows = []

        for r in rows:
            totals["turns"] += 1
            p = _i(r.get("prompt_tokens"))
            c = _i(r.get("completion_tokens"))
            cr = _i(r.get("cache_read_tokens"))
            cc = _i(r.get("cache_creation_tokens"))
            tokens["prompt"] += p
            tokens["completion"] += c
            tokens["cache_read"] += cr
            tokens["cache_creation"] += cc
            tokens["total"] += p + c
            elapsed = _i(r.get("elapsed_ms"))
            llm = _i(r.get("llm_ms"))
            totals["elapsed_ms"] += elapsed
            totals["llm_ms"] += llm
            totals["orchestration_ms"] += max(0, elapsed - llm)
            totals["errors"] += 1 if r.get("error") else 0
            totals["aborted"] += 1 if r.get("aborted") else 0
            totals["verified"] += 1 if r.get("verified") else 0
            totals["question_chars"] += _i(r.get("question_chars"))
            totals["final_chars"] += _i(r.get("final_chars"))
            outcome = str(r.get("outcome") or "unknown")
            outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
            if c > 0 or outcome in ("completed", "verbatim"):
                totals["model_replies"] += 1
            inj = r.get("injection") or []
            if inj:
                for l in inj:
                    key = str(l.get("layer_key") or "未知")
                    slot = layer_map.setdefault(key, {"blocks": 0, "chars": 0, "turns": set()})
                    slot["blocks"] += 1
                    slot["chars"] += _i(l.get("chars"))
                    slot["turns"].add(r.get("turn_id") or "")
                    totals["injection_chars"] += _i(l.get("chars"))
                    totals["injection_blocks"] += 1
            steps = r.get("steps") or []
            totals["steps"] += len(steps)
            r_elapsed = _compact_turn(r)
            for st in steps:
                action = str(st.get("action") or "other")
                lat = _i(st.get("latency_ms"))
                obs = _i(st.get("obs_chars"))
                arg = _i(st.get("arg_chars"))
                totals["tool_latency_ms"] += lat
                totals["tool_obs_chars"] += obs
                totals["tool_arg_chars"] += arg
                slot = action_map.setdefault(action, {"action": action, "label": action_labels.get(action, action), "count": 0, "latency_ms": 0, "obs_chars": 0})
                slot["count"] += 1
                slot["latency_ms"] += lat
                slot["obs_chars"] += obs
                cat = _tool_cat(action)
                cslot = cat_map.setdefault(cat, {"key": cat, "label": cat_labels[cat], "count": 0, "latency_ms": 0})
                cslot["count"] += 1
                cslot["latency_ms"] += lat
                if action == "delegate":
                    totals["delegation_calls"] += 1
            prov = str(r.get("provider") or "未标注")
            ps = provider_map.setdefault(prov, {"provider": prov, "model": str(r.get("model") or ""), "turns": 0, "tokens": 0, "prompt_tokens": 0, "completion_tokens": 0, "elapsed_ms": 0, "errors": 0})
            ps["turns"] += 1
            ps["tokens"] += p + c
            ps["prompt_tokens"] += p
            ps["completion_tokens"] += c
            ps["elapsed_ms"] += elapsed
            ps["errors"] += 1 if r.get("error") else 0
            if r.get("model"):
                ps["model"] = str(r.get("model"))
            timeline.append(r_elapsed)
            if str(r.get("session_id") or "").startswith("sub-"):
                sub_rows.append(r_elapsed | {"session_id": str(r.get("session_id") or "")})

        totals["avg_elapsed_ms"] = int(round(totals["elapsed_ms"] / totals["turns"])) if totals["turns"] else 0
        totals["injection_turns"] = sum(1 for r in rows if r.get("injection"))
        layers = [
            {"key": k, "label": layer_labels.get(k, k), "blocks": v["blocks"], "chars": v["chars"], "turns": len(v["turns"])}
            for k, v in layer_map.items()
        ]
        layers.sort(key=lambda x: -x["chars"])
        outcomes = [{"key": k, "label": outcome_labels.get(k, k), "count": v} for k, v in sorted(outcome_counts.items(), key=lambda kv: -kv[1])]
        actions = sorted(action_map.values(), key=lambda x: (-x["count"], -x["latency_ms"]))[:12]
        categories = sorted(cat_map.values(), key=lambda x: -x["count"])
        providers = sorted(provider_map.values(), key=lambda x: (-x["tokens"], -x["turns"]))

        latest_inj = next((r for r in reversed(rows) if r.get("injection")), None)
        latest_injection = None
        if latest_inj:
            latest_injection = {
                "turn_id": str(latest_inj.get("turn_id") or ""),
                "ts": str(latest_inj.get("ts") or ""),
                "model": str(latest_inj.get("model") or ""),
                "layers": [
                    {
                        "layer_key": str(l.get("layer_key") or ""),
                        "label": layer_labels.get(str(l.get("layer_key") or ""), str(l.get("layer_key") or "未知")),
                        "chars": _i(l.get("chars")),
                        "text": str(l.get("text") or "")[:420],
                    }
                    for l in (latest_inj.get("injection") or [])
                ],
            }
        latest_token_turn = next((r for r in reversed(timeline) if r["prompt_tokens"] > 0 or r["completion_tokens"] > 0), None)

        first_ts = next((str(r.get("ts")) for r in rows if r.get("ts")), "")
        last_ts = next((str(r.get("ts")) for r in reversed(rows) if r.get("ts")), "")

        # fleet trace 的历史子 Agent 汇总在解析当前花名册后计算，以便排除本轮子 Agent。

        # ---- 当前会话 + 花名册 + 委派 ----
        sid = str(session_id or "").strip()
        project_id = ctx._request_project_id() or ""
        roster_sid = sid or "default"
        roster_raw = {}
        roster_current_raw = {}
        try:
            import agent_workbench
            # include_restored=True 是项目档案口径（当前主控 + 其它会话归档子 Agent），只用于「历史账本」；
            # include_restored=False 才是当前对话真正的成员（主控 + 本会话委派树里的 Agent）。
            roster_raw = agent_workbench.roster(project_id, roster_sid, include_restored=True) or {}
            roster_current_raw = agent_workbench.roster(project_id, roster_sid, include_restored=False) or {}
        except Exception as exc:  # noqa: BLE001
            roster_raw = {"ok": False, "error": str(exc)[:160], "items": []}
            roster_current_raw = {"ok": False, "error": str(exc)[:160], "items": []}

        def _compact_agent(a):
            return {
                "agent_id": str(a.get("agent_id") or ""),
                "name": str(a.get("name") or ""),
                "role": str(a.get("role") or "unknown"),
                "role_label": str(a.get("role_label") or ""),
                "status": str(a.get("status") or "unknown"),
                "status_label": str(a.get("status_label") or ""),
                "message_count": _i(a.get("message_count")),
                "last_active": str(a.get("last_active") or ""),
                "session_id": str(a.get("session_id") or ""),
                "is_main": bool(a.get("is_main")),
                "archive_source": str(a.get("archive_source") or ""),
                "chat_session_id": str(a.get("chat_session_id") or ""),
                "depth": a.get("depth"),
            }

        roster_items = [_compact_agent(a) for a in (roster_raw.get("items") or []) if isinstance(a, dict)]
        roster_current_items = [_compact_agent(a) for a in (roster_current_raw.get("items") or []) if isinstance(a, dict)]

        # ---- fleet trace：历史子 Agent 运行（排除当前对话的子 Agent） ----
        # sub_rows 来自整个本机 trace 账本；本轮委派的子 Agent 也会以 sub-* 会话落在同一账本里。
        # 当前花名册的 chat_session_id 是这些子 Agent 的准确会话编号；从「历史」中剔除本轮成员，
        # 否则同一个子 Agent 会同时出现在当前网络与“其它会话归档/历史子运行”里。
        current_sub_sessions = {
            str(a.get("chat_session_id") or "") for a in roster_current_items
            if not a.get("is_main")
        }
        current_sub_sessions.discard("")
        history_sub_rows = [
            sr for sr in sub_rows if sr.get("session_id") not in current_sub_sessions
        ]
        sub_sessions = {}
        sub_totals = {"turns": 0, "sessions": 0, "tokens": 0, "elapsed_ms": 0, "llm_ms": 0, "steps": 0, "errors": 0}
        sub_outcomes = {}
        sub_timeline = []
        for sr in history_sub_rows:
            sid_ = sr["session_id"]
            slot = sub_sessions.setdefault(sid_, {"session_id": sid_, "turns": 0, "tokens": 0, "elapsed_ms": 0, "steps": 0, "last_ts": "", "outcome": sr["outcome_label"]})
            slot["turns"] += 1
            slot["tokens"] += sr["total_tokens"]
            slot["elapsed_ms"] += sr["elapsed_ms"]
            slot["steps"] += sr["steps"]
            if sr["ts"]:
                slot["last_ts"] = sr["ts"]
            slot["outcome"] = sr["outcome_label"]
            sub_totals["turns"] += 1
            sub_totals["tokens"] += sr["total_tokens"]
            sub_totals["elapsed_ms"] += sr["elapsed_ms"]
            sub_totals["llm_ms"] += sr["llm_ms"]
            sub_totals["steps"] += sr["steps"]
            sub_totals["errors"] += 1 if sr["error"] else 0
            od = sr["outcome"] or "unknown"
            sub_outcomes[od] = sub_outcomes.get(od, 0) + 1
            sub_timeline.append({
                "ts": sr["ts"], "session_id": sid_, "elapsed_ms": sr["elapsed_ms"],
                "llm_ms": sr["llm_ms"], "tokens": sr["total_tokens"],
                "steps": sr["steps"], "outcome": sr["outcome"],
                "outcome_label": sr["outcome_label"], "has_error": bool(sr["error"]),
            })
        sub_totals["sessions"] = len(sub_sessions)
        sub_totals["avg_elapsed_ms"] = int(round(sub_totals["elapsed_ms"] / sub_totals["turns"])) if sub_totals["turns"] else 0
        top_sessions = sorted(sub_sessions.values(), key=lambda x: (-x["tokens"], -x["elapsed_ms"]))[:8]

        delegation_raw = {}
        try:
            from agent_runtime import delegation
            delegation_raw = delegation.tree(roster_sid) or {}
        except Exception as exc:  # noqa: BLE001
            delegation_raw = {"error": str(exc)[:160], "nodes": [], "pending": [], "alerts": [], "limits": {}}
        delegation_nodes = []
        for n in (delegation_raw.get("nodes") or []):
            if isinstance(n, dict):
                delegation_nodes.append({
                    "id": str(n.get("id") or ""), "parent_id": str(n.get("parent_id") or ""),
                    "role": str(n.get("role") or ""), "task": str(n.get("task") or "")[:120],
                    "depth": _i(n.get("depth")), "status": str(n.get("status") or ""),
                    "children": len(n.get("children") or []),
                })
        session_info = {"session_id": sid, "turns": 0, "user_chars": 0, "assistant_chars": 0, "trace_steps": 0, "updated_at": "", "latest_token_turn": None}
        # 当前对话自己的统计（仅本会话 turns + turn traces）：与跨对话历史账本分开返回；
        # 前端默认展示本会话，历史 Token/耗时/注入/子 Agent 运行必须显式切到「历史账本」。
        conversation = {
            "session_id": sid, "title": "", "turns": 0,
            "user_chars": 0, "assistant_chars": 0,
            "actions": 0, "observations": 0, "thoughts": 0, "reflections": 0,
            "trace_events": 0, "observation_chars": 0, "thought_chars": 0,
            "failed_observations": 0, "delegation_calls": 0,
            "tool_counts": [], "categories": [], "by_turn": [],
            "first_ts": "", "last_ts": "",
        }
        if sid:
            try:
                data = ctx.session_store.load(sid, project_id=project_id or None) or {}
                turns_ = [t for t in ((data.get("archived") or []) + (data.get("turns") or [])) if isinstance(t, dict)]
                try:
                    traces_map = ctx.session_store.load_turn_traces(sid) or {}
                except Exception:  # noqa: BLE001 - 旁路轨迹不可读时退回 turn 内嵌 trace
                    traces_map = {}
                session_info["turns"] = len(turns_)
                session_info["updated_at"] = str(data.get("updated_at") or "")
                conversation["title"] = str(data.get("title") or "")
                tool_tmp = {}
                cat_tmp = {}
                by_turn = []
                first_own_ts = ""
                last_own_ts = ""
                own_usage_snapshot = None
                _clean_usage = getattr(ctx.session_store, "_clean_usage_snapshot", None)
                for idx, t in enumerate(turns_):
                    u = str(t.get("user") or "")
                    a_text = str(t.get("assistant") or "")
                    uc, ac = len(u), len(a_text)
                    session_info["user_chars"] += uc
                    session_info["assistant_chars"] += ac
                    conversation["user_chars"] += uc
                    conversation["assistant_chars"] += ac
                    turn_id = str(t.get("turn_id") or "")
                    evs = traces_map.get(turn_id) if turn_id and isinstance(traces_map.get(turn_id), list) else None
                    if not isinstance(evs, list):
                        evs = t.get("trace") if isinstance(t.get("trace"), list) else []
                    acts = obs = thoughts = reflections = obs_chars = thought_chars = failed_obs = 0
                    for ev in evs:
                        if not isinstance(ev, dict):
                            continue
                        typ = str(ev.get("type") or "")
                        txt = str(ev.get("text") or "")
                        if typ == "action":
                            acts += 1
                            raw_action = txt.strip().split("(", 1)[0].strip()
                            action = (raw_action.split()[0] if raw_action else "")[:48] or "unknown"
                            cat = _tool_cat(action)
                            slot = tool_tmp.setdefault(action, {
                                "action": action, "label": action_labels.get(action, action),
                                "category": cat, "category_label": cat_labels.get(cat, cat), "count": 0,
                            })
                            slot["count"] += 1
                            cslot = cat_tmp.setdefault(cat, {"key": cat, "label": cat_labels.get(cat, cat), "count": 0})
                            cslot["count"] += 1
                            if action == "delegate":
                                conversation["delegation_calls"] += 1
                        elif typ == "observation":
                            obs += 1
                            obs_chars += len(txt)
                            if ev.get("ok") is False:
                                failed_obs += 1
                        elif typ == "thought":
                            thoughts += 1
                            thought_chars += len(txt)
                        elif typ == "reflection":
                            reflections += 1
                    events = acts + obs + thoughts + reflections
                    ts = str(t.get("ts") or "")
                    if ts:
                        if not first_own_ts:
                            first_own_ts = ts
                        last_own_ts = ts
                    session_info["trace_steps"] += events
                    conversation["actions"] += acts
                    conversation["observations"] += obs
                    conversation["thoughts"] += thoughts
                    conversation["reflections"] += reflections
                    conversation["trace_events"] += events
                    conversation["observation_chars"] += obs_chars
                    conversation["thought_chars"] += thought_chars
                    conversation["failed_observations"] += failed_obs
                    # 每轮收尾保存的轻量上下文用量快照（无正文）。旧会话没有就保持空，
                    # 不使用字符数估算它；后续仍可回落到本会话自己的 trace 账本。
                    turn_usage = _clean_usage(t.get("usage")) if callable(_clean_usage) else None
                    usage_extra = {}
                    if turn_usage:
                        usage_extra = {
                            "context_used_tokens": turn_usage["used_tokens"],
                            "context_window": turn_usage["context_window"],
                            "context_percent": turn_usage["percent"],
                            "compact_percent": turn_usage["compact_percent"],
                        }
                        own_usage_snapshot = {
                            "turn_id": turn_id, "ts": ts,
                            "prompt_tokens": turn_usage["used_tokens"], "completion_tokens": 0,
                            "total_tokens": turn_usage["used_tokens"], "elapsed_ms": 0,
                            "context_window": turn_usage["context_window"],
                            "prompt_budget": turn_usage["prompt_budget"],
                            "percent": turn_usage["percent"],
                            "history_tokens": turn_usage["history_tokens"],
                            "compact_trigger_tokens": turn_usage["compact_trigger_tokens"],
                            "compact_percent": turn_usage["compact_percent"],
                            "level": turn_usage.get("level", "ok"),
                            "usage_source": "turn_snapshot",
                        }
                    by_turn.append({
                        "index": idx + 1, "turn_id": turn_id, "ts": ts,
                        "user_chars": uc, "assistant_chars": ac,
                        "actions": acts, "observations": obs, "thoughts": thoughts, "reflections": reflections,
                        "events": events, "observation_chars": obs_chars, "thought_chars": thought_chars,
                        "failed_observations": failed_obs,
                        "has_failure": bool(failed_obs or t.get("failure_reason") or t.get("error")),
                        **usage_extra,
                    })
                conversation["turns"] = len(turns_)
                conversation["trace_events"] = session_info["trace_steps"]
                conversation["tool_counts"] = sorted(tool_tmp.values(), key=lambda x: (-x["count"], x["action"]))[:12]
                conversation["categories"] = sorted(cat_tmp.values(), key=lambda x: (-x["count"], x["label"]))
                conversation["by_turn"] = by_turn
                conversation["first_ts"] = first_own_ts
                conversation["last_ts"] = last_own_ts
                if own_usage_snapshot is not None:
                    session_info["latest_token_turn"] = own_usage_snapshot
            except Exception:  # noqa: BLE001
                pass
            # 优先用当前会话自己的逐轮 usage 快照；旧会话没有快照时，才回落到本会话自己的
            # trace 账本 token 回合。找不到返回 None（显示等待下一轮），绝不借用别的会话账本。
            if session_info["latest_token_turn"] is None:
                for _r in reversed(rows):
                    if str(_r.get("session_id") or "") != sid:
                        continue
                    if _i(_r.get("prompt_tokens")) > 0 or _i(_r.get("completion_tokens")) > 0:
                        session_info["latest_token_turn"] = {
                            "turn_id": str(_r.get("turn_id") or ""),
                            "ts": str(_r.get("ts") or ""),
                            "prompt_tokens": _i(_r.get("prompt_tokens")),
                            "completion_tokens": _i(_r.get("completion_tokens")),
                            "total_tokens": _i(_r.get("prompt_tokens")) + _i(_r.get("completion_tokens")),
                            "elapsed_ms": _i(_r.get("elapsed_ms")),
                            "usage_source": "ledger",
                        }
                        break
        try:
            from config import get_runtime, model_capability
            prov_ = str(get_runtime("llm_provider") or "")
            model_ = str(get_runtime("llm_model") or "")
            cap_ = model_capability(prov_, model_) or {}
            model_info = {"provider": prov_, "model": model_, "context_window": _i(cap_.get("context_window"))}
        except Exception:  # noqa: BLE001
            model_info = {"provider": "", "model": "", "context_window": 0}

        return {
            "ok": True,
            "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "scope": {
                "limit": lim,
                "sampled_turns": len(rows),
                "ledger_turns": _i(summary.get("turns")),
                "is_complete": len(rows) >= _i(summary.get("turns")),
                "first_ts": first_ts,
                "last_ts": last_ts,
            },
            "trace": {
                "totals": totals,
                "tokens": tokens,
                "providers": providers,
                "outcomes": outcomes,
                "injection": {
                    "turns": totals["injection_turns"],
                    "blocks": totals["injection_blocks"],
                    "chars": totals["injection_chars"],
                    "layers": layers,
                    "latest": latest_injection,
                },
                "tools": {"total": totals["steps"], "by_action": actions, "by_category": categories},
                "chars": {
                    "question": totals["question_chars"],
                    "injection": totals["injection_chars"],
                    "tool_obs": totals["tool_obs_chars"],
                    "tool_arg": totals["tool_arg_chars"],
                    "final": totals["final_chars"],
                },
                "timeline": timeline[-120:],
            },
            "model": model_info,
            "session": session_info,
            "conversation": conversation,
            "fleet": {
                "session_id": sid,
                "current_roster": {
                    "items": roster_current_items,
                    "count": len(roster_current_items),
                    "restored_from_sessions": _i(roster_current_raw.get("restored_from_sessions")),
                    "other_project_sessions": _i(roster_current_raw.get("other_project_sessions")),
                    "source": str(roster_current_raw.get("source") or ""),
                    "error": str(roster_current_raw.get("error") or ""),
                },
                "roster": {
                    "items": roster_items,
                    "count": len(roster_items),
                    "restored_from_sessions": _i(roster_raw.get("restored_from_sessions")),
                    "other_project_sessions": _i(roster_raw.get("other_project_sessions")),
                    "source": str(roster_raw.get("source") or ""),
                    "error": str(roster_raw.get("error") or ""),
                },
                "delegation": {
                    "nodes": delegation_nodes,
                    "pending_count": len(delegation_raw.get("pending") or []),
                    "alerts_count": len(delegation_raw.get("alerts") or []),
                    "limits": delegation_raw.get("limits") or {},
                    "heartbeat": delegation_raw.get("heartbeat_config") or {},
                    "error": str(delegation_raw.get("error") or ""),
                },
                "trace": {
                    "totals": sub_totals,
                    "outcomes": [{"key": k, "label": outcome_labels.get(k, k), "count": v} for k, v in sorted(sub_outcomes.items(), key=lambda kv: -kv[1])],
                    "timeline": sub_timeline,
                    "top_sessions": top_sessions,
                },
            },
        }


    async def trace_clear_ep():
        return {"ok": ctx.agent_trace.clear()}

    async def code_root_status_ep():
        """【只读】当前代码根 + 它与当前项目 root 是否一致（治标第二件）。

        `docs/known-defect-code-root-scope-too-coarse.md` §5 要求"让人能发现自己
        搜错地方"。`/api/config` 只给一个 `code_root`，看不出它是不是**全局残留**；
        这里补上三层来源与一致性判断，前端据此在界面上标出来。

        三层（与 `config.get_runtime` 的优先级一致）：
            会话级 > 请求上下文（按项目） > 全局顶层

        只读，不改任何状态；任何一步读不到都如实回报，不猜。
        """
        from config import (get_runtime, _CTX_SESSION_CODE_ROOT, _CTX_CODE_ROOT,
                            _RUNTIME)
        import projects

        sess = str(_CTX_SESSION_CODE_ROOT.get() or "").strip()
        ctx_root = str(_CTX_CODE_ROOT.get() or "").strip()
        # ⚠⚠ **真顶层必须读 `_RUNTIME`**，不能用 `get_runtime_excluding_session`。
        # 后者在请求上下文存在时返回的是**上下文值**（它的语义就是"不含会话级、
        # 仍含项目级"），于是"全局残留"永远测不出来 —— 实测 TestClient 走中间件时
        # 它返回项目 root，而 `_RUNTIME["code_root"]` 才是真正的全局那个值。
        top = str(_RUNTIME.get("code_root") or "").strip()
        effective = str(get_runtime("code_root") or "").strip()

        pid = ctx._request_project_id() or ""
        proot = ""
        if pid:
            proot = str((projects.get_project(pid) or {}).get("root") or "").strip()

        # 哪一层最终说了算
        if sess:
            source = "session"
        elif ctx_root:
            source = "project_context"
        else:
            source = "global"

        # 顶层与项目不一致 = 全局残留的形状（治标要响一声的就是这个）
        mismatch = bool(top and proot and top != proot)

        return {
            "ok": True,
            "effective": effective,
            "source": source,
            "layers": {"session": sess, "project_context": ctx_root, "global": top},
            "project_id": pid,
            "project_root": proot,
            # 顶层与项目不一致时为 True —— 前端据此提示"检索可能跑在旧目录"
            "mismatch_top_vs_project": mismatch,
            # 不一致时给出建议值（以项目为准），但**不自动改**：那是显式动作
            "suggested": proot or "",
            "reconcile_available": bool(proot),
            "hint": ("顶层 code_root 与当前项目不一致；按 docs/known-defect-"
                     "code-root-scope-too-coarse.md §5，以项目为准。"
                     if mismatch else ""),
        }

    async def orchestrate_ep(req: OrchestrateReq):
        """多代理编排：按任务图并行调度受限子代理，返回结构化结果。

        含 waves / 各任务结论 / merged 合成 / replans 重规划次数。
        同会话、同项目、未扩权且未超限的直接子任务同步执行并返回 ok/failed；
        高风险任务返回 pending 和 plan_id，任务图与各节点结果持久化到 .docmind/orchestrations。
        批准后按节点恢复，已完成节点不重跑；全部结束后重新汇总和合成。
        拒绝分支的下游标记 skipped；GET /api/orchestrate/{plan_id} 可读取恢复进度与最终报告。
        `replan=True`（默认）时任务失败会自动追加补救任务（受 `max_replans` 限制）。
        """
        a = ctx._agent_for(req.session_id or "default")
        rep = await run_in_threadpool(
            a.orchestrate, {"tasks": req.tasks}, req.synth,
            (req.max_parallel or None), None, req.replan,
            (None if req.max_replans < 0 else req.max_replans),
        )
        return {"ok": bool(rep.get("ok")), "plan_id": rep.get("plan_id", ""),
                "final": bool(rep.get("final", True)), "report": rep}

    async def orchestrate_status_ep(plan_id: str):
        """读取持久化 DAG；进程重启后也可恢复同一最终报告。"""
        from agent_runtime import orchestration
        record = await run_in_threadpool(orchestration.get, plan_id)
        if record is None:
            return JSONResponse({"ok": False, "error": "未找到编排计划"}, status_code=404)
        report = record.get("report") or {"tasks": record.get("tasks") or [],
                                          "results": record.get("results") or {}}
        return {"ok": bool(report.get("ok")), "plan_id": plan_id,
                "status": record.get("status"), "final": bool(record.get("final")),
                "report": report}

    async def pending_edits():
        return {"pending": ctx.list_pending_edits(), "edit_confirm": ctx.edit_confirm_enabled()}

    async def pending_execs():
        return {"pending": ctx.list_pending_execs(), "exec_approval": ctx.exec_approval_enabled()}

    async def health_ep():
        """纯存活探针：只回答「后端进程是否在」，绝不探测 Ollama。

        前端 probeBackend（2.5s 超时）与桌面启动器的就绪等待都打这个端点。
        历史上这里同步调用 check_ollama，而 Ollama 未运行时在部分 Windows
        环境里连「连接被拒绝」都要 1~4 秒，探针超时后前端误判后端离线、
        退化成示例演示模式——用户体感就是「必须先启动 Ollama 才能打开页面」。
        Ollama 可达性/模型就绪状态请走 /api/config（ollama_status）或
        GET /api/ollama/probe。
        """
        return {"ok": True, "service": "docmind"}

    async def confirm_edit(req: PendingId):
        ok, msg = ctx.apply_pending_edit(req.id)
        return {"ok": ok, "message": msg}

    async def reject_edit(req: PendingId):
        removed = ctx.drop_pending_edit(req.id)
        return {"ok": removed, "message": "已拒绝并丢弃该修改。" if removed else f"未找到待确认修改 #{req.id}。"}

    async def confirm_exec(req: PendingId):
        ok, msg = ctx.apply_pending_exec(req.id)
        return {"ok": ok, "message": msg}

    async def reject_exec_ep(req: PendingId):
        removed = ctx.drop_pending_exec(req.id)
        return {"ok": removed, "message": "已拒绝并丢弃该待执行代码。" if removed else f"未找到待确认执行 #{req.id}。"}

    async def bridge_writes_ep(session: str = ""):
        _sid = (session or "").strip() or "default"
        _pid = ctx._request_project_id() or ""
        return {"pending": ctx.list_bridge_writes(_sid, project_id=_pid),
                "write_bridge": bool(ctx._ptc_bridge_write_enabled())}

    async def confirm_bridge_write_ep(req: BridgeWriteReq):
        _sid = (req.session or "").strip() or "default"
        _pid = ctx._request_project_id() or ""
        agent = ctx._agent_for(_sid, _pid)
        try:
            ok, msg = agent.ptc_bridge_write_confirm(req.id, _sid)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "message": "桥接写确认异常：%s（未确认成功）。" % type(e).__name__}
        ctx.logger.info("ptc_bridge_write confirm session=%s pid=%s ok=%s", _sid, req.id, bool(ok))
        return {"ok": bool(ok), "message": msg}

    async def reject_bridge_write_ep(req: BridgeWriteReq):
        _sid = (req.session or "").strip() or "default"
        _pid = ctx._request_project_id() or ""
        owner = ctx.bridge_write_context(req.id, session_id=_sid, project_id=_pid)
        removed = ctx.reject_bridge_write(req.id, session_id=_sid, project_id=_pid)
        if removed and owner and owner.get("run_id"):
            if ctx.pending_bridge_write_count(owner["run_id"], owner.get("session"), _pid) == 0:
                try:
                    store = ctx.RunStore()
                    settled = store.settle_turn_if_inactive(
                        owner["run_id"],
                        outcome=("completed" if ctx.bridge_write_run_passed(
                            owner["run_id"]) else "failed"))
                    if settled:
                        ctx.clear_bridge_write_outcomes(owner["run_id"])
                except Exception:
                    pass
        ctx.logger.info("ptc_bridge_write reject session=%s pid=%s removed=%s", _sid, req.id, bool(removed))
        return {"ok": removed,
                "message": "已拒绝并丢弃该待确认写。" if removed else f"未找到待确认写 #{req.id}（或不属于本会话）。"}

    return {
        "trace_ep": trace_ep,
        "insights_overview_ep": insights_overview_ep,
        "trace_clear_ep": trace_clear_ep,
        "code_root_status_ep": code_root_status_ep,
        "orchestrate_ep": orchestrate_ep,
        "orchestrate_status_ep": orchestrate_status_ep,
        "pending_edits": pending_edits,
        "pending_execs": pending_execs,
        "health_ep": health_ep,
        "confirm_edit": confirm_edit,
        "reject_edit": reject_edit,
        "confirm_exec": confirm_exec,
        "reject_exec_ep": reject_exec_ep,
        "bridge_writes_ep": bridge_writes_ep,
        "confirm_bridge_write_ep": confirm_bridge_write_ep,
        "reject_bridge_write_ep": reject_bridge_write_ep,
    }


# 与原 api.py 中的相对注册顺序一致。
_ROUTES = [
    ("/api/trace", "GET", "trace_ep"),
    ("/api/insights/overview", "GET", "insights_overview_ep"),
    ("/api/trace/clear", "POST", "trace_clear_ep"),
    ("/api/code_root_status", "GET", "code_root_status_ep"),
    ("/api/orchestrate", "POST", "orchestrate_ep"),
    ("/api/orchestrate/{plan_id}", "GET", "orchestrate_status_ep"),
    ("/api/pending_edits", "GET", "pending_edits"),
    ("/api/pending_execs", "GET", "pending_execs"),
    ("/api/health", "GET", "health_ep"),
    ("/api/confirm_edit", "POST", "confirm_edit"),
    ("/api/reject_edit", "POST", "reject_edit"),
    ("/api/confirm_exec", "POST", "confirm_exec"),
    ("/api/reject_exec", "POST", "reject_exec_ep"),
    ("/api/bridge_writes", "GET", "bridge_writes_ep"),
    ("/api/confirm_bridge_write", "POST", "confirm_bridge_write_ep"),
    ("/api/reject_bridge_write", "POST", "reject_bridge_write_ep"),
]


def build_router(ctx, handlers=None) -> APIRouter:
    """装配杂项路由族；handlers 可复用 make_handlers(ctx) 的结果。"""
    handlers = handlers if handlers is not None else make_handlers(ctx)
    router = APIRouter(tags=["misc"])
    for path, method, name in _ROUTES:
        router.add_api_route(path, handlers[name], methods=[method])
    return router


__all__ = [
    "BridgeWriteReq",
    "OrchestrateReq",
    "PendingId",
    "build_router",
    "make_handlers",
]
