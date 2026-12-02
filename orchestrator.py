"""多代理编排器：任务图（DAG）调度 + 上游结论注入 + 结果合成。

补齐 `delegate` 的短板：`delegate` 只能一次委派一个子任务（或同层并行扇出），
没有依赖顺序、没有上下游上下文传递、也没有结果仲裁。本模块提供：

- **任务图**：每个任务可声明 `depends_on`（上游任务 id）；
- **分波并行**：`topological_waves()` 把 DAG 分成若干波，同波任务可并行；
- **上下文传递**：执行下游任务时，把它各上游的结论注入子任务提示（解决"子代理不共享父上下文"）；
- **失败阻断**：上游失败/被阻断时，下游任务直接标记 `blocked` 而不空跑（`optional` 上游除外）；
- **结果合成**：可选的 `synth_runner` 把所有结论合并成一段最终答复（并标注冲突）。

**纯调度逻辑，不依赖 Agent**：调用方通过 `runner(task, context)` 回调提供"怎么跑一个子任务"，
因此可完全离线单测（注入假 runner）。循环依赖、id 重复、依赖不存在都会在解析阶段报错。
"""
from __future__ import annotations

import copy
import inspect
import json
import re
import time
import contextvars
from concurrent.futures import ThreadPoolExecutor

import pricing

MAX_TASKS = int(__import__("os").environ.get("DOCMIND_ORCH_MAX_TASKS", "12"))


class PlanError(ValueError):
    """任务图不合法（空任务、id 重复、依赖缺失、循环依赖、超量）。"""


def _strict_int_steps(raw):
    """max_steps 严格整数化：bool/非整浮点/非数字串/None → None（调用方回退默认）。"""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return int(raw) if raw.is_integer() else None
    if isinstance(raw, str) and re.fullmatch(r"\s*[+-]?\d+\s*", raw):
        return int(raw.strip())
    return None


def _as_deps(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [d.strip() for d in value.replace("，", ",").split(",") if d.strip()]
    if isinstance(value, (list, tuple)):
        return [str(d).strip() for d in value if str(d).strip()]
    raise PlanError(f"depends_on 类型不支持：{type(value).__name__}")


def parse_plan(raw, known_ids=None, max_tasks=None):
    """校验并规范化任务列表。返回 [{id, role, task, depends_on, optional}]。

    `known_ids` 用于**动态重规划**：补救任务的 `depends_on` 允许指向本轮之前
    已存在的任务（那些 id 不在新任务列表里）。
    """
    if isinstance(raw, dict):
        tasks = raw.get("tasks")
    elif isinstance(raw, list):
        tasks = raw
    else:
        raise PlanError("plan 必须是任务数组，或含 tasks 字段的对象")
    if not isinstance(tasks, list) or not tasks:
        raise PlanError("任务列表为空")
    task_limit = MAX_TASKS if max_tasks is None else max(0, int(max_tasks))
    if task_limit > 0 and len(tasks) > task_limit:
        raise PlanError(f"任务过多（{len(tasks)} > {task_limit}）")

    out, seen = [], set()
    for i, t in enumerate(tasks):
        if not isinstance(t, dict):
            raise PlanError(f"第 {i + 1} 个任务不是对象")
        tid = str(t.get("id") or f"t{i + 1}").strip()
        if not tid:
            raise PlanError(f"第 {i + 1} 个任务缺少 id")
        if tid in seen:
            raise PlanError(f"任务 id 重复：{tid}")
        seen.add(tid)
        desc = str(t.get("task") or t.get("desc") or "").strip()
        if not desc:
            raise PlanError(f"任务 {tid} 缺少 task 描述")
        # Preserve the bounded subagent policy fields through the generic
        # orchestrator.  Previously parse_plan normalized them away, so a
        # dynamic planner's persona/tool/MCP/reflection decisions were lost
        # before LangGraph dispatched the child.
        tools = t.get("tools") or []
        if isinstance(tools, str):
            tools = [item.strip() for item in tools.split(",") if item.strip()]
        elif isinstance(tools, (list, tuple, set)):
            tools = [str(item).strip()[:80] for item in list(tools)[:16] if str(item).strip()]
        else:
            tools = []
        mcp = str(t.get("mcp") or "auto").strip().lower()
        if mcp not in {"auto", "allow", "deny"}:
            mcp = "auto"
        item = {
            "id": tid,
            "role": str(t.get("role") or "researcher").strip().lower(),
            "task": desc,
            "depends_on": _as_deps(t.get("depends_on", t.get("after"))),
            "optional": bool(t.get("optional")),
            "parallel_safe": bool(t.get("parallel_safe", True)),
            "persona": str(t.get("persona") or "").strip()[:500],
            "tools": tools,
            "mcp": mcp,
            "reflection": bool(t.get("reflection", True)),
        }
        if any(key in t for key in ("goal", "input", "outputs", "boundaries", "acceptance")):
            # 任务助手的标准规格必须穿过通用 DAG，不得在 parse_plan 被削成一句 task。
            item.update({
                "goal": str(t.get("goal") or desc),
                "input": list(t.get("input") or [desc]),
                "outputs": list(t.get("outputs") or ["结构化结论"]),
                "boundaries": list(t.get("boundaries") or ["遵守用户边界"]),
                "acceptance": list(t.get("acceptance") or ["产出可核对证据"]),
            })
        # 逐任务步数申请与用户可配置的子代理步数上限保持一致。
        # 非法/越界值（布尔、10.7 这类浮点、非数字串）回退默认步数。
        steps_value = _strict_int_steps(t.get("max_steps"))
        if steps_value is not None and 1 <= steps_value <= 1000:
            item["max_steps"] = steps_value
        out.append(item)

    ids = {t["id"] for t in out} | {str(k) for k in (known_ids or ())}
    for t in out:
        for d in t["depends_on"]:
            if d == t["id"]:
                raise PlanError(f"任务 {t['id']} 不能依赖自身")
            if d not in ids:
                raise PlanError(f"任务 {t['id']} 依赖不存在的任务 {d}")
    return out


def topological_waves(tasks):
    """把任务分成若干波（同波内无相互依赖，可并行）。循环依赖抛 PlanError。"""
    remaining = {t["id"]: set(t["depends_on"]) for t in tasks}
    waves = []
    while remaining:
        ready = sorted(i for i, deps in remaining.items() if not deps)
        if not ready:
            raise PlanError("存在循环依赖，无法调度：" + "、".join(sorted(remaining)))
        waves.append(ready)
        for i in ready:
            remaining.pop(i)
        for deps in remaining.values():
            deps.difference_update(ready)
    return waves


_WS = re.compile(r"\s+")


def _norm_task(text):
    return _WS.sub(" ", str(text or "").strip()).lower()


def dedup_tasks(tasks, max_tasks=None):
    """批次内去重 + 依赖重路由。

    按 ``(role, 归一化 task)`` 判定重复；保留拓扑波序中最靠前的副本，
    后续副本标记 dropped，并把其下游 ``depends_on`` 重路由（transitive）到保留副本。
    返回 ``(kept_tasks, dropped_ids, remap)``。无重复时 dropped/remap 为空。
    """
    tasks = parse_plan(list(tasks), max_tasks=max_tasks)  # 复用校验（id 重复/依赖/循环）
    waves = topological_waves(tasks)
    order_idx = {}
    for wi, w in enumerate(waves):
        for i, tid in enumerate(w):
            order_idx[tid] = (wi, i)

    seen, kept, dropped, remap = {}, [], [], {}
    for t in tasks:
        key = (t["role"], _norm_task(t["task"]))
        if key in seen:
            dropped.append(t["id"])
            remap[t["id"]] = seen[key]
        else:
            seen[key] = t["id"]
            kept.append(t)
    if not dropped:
        return kept, dropped, remap

    # 重路由：被删副本的 id 在其它任务 depends_on 中替换为其保留副本（递归收敛，无环）
    def _resolve(did):
        guard = set()
        while did in remap and did not in guard:
            guard.add(did)
            did = remap[did]
        return did

    for t in kept:
        if t["depends_on"]:
            t["depends_on"] = [d for d in (_resolve(d) for d in t["depends_on"])
                               if d != t["id"]]
    return kept, dropped, remap


def extract_dispatch_tasks(conclusion, *, planner_id=""):
    """从 planner/dispatcher 的结论中提取后续派发任务。

    规划代理通常会返回一段说明或 fenced JSON；这里仅接受明确的
    ``tasks``/``dispatch_tasks`` 数组，避免把普通文字误判成任务。调用方
    还会把规划代理作为默认依赖，保证“先拆解、后执行”。
    """
    text = str(conclusion or "").strip()
    if not text:
        return []
    candidates = []
    for match in re.finditer(r"```(?:json)?\s*(.*?)\s*```", text, re.I | re.S):
        candidates.append(match.group(1).strip())
    candidates.append(text)
    # 兼容模型在解释文字中夹带 JSON：从每个 { / [ 起点尝试解析。
    for start, char in enumerate(text):
        if char in "[{":
            candidates.append(text[start:])
    seen = set()
    for raw in candidates:
        if not raw or raw in seen:
            continue
        seen.add(raw)
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            value = (value.get("dispatch_tasks") or value.get("tasks") or
                     value.get("assignments"))
        if not isinstance(value, list):
            continue
        out = []
        for item in value:
            if not isinstance(item, dict):
                continue
            if not str(item.get("task") or item.get("desc") or "").strip():
                continue
            task = dict(item)
            deps = task.get("depends_on", task.get("after"))
            if isinstance(deps, str):
                deps = [x.strip() for x in deps.replace("，", ",").split(",") if x.strip()]
            elif isinstance(deps, (list, tuple)):
                deps = [str(x).strip() for x in deps if str(x).strip()]
            else:
                deps = []
            if planner_id and planner_id not in deps:
                deps.insert(0, planner_id)
            task["depends_on"] = deps
            out.append(task)
        if out:
            return out
    return []


def _replanner_accepts_ctx(fn):
    """探测 replanner 是否接受第 4 个 ctx 参数（支持 4 位置参或 **kwargs）。"""
    try:
        sig = inspect.signature(fn)
    except (ValueError, TypeError):
        return False
    params = list(sig.parameters.values())
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
        return True
    return len(params) >= 4


def _is_optional(tid, by_id, results):
    """任务是否可选：优先读结果里的标记（被 drop 的任务已从 by_id 移出）。"""
    r = results.get(tid) or {}
    if "optional" in r:
        return bool(r["optional"])
    return bool((by_id.get(tid) or {}).get("optional"))


def _deps_state(tid, by_id, results):
    """返回 (是否可判定, 阻断原因)。

    可判定 = 所有依赖都已执行完；此时若某个非可选依赖不是 ok，就给出阻断原因。
    """
    for d in by_id[tid]["depends_on"]:
        r = results.get(d)
        if r is None:
            return False, None                     # 依赖还没跑完
        status = str(r.get("status") or "")
        if status in {"pending", "running", "unknown"}:
            return False, None                    # 等审批或恢复未知结果，不能提前判死下游
        if status != "ok" and not _is_optional(d, by_id, results):
            return True, f"上游 {d} {status}"
    return True, None


def _task_tools(task):
    """任务上的工具白名单，统一成 list[str]。"""
    tools = (task or {}).get("tools") if isinstance(task, dict) else None
    if isinstance(tools, str):
        tools = [item.strip() for item in tools.split(",") if item.strip()]
    if isinstance(tools, (list, tuple, set)):
        return [str(item)[:80] for item in list(tools)[:16] if str(item).strip()]
    return []


def _inherit_replan_tools(task, by_id, results, extra_refs=()):
    """给 replanner 新增/改写的任务补上被重试任务的工具白名单。

    `parse_plan` 把缺省或空的 `tools` 一律归一成 `[]`，而子代理执行侧把 `[]`
    解释成「拒绝一切工具」。replanner 的提示词示例本身就写着 `"tools":[]`，
    所以模型产出的补救任务经常是空名单，0 步就失败（实测 selfcheck-retry）。

    这里只从任务**自己声明依赖/上下文**的原任务复制工具，不扩大权限：
    重试任务本来就该在原任务允许的范围内再试一次。没有可复制的来源时保持空。
    """
    if _task_tools(task):
        return
    refs = [str(d) for d in (task.get("depends_on") or [])]
    refs += [str(d) for d in (extra_refs or ())]
    best = None
    for ref in dict.fromkeys(refs):
        source = by_id.get(ref) or {}
        tools = _task_tools(source)
        if not tools:
            continue
        status = str((results.get(ref) or {}).get("status") or "")
        rank = 0 if status and status != "ok" else 1
        if best is None or rank < best[0]:
            best = (rank, tools)
    if best is not None:
        task["tools"] = list(best[1])


def apply_proposal(proposal, by_id, tasks, results, max_tasks):
    """应用 replanner 的提案——支持**回溯式**修改尚未执行的计划。

    提案可以是（向后兼容的）任务数组，也可以是对象：
      {"add": [task...], "drop": ["id"...], "replace": [task...]}   // revise/cancel 为别名

    **安全边界**：只能改**尚未执行**的任务。已执行的任务不可删改（尝试会被记入
    `ignored` 而不生效）——本编排器不会回滚已经产生的副作用（比如已改的文件）。

    非法项（id 冲突、依赖未知、已执行）**逐条忽略**，绝不抛异常。
    返回 {"added","dropped","replaced","ignored","changed"}。
    """
    delta = {"added": [], "dropped": [], "replaced": [], "ignored": [], "changed": False}
    if not proposal:
        return delta
    if isinstance(proposal, list):
        proposal = {"add": proposal}
    if not isinstance(proposal, dict):
        return delta

    def _unexecuted(tid):
        return tid in by_id and tid not in results

    # ① replace：原地改写未执行任务的 role/task/deps（先做，便于后续按新定义判断）
    raw = proposal.get("replace") or proposal.get("revise") or []
    if isinstance(raw, list) and raw:
        try:
            norm = parse_plan(raw, known_ids=set(by_id), max_tasks=max_tasks)
        except PlanError:
            norm = []
        for index, t in enumerate(norm):
            tid = t["id"]
            if not _unexecuted(tid):
                delta["ignored"].append(f"replace:{tid}(已执行或不存在)")
                continue
            raw_item = raw[index] if index < len(raw) and isinstance(raw[index], dict) else {}
            refs = [tid, *(raw_item.get("context_from") or ())]
            _inherit_replan_tools(t, by_id, results, extra_refs=refs)
            by_id[tid].update({
                "role": t["role"], "task": t["task"],
                "depends_on": t["depends_on"], "optional": t["optional"],
                "parallel_safe": t.get("parallel_safe", True),
                "persona": t.get("persona", ""), "tools": list(t.get("tools") or []),
                "mcp": t.get("mcp", "auto"),
                "reflection": bool(t.get("reflection", True)),
            })
            delta["replaced"].append(tid)

    # ② drop：取消未执行任务；其下游会在调度时被判为 blocked
    raw = proposal.get("drop") or proposal.get("cancel") or []
    if isinstance(raw, str):
        raw = [raw]
    if isinstance(raw, list):
        for tid in raw:
            tid = str(tid).strip()
            if not _unexecuted(tid):
                delta["ignored"].append(f"drop:{tid}(已执行或不存在)")
                continue
            was_optional = bool(by_id[tid].get("optional"))
            by_id.pop(tid, None)
            tasks[:] = [x for x in tasks if x["id"] != tid]
            # 保留 optional 标记：任务被移出 by_id 后，下游/整体成败判定仍要能读到它
            results[tid] = {"status": "dropped", "conclusion": "", "steps": 0,
                            "error": "被重规划取消（其下游将被阻断）", "elapsed_ms": 0,
                            "optional": was_optional}
            delta["dropped"].append(tid)

    # ③ add：追加补救任务（可依赖已完成的任务）
    raw = proposal.get("add") or proposal.get("tasks") or []
    room = max(0, max_tasks - len(tasks)) if max_tasks > 0 else len(raw or [])
    if isinstance(raw, list) and raw and room:
        try:
            norm = parse_plan(raw, known_ids=set(by_id), max_tasks=max_tasks)
        except PlanError:
            norm = []
        for index, t in enumerate(norm):
            tid = t["id"]
            if tid in by_id or tid in results:
                delta["ignored"].append(f"add:{tid}(id 冲突)")
                continue
            if any(d not in by_id and d not in results for d in t["depends_on"]):
                delta["ignored"].append(f"add:{tid}(依赖未知)")
                continue
            raw_item = raw[index] if index < len(raw) and isinstance(raw[index], dict) else {}
            _inherit_replan_tools(t, by_id, results,
                                  extra_refs=raw_item.get("context_from") or ())
            by_id[tid] = t
            tasks.append(t)
            delta["added"].append(tid)
            if len(delta["added"]) >= room:
                break

    delta["changed"] = bool(delta["added"] or delta["dropped"] or delta["replaced"])
    return delta


def run_plan(tasks, runner, synth_runner=None, max_parallel=4, on_event=None,
             replanner=None, max_replans=0, max_tasks=None,
             budget_session="", vram_provider=None, cost_aware=False,
             max_steps=None, resume=None, checkpoint=None):
    """迭代调度任务图（支持**动态重规划**）。

    runner(task, context) -> {"status": "ok"|"failed"|"pending", "conclusion": str,
                              "steps": int, "error": str}
      context = {上游任务id: 上游结论}（仅含非空结论）
    synth_runner(tasks, results) -> str（可选，结果合成/冲突标注）
    replanner(failed_tasks, results, attempt) -> list[task] | None（可选）
      某轮有任务失败时调用，返回**补救任务**（可依赖已完成的任务）。
      返回空/非法/抛异常都视为"不再重规划"。最多调用 max_replans 次。

    调度语义：pending/running/unknown 的下游继续等待，不提前阻断；rejected/skipped
    向下游传播 skipped，普通失败仍传播 blocked。resume 可恢复既有 results/waves/
    revisions，已完成结果不会重跑。只有不存在 pending/running/unknown 时才执行合成并
    返回 final=True。checkpoint 与 on_event 分离，持久化失败不会被埋点异常处理吞掉。
    单个任务异常只影响它自己。
    """
    t0 = time.monotonic()
    # 接受"原始任务"或"已 parse_plan 过的任务"两种入参（幂等规范化，避免调用方踩坑）
    task_limit = MAX_TASKS if max_tasks is None else max(0, int(max_tasks))
    tasks = parse_plan(list(tasks), max_tasks=task_limit)
    topological_waves(tasks)          # 静态校验：先炸出循环依赖
    limit_tasks = task_limit
    resume = resume or {}
    results = copy.deepcopy(resume.get("results") or {})
    blocked = {tid: str(r.get("error") or "") for tid, r in results.items()
               if r.get("status") == "blocked"}
    skipped = {tid: str(r.get("error") or "") for tid, r in results.items()
               if r.get("status") == "skipped"}
    rounds = copy.deepcopy(resume.get("waves") or [])
    replans = int(resume.get("replans") or 0)
    revisions = copy.deepcopy(resume.get("revisions") or [])
    dispatches = copy.deepcopy(resume.get("dispatches") or [])
    step_limit = max(0, int(max_steps or 0))
    steps_used = int(resume.get("steps_used") or 0)

    def _emit(kind, payload):
        if on_event:
            try:
                on_event(kind, payload)
            except Exception:  # noqa: BLE001 —— 埋点/通知失败不影响调度
                pass
        if checkpoint:
            checkpoint(kind, payload)

    # 批次内去重：合并完全相同的 (role, 任务) 副本，依赖重路由到保留副本
    tasks, _dropped, _remap = dedup_tasks(tasks, max_tasks=task_limit)
    by_id = {t["id"]: t for t in tasks}
    if _dropped:
        for _did in _dropped:
            results[_did] = {"status": "deduped", "conclusion": "", "steps": 0,
                             "error": "", "elapsed_ms": 0, "kept": _remap.get(_did),
                             "optional": True}
        _emit("dedup", {"dropped": _dropped, "remap": _remap})

    while True:
        runnable = []
        for t in tasks:
            tid = t["id"]
            if tid in results:
                continue
            settled, reason = _deps_state(tid, by_id, results)
            if not settled:
                continue
            if reason:
                is_skipped = any((results.get(dep) or {}).get("status") in {"rejected", "skipped"}
                                 for dep in t.get("depends_on") or [])
                status = "skipped" if is_skipped else "blocked"
                target = skipped if is_skipped else blocked
                target[tid] = reason
                results[tid] = {"status": status, "conclusion": "", "steps": 0,
                                "error": reason, "elapsed_ms": 0}
            else:
                runnable.append(t)
        if not runnable:
            break

        if step_limit and steps_used >= step_limit:
            for _t in runnable:
                results[_t["id"]] = {"status": "blocked", "conclusion": "", "steps": 0,
                                     "error": "达到工作流步数上限", "elapsed_ms": 0}
                blocked[_t["id"]] = "达到工作流步数上限"
            _emit("step_limit", {"limit": step_limit, "used": steps_used,
                                  "blocked": [_t["id"] for _t in runnable]})
            break

        # 成本/显存感知：预算已用尽则停止本轮调度（不空跑烧钱）
        _ctx_budget = pricing.check(budget_session) if cost_aware else {"ok": True}
        _vram_free = None
        if vram_provider is not None:
            try:
                _vram_free = vram_provider()
            except Exception:  # noqa: BLE001 —— 探测失败按无信息处理
                _vram_free = None
        if cost_aware and not _ctx_budget.get("ok"):
            for _t in runnable:
                results[_t["id"]] = {"status": "blocked", "conclusion": "", "steps": 0,
                                     "error": "预算已用尽，停止调度", "elapsed_ms": 0}
                blocked[_t["id"]] = "预算已用尽（%s）" % _ctx_budget.get("reason", "")
            _emit("budget", {"reason": _ctx_budget.get("reason", ""),
                             "blocked": [_t["id"] for _t in runnable]})
            break

        serial_wave = max_parallel <= 1 or any(not t.get("parallel_safe", True) for t in runnable)
        _emit("wave", {"wave": len(rounds), "tasks": [t["id"] for t in runnable],
                       "serial": serial_wave})

        def _run_one(t):
            _emit("task_started", {"id": t["id"]})
            ctx = {d: (results.get(d) or {}).get("conclusion", "") for d in t["depends_on"]}
            ctx = {k: v for k, v in ctx.items() if v}
            start = time.monotonic()
            try:
                out = runner(t, ctx) or {}
            except Exception as e:  # noqa: BLE001 —— 单个子任务失败不拖垮整图
                out = {"status": "failed", "conclusion": "",
                       "error": f"{type(e).__name__}: {e}"}
            out.setdefault("status", "ok")
            out.setdefault("conclusion", "")
            out.setdefault("steps", 0)
            out["elapsed_ms"] = int((time.monotonic() - start) * 1000)
            return t["id"], out

        if serial_wave:
            # 一个不安全任务会让整波失去并行资格；串行也需隔离上下文修改。
            for t in runnable:
                tid, out = contextvars.copy_context().run(_run_one, t)
                results[tid] = out
                steps_used += int(out.get("steps") or 0)
                _emit("task", {"id": tid, "status": out.get("status"), "result": out})
        else:
            with ThreadPoolExecutor(max_workers=min(max_parallel, max(1, len(runnable)))) as ex:
                # A separate Context is required for each concurrent task; sharing
                # one Context across running threads raises and loses project scope.
                futures = [ex.submit(contextvars.copy_context().run, _run_one, t)
                           for t in runnable]
                for f in futures:
                    tid, out = f.result()
                    results[tid] = out
                    steps_used += int(out.get("steps") or 0)
                    _emit("task", {"id": tid, "status": out.get("status"), "result": out})
        rounds.append([t["id"] for t in runnable])

        # A planner/dispatcher is allowed to return a structured task list.
        # Materialize it only after that agent completed, so the main Agent
        # remains the authority that validates and dispatches the next wave.
        # This keeps simple plans simple while enabling file decomposition to
        # create the exact number of execution agents actually needed.
        for planner_task in runnable:
            if planner_task.get("role") not in {"planner", "dispatcher"}:
                continue
            planner_result = results.get(planner_task["id"]) or {}
            if planner_result.get("status") != "ok":
                continue
            proposed = extract_dispatch_tasks(
                planner_result.get("conclusion"), planner_id=planner_task["id"])
            if not proposed:
                continue
            delta = apply_proposal({"add": proposed}, by_id, tasks, results, limit_tasks)
            if delta["added"]:
                item = {"kind": "dispatch", "planner": planner_task["id"],
                        "added": list(delta["added"]),
                        "ignored": list(delta.get("ignored") or [])}
                dispatches.append(item)
                revisions.append({"attempt": len(revisions) + 1, **item})
                _emit("dispatch", item)

        failed = [t for t in runnable if (results.get(t["id"]) or {}).get("status") == "failed"]
        if failed and replanner is not None and replans < int(max_replans):
            _ctx = {"budget": _ctx_budget, "vram_free": _vram_free,
                    "attempt": replans + 1, "cost_aware": cost_aware}
            try:
                if _replanner_accepts_ctx(replanner):
                    proposal = replanner(failed, dict(results), replans + 1, _ctx)
                else:
                    proposal = replanner(failed, dict(results), replans + 1)
            except Exception:  # noqa: BLE001 —— 重规划失败按"不再重规划"处理
                proposal = None
            delta = apply_proposal(proposal, by_id, tasks, results, limit_tasks)
            if delta["changed"]:
                replans += 1
                revisions.append({"attempt": replans, **{k: delta[k] for k in
                                                         ("added", "dropped", "replaced", "ignored")}})
                _emit("replan", {"attempt": replans, "added": delta["added"],
                                 "dropped": delta["dropped"], "replaced": delta["replaced"]})
                continue
        # 不再重规划：失败者的下游由下一轮 _deps_state 标记为 blocked

    unsettled = any(r.get("status") in {"pending", "running", "unknown"}
                    for r in results.values())
    merged = ""
    if not unsettled and synth_runner and any(r.get("status") == "ok" for r in results.values()):
        try:
            merged = synth_runner(tasks, results) or ""
        except Exception as e:  # noqa: BLE001 —— 合成失败退回只给各任务结论
            merged = f"（结果合成失败：{type(e).__name__}: {e}）"

    return {
        "final": not unsettled,
        # 注意：被 drop 的任务已从 by_id 移除，这里必须用 .get / 结果标记兜底
        "ok": all((r.get("status") == "ok") or _is_optional(tid, by_id, results)
                  for tid, r in results.items()),
        "tasks": [dict(task) for task in tasks],
        "waves": rounds,
        "order": list(results.keys()),
        "results": results,
        "blocked": sorted(blocked),
        "skipped": sorted(skipped),
        "merged": merged,
        "replans": replans,
        "steps_used": steps_used,
        "revisions": revisions,
        "dispatches": dispatches,
        "deduped": {"dropped": _dropped, "remap": _remap},
        "dropped": [tid for r in revisions for tid in r.get("dropped", [])],
        "n_tasks": len(tasks),
        "n_ok": sum(1 for r in results.values() if r.get("status") == "ok"),
        "n_failed": sum(1 for r in results.values() if r.get("status") == "failed"),
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
    }


def format_report(report, max_conclusion=400):
    """把 run_plan 的结果渲染成给模型阅读的文本（工具 Observation 用）。"""
    lines = [
        f"编排完成：{report['n_tasks']} 个任务 / {len(report['waves'])} 波，"
        f"成功 {report['n_ok']}、失败 {report['n_failed']}、阻断 {len(report['blocked'])}，"
        + (f"重规划 {report.get('replans', 0)} 次，" if report.get("replans") else "")
        + f"耗时 {report['elapsed_ms']}ms。"
    ]
    for tid in report["order"]:
        r = report["results"].get(tid, {})
        status = r.get("status")
        mark = {"ok": "ok", "failed": "FAIL", "blocked": "BLOCKED",
                "dropped": "DROPPED", "deduped": "DEDUP"}.get(status, status)
        if status == "ok" and r.get("degraded"):
            mark = "ok(部分)"   # 子代理未在步数内收尾，结论是过程要点兜底
        body = (r.get("conclusion") or "").strip()
        if status != "ok":
            body = (r.get("error") or body or "").strip()
        if len(body) > max_conclusion:
            body = body[:max_conclusion] + "…（截断）"
        lines.append(f"- [{mark}] {tid}（{r.get('elapsed_ms', 0)}ms）：{body or '（无内容）'}")
        # 失败/被取消的任务补一行轨迹摘要：让下游/用户看得见"它到底试了什么"
        steps = (r.get("trace") or {}).get("steps") or []
        if status in ("failed", "dropped") and steps:
            chain = " → ".join(str(s.get("action") or "?")[:40] for s in steps)
            lines.append(f"    轨迹（{len(steps)} 步）：{chain}")
    for rev in report.get("revisions") or []:
        bits = []
        if rev.get("added"):
            bits.append("追加 " + "、".join(rev["added"]))
        if rev.get("dropped"):
            bits.append("取消 " + "、".join(rev["dropped"]))
        if rev.get("replaced"):
            bits.append("改写 " + "、".join(rev["replaced"]))
        if bits:
            lines.append(f"· 第 {rev.get('attempt')} 次重规划：" + "；".join(bits))
    if report.get("merged"):
        lines.append("\n【合成结论】\n" + report["merged"])
    return "\n".join(lines)
