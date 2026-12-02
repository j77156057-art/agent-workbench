# 记忆系统 v2 · P0 规格

> 状态：记忆系统 v2 P0 + P1 完成（含学习闭环、真实迁移、bge-m3 语义、记忆评测与宪法闸门，2026-10-31；真实设置已开启）。
> 开关：全部新路径挂在 `DOCMIND_MEMORY_V2` 下，**默认关**；关时提示词与行为和今天逐字节一致。
> 关联：`docs/agent-architecture-review.md`（分层审查）。经验记忆（self-verify）的设计稿为内部文档，不随公开仓库分发。

## 0. 目标与非目标

**目标**：把现在的"逐轮转写 + 关键词召回"升级成三层作用域、六层内容的记忆系统：宪法常驻、共享层按证据晋升、任务书跨窗口、会话私有用钩子抗压缩、回执与评分驱动学习。

**非目标（P0 不做）**：晋升全自动、多窗口冲突自动合并、跨设备同步、图数据库。

**P0 完成判据**：分层可读写、索引可重建、宪法生效且可审计、任务书完成态受回执约束、星级可归因、上下文面板可查看并编辑、旧库迁移幂等、flag 关时零回归。

## 1. 三层作用域与六层内容

| 作用域 | 层 | 内容 | 写者 |
|---|---|---|---|
| global | 常驻守则（旧编号 L0，已废弃） | 身份、不可越界、证据纪律、升级规则、记忆边界 | 仅用户（模型只能提案） |
| global | 用户画像（旧编号 L1，已废弃） | 用户声明 + 确定性学习计数 | 用户 / 系统 |
| global | 共享记忆（旧编号 L2，已废弃） | 事实、教训、技能 | 模型提炼 → 晋升门；技能需审批 |
| project | 任务书（旧编号 L3，已废弃） | 目标、条目、状态、回执引用 | 模型写，状态由回执裁决 |
| project | 项目规则 | `DOCMIND_RULES.md`（已有） | 用户 / 分区初始化 |
| session | 会话钩子（旧编号 L4，已废弃） | 结构化回合、钩子、错误账本 | 系统自动 |
| session | 归档 | 快照、摘要、交接包 | 后台任务 |

## 2. 目录与文件格式

```
.docmind/memory/
  constitution.md                 # 常驻守则
  profile/declared.md             # 用户画像声明
  profile/learned.json            # 用户画像确定性计数（可清空）
  shared/facts/<id>.md
  shared/lessons/<id>.md
  shared/skills/<name>/SKILL.md   # 沿用现有 skills.py 格式
  shared/index.sqlite3            # 可重建索引
  projects/<prj-id>/
    taskbook.json  taskbook.md
    events.jsonl                  # 追加式事件日志
    receipts/<id>.json            # 系统写，append-only
    session/<sid>/episodes.jsonl
    session/<sid>/hooks.md
    session/<sid>/errors.md
    session/<sid>/feedback.jsonl
    archive/legacy/               # 迁移产物（只读）
  ledger.jsonl                    # 写入/晋升/退休/删除/编辑审计
  metrics/<date>.jsonl            # 固化与注入计量
```

### 2.1 constitution.md

```yaml
---
version: 3
updated: 2026-10-30T12:00:00+08:00
hash: sha256:...          # 正文 + clauses 的哈希，用于审计与变更留痕
clauses:
  - id: C-001
    text: 未经用户明确批准，不得 push、强推或改写已发布历史
    machine_check: git_push_requires_approval
    enforced_by: tools.py:COMMAND_BLACKLIST
---
正文（人读；模型读到的是正文 + clauses 摘要）
```

哈希只做审计，不做访问控制；"模型改不了"靠**没有写入路径**保证。

### 2.2 记忆条目

```yaml
---
id: mem-...
kind: fact | lesson | skill_ref
scope: global | project | session
status: candidate | active | superseded | retired
confidence: 0.0-1.0      # 由回执/采纳生成，模型不可直写
importance: 0.0-1.0
usage: 0
edges: [{type: derived_from|supersedes|used_in|refines, to: id}]
receipts: [rc-...]
created: ...  updated: ...  last_used: ...
---
正文（≤600 字符）
```

学习状态（confidence/importance/usage/edges）必须落在文件里，索引重建不丢失。

### 2.3 回合记录（会话钩子，旧编号 L4）

```json
{"id":"ep-...","ts":"...","session":"...","task":"...","goal":"...",
 "actions":[{"tool":"...","ok":true,"digest":"..."}],
 "result":{"status":"ok|fail|partial","summary":"..."},
 "decisions":["..."],"errors":[{"sig":"...","cause":"..."}],
 "next":"...","receipts":["rc-..."],"tokens":{"in":0,"out":0}}
```

原文只留在会话文件；episode 只存结构化摘要，**不存逐字长文**。

### 2.4 钩子与错误账本

```json
{"id":"hk-...","kind":"fact|decision|error|user_agreement","text":"...",
 "source_turn":"...","verified":true,"pinned":true}
```

错误账本：`{sig, cause, fix, verified, occurrences}`；`sig` 为归一化错误签名（类型 + 文件 + 行）。

### 2.5 回执与评分

```json
{"id":"rc-...","type":"test|verify|command|merge|review","cmd":"...",
 "result":"pass|fail|uncertain","evidence":"...","ts":"...","session":"...","task":"..."}
{"id":"fb-...","stars":1,"task":"...","session":"...",
 "memories_used":["..."],"memories_written":["..."],"ts":"..."}
```

回执由系统写，模型不可改；评分仅用户可写。

## 3. 索引（可重建）

表：`items / edges / vectors / usage / receipts_ref` + FTS5 关键词表。

- 写入顺序：文件 → 索引；文件是事实来源。
- `body_hash` 变更检测：启动时与 `rebuild --verify` 时比对，手工改文件会被发现并重新索引。
- 重建：`python -m agent_runtime.memory rebuild` 扫文件重建全表；向量只对 hash 变化的条目重算。
- 验收：删掉 `index.sqlite3` 后重建，条目、边、评分、用量与删前一致。

## 4. 注入顺序、优先级与预算

1. 系统工具规范（现状，不动）
2. 常驻守则（≤600 字符，带 version）
3. 用户画像（≤500）
4. 项目规则（已有）
5. 共享记忆 pinned（≤5 条 / ≤800 字符）
6. 任务书摘要（≤400，未完成前 8 项 + 下一件事）
7. 会话钩子 + 压缩摘要（≤600）
8. 历史滑窗 + 当前问题

前 7 块顺序固定、内容稳定，利于 prompt 缓存。优先级：**平台安全 > 常驻守则 > 当前明确请求 > 项目规则 > 用户画像 > 记忆**。

每回合把实际注入块写入 turn trace：`injection: [{layer_key, chars, hash, text}]`，供上下文面板与验收测试对账。

## 5. 宪法与代码闸门

| 条款 | machine_check | 执行点 |
|---|---|---|
| 禁强推 / 改写已发布历史 | `git_force_push_blocked` | 命令黑名单 |
| 提交 / 推送需批准 | `git_push_requires_approval` | 审批层 |
| 无回执不得声称完成 | `done_requires_receipt` | 任务书状态机 |
| 不得写常驻守则（旧编号 L0） | `constitution_readonly` | 存储层路径守卫 |
| 不得把密钥写进记忆 | `secret_rejected` | scrub + 写入拒绝 |
| 危险 / 递归删除需确认 | `destructive_needs_confirm` | 命令闸门 |
| 跨项目晋升须脱敏 | `promotion_scrubbed` | 晋升门 |
| 删除记忆 / 技能需确认 | `memory_delete_needs_confirm` | 审批层 |

其余条款标注"提示级"，不假装能强制。宪法加载器：注入前校验 hash；不一致 → 记 ledger + 版本提示，但仍注入（文件归用户所有）。

## 6. 写入路径

```
回合结束（同步、无模型）
  ├─ episode + hooks + errors + receipts
  └─ 评分卡（仅交付型回合）

后台（异步、单 worker）
  ├─ 候选抽取 → ADD / UPDATE / DELETE / NOOP
  ├─ 去重合并；冲突标 superseded（保留"曾经为真"）
  └─ 评分 / 衰减；候选晋升（不自动 pin）
```

晋升门（session/project → global）硬条件：≥1 张验证回执 ∧ ≥1 次采纳/复用 ∧ 通用性检查（脱敏、去路径、去客户名、脱离项目可读懂）。技能只能提案 → 用户批准。

**P0-4 实现说明**：项目候选写在 `projects/<pid>/facts|lessons/`；晋升门校验"通过的 test/verify/merge 回执 + 采纳（4–5 星或复用≥2）+ 通用化（拒绝密钥/项目标识/强上下文指代，绝对路径替换为 `<path>`）"。晋升后 `confidence=0.85`，`importance≥0.7` 才自动 pin；未 pin 的共享条目只进索引，不进每轮提示词。实时固化由单 worker 异步执行，跳过未完成/平凡轮，失败只计量；模型可用 `DOCMIND_MEMORY_MODEL` 单独指定（仅限同 provider，否则回退主模型）。

## 7. 任务书

- 模型按判据自评：跨回合 / 从零建项目 / 步骤 >5 且相互依赖 / 用户要计划。**不阻断开工。**
- 系统兜底：连续 15 次工具调用、或即将压缩、或会话结束仍有未完成多步工作且任务书为空 → 从 journal 草拟，下一轮请模型确认。
- 状态机：`todo → doing(窗口租约) → done-pending-merge → done`。
- `done` 只认"回执 + 合并记录"；用户可强制完成，但写 `user_override` + ledger。

**P0-3 实现说明**：模型自评入口复用现有 `dev_plan`——当前计划 ≥3 项才镜像成任务书；长任务跑满 15 步仍无任务书时由系统草拟。计划条目被勾选只进入 `done_pending_merge`，必须再由验收回执和合并引用才能转 `done`。

## 8. 星级反馈

- 对话下方小卡片：五颗星 + 确定，可忽略；只在交付型回合出现（写了文件 / 跑了验证 / 勾掉任务书条目）。
- 评分挂任务书 id；没有则挂本轮交付。归因到本次"用到的 + 写入的"记忆。
- 4–5 星：相关记忆 confidence +0.05（封顶 1.0），计一次采纳；3 星中性；1–2 星：相关记忆**晋升冻结**，错误账本记一条，不删除。
- API：`POST /api/feedback/task`；存储 `feedback.jsonl`；下一轮最多带一句"上一任务 N 星"。

**P0-3 实现说明**：前端在"交付型回合"（后端 final 带 `deliverable`）的答案下方显示五颗星 + 确定/忽略；提交走 `POST /api/feedback/task`，落 `session/<sid>/feedback.jsonl`。P0 先存外部信号（`memories_used/written` 暂为空），归因与置信增减在 P4 接晋升时消费。

## 9. 上下文面板（查看 + 编辑）

### 9.1 交互

- 入口：对话输入区新增"上下文"按钮（图标 + tooltip「查看本项目装载的记忆」）；点击打开**右侧抽屉**，不遮挡对话。
- 抽屉结构：顶部总览（本次注入总字符 / 预算、生效时机「下一回合」）；下方按层分页：
  `宪法 / 画像 / 共享记忆 / 任务书 / 钩子 / 项目规则 / 历史摘要`。
- 每层显示：渲染文本、字符数 / 上限、来源徽标（用户 / 系统 / 模型 / 回执）、可编辑状态。
- 双视图：「下一回合将注入」（默认，可编辑）与「上一回合实际注入」（只读，来自 turn trace `injection`）。
- Agent 树页展示每个派发节点的角色、层级、有效工具、额度与运行状态。安全的同会话/同项目直接子代理登记后立即进入 `running → completed`；只有跨层、跨项目、扩权、超限或无法证明安全的节点显示为 `pending` 并提供批准/拒绝。直接节点同样占用分支额度，普通工具审批不因派发免批而绕过。批准 pending 只执行该分支，不承诺原 DAG 自动续跑。

### 9.2 可编辑范围

| 层 | 可编辑 | 规则 |
|---|---|---|
| 常驻守则 | 是（仅用户） | 二次确认 + 版本自增 + ledger；提示"影响所有项目" |
| 用户画像 | 声明可编辑；学习计数只读 + 一键清空 | 保存即生效 |
| 共享记忆 | 文本 / pin / 删除 | 全局条目二次确认；编辑后 `source=user_edit`、`receipts=[]`、`confidence=0.5`、晋升冻结至重新验证；删除需确认 |
| 任务书 | 条目文本 / 勾选 / 排序 | `done` 需回执或 `user_override` |
| 会话钩子 | 文本 / pin / 删除 | 保存即生效 |
| 会话钩子 episodes | **只读** | 系统证据，不进编辑面 |
| 项目规则 | 只读（给"打开文件"入口） | 避免面板与 ingest 双写 |
| 历史摘要 | 只读 | 由压缩任务生成 |

### 9.3 生效与并发

- 编辑写文件 → 更新索引 → **下一回合生效**；面板显示"已保存，下回合生效"。
- 乐观并发：`PUT` 带 `base_version`（文件 `updated` 哈希），冲突返回 409，面板提示"另一窗口已修改，请刷新"。
- 文件写入原子化（tmp + `os.replace`）；多窗口共享 project 状态，靠 `file_locks` 串行化。

### 9.4 安全

- 用户编辑仍属"记忆文本"，除常驻守则外**不是指令**，面板展示该提示。
- 写入前跑密钥扫描（C-005）：命中 → 拒绝并说明，不静默脱敏。
- 所有编辑 / 删除写 ledger（层、条目、diff hash、时间）。

### 9.5 API

```
GET    /api/memory/context?session_id=&project_id=&mode=next|last
PUT    /api/memory/constitution        {body, base_version}
PUT    /api/memory/profile/declared    {body}
PATCH  /api/memory/items/{id}          {title?, body?, pinned?}   # 共享记忆
DELETE /api/memory/items/{id}?confirm=true
PATCH  /api/memory/hooks/{id}          {text?, pinned?}
PATCH  /api/memory/taskbook/items/{key} {text?, done?, order?}
POST   /api/memory/reindex
```

前端：`ChatComposer.vue` 增加 `memory` 事件；新增 `MemoryContextPanel.vue`；`frontend/src/workbench/api/memoryPanel.ts`。

**P0-5 实现说明**：面板已落地——输入区「记忆」按钮打开右侧抽屉（Teleport 到 body，避免被对话台定位上下文裁切），按层显示字符/预算，支持「下一回合 / 上一回合」双视图；常驻守则、用户画像、共享记忆、任务书、会话钩子可直接编辑，episodes / 错误账本 / 项目规则 / 历史摘要只读。用户画像编辑沿用现有画像接口（SQLite），文件化的 `profile/declared.md` 留到 P1。"可召回但未注入"按 §15 决策留到 P1，面板只显示已注入项。

## 10. 固化模型设置

- 新设置 `DOCMIND_MEMORY_MODEL`：空 = 跟随主模型（默认）；或 `provider:model` 显式指定。
- 设置页「长期记忆」分区新增下拉：跟随主模型 / 指定模型；保存后落 `runtime` + `.docmind_state.json`。
- 运行时：显式模型不可用 → 记录一次告警，回退主模型 clone，**不丢回合**。
- 计量记录**实际生效模型**；报告单列"固化成本占比"。

**P0-4 实现说明**：配置层已支持 `get_memory_model/set_memory_model`（runtime 优先、env `DOCMIND_MEMORY_MODEL` 回落、重启恢复）；设置页下拉在 P0-5 补。显式模型只在同 provider 下生效，避免把 A 家的 Key 发到 B 家端点。

**P0-5 实现说明**：设置页「智能体」分区新增「分层记忆 v2」开关与固化模型输入（留空 = 跟随主模型），切换即时落盘；浏览器实测开关回显与 `GET/POST /api/memory-settings` 一致。

## 11. 迁移

旧库只读导出，幂等可重跑：

| 来源 | 去向 |
|---|---|
| 462 条逐字 episode | `archive/legacy/episodes.jsonl`（不注入） |
| 40 条蒸馏摘要 | `shared/facts/` 候选（低置信、不 pin） |
| 13 条已退休 | 归档保留 |
| 1 fact + 1 preference | 用户画像/共享记忆（preference 保留原文证据） |
| 352 条 checkpoint | `archive/legacy/checkpoints/`（保留 30 天） |
| experience 集合 | 共享记忆 lessons（带 project_id 来源） |
| skills | 原地不动 |
| plan-v1.json | 任务书草稿 |

全程 ledger；旧库不改动；跑两遍结果一致。

**P0-4 实测（当前环境旧库）**：归档 464 条、共享候选 41 条、偏好 1 条、checkpoint 352 条、experience 23 条、退休 13 条；第二次运行直接跳过；`--force` 不产生重复文件。旧库以只读 URI 打开。

## 12. 计量（不设硬预算）

先测后定阈值：

- 每次固化：模型、tokens in/out、延迟、ops 数、跳过原因、积压数。
- 每回合：各层注入字符、检索命中、评分卡出现 / 作答。
- 任务小时汇总：`python -m agent_runtime.memory report --by task-hour`，输出每小时任务成本与 p50/p95。
- 结构性控制（不是预算）：单 worker；前台生成时暂停；积压 >1 时合并为一次调用；同会话 10 分钟 >20 次触发则退避 10 分钟；提供商报错跳过。
- 可选软上限：设置页可填每日上限，默认"不限"。
- 定阈值：跑满 2 周或 1000 轮后，按 p95 的 2 倍给出建议值，用户确认后启用。

**P0-4 实现说明**：计量落在 `metrics/<date>.jsonl`；`python -m agent_runtime.memory report` 汇总调用数、token、p50/p95、晋升数。结构性控制已实现：单 worker、同会话在跑则跳过、平凡轮跳过、LLM 异常只计量。仍未设任何硬预算。

## 13. 验收测试

1. flag 关：提示词与今天逐字节一致（含 309 校准）
2. 注入顺序与各层字符上限
3. 宪法 hash 变更 → ledger + 版本递增
4. 索引删除后重建 → 条目 / 边 / 评分 / 用量一致
5. 回合记录不含逐字长文；压缩后钩子仍在
6. 无回执的任务条目标不了 done；`user_override` 有审计
7. 1 星 → 相关记忆晋升冻结、不删除；5 星 → 置信增长封顶并计采纳
8. 晋升门拦截含路径 / 密钥的条目
9. 迁移跑两遍一致，旧库未被修改
10. 固化 worker：跳过平凡轮、积压合并、前台优先、失败不破坏数据
11. 任务书兜底：15 步无任务书 → 自动草稿
12. 上下文面板：显示内容与 turn trace `injection` 对账一致；编辑下回合生效；409 冲突；密钥拒绝；删除需确认
13. 固化模型设置：默认跟随主模型；显式模型生效；不可用回退并告警

**P0 完成验收（2026-10-31）**：后端 **271 passed**（memory v2 53 + trace/记忆/prompt/plan/hooks/API）；前端 **158** 个 node 测试通过，`vue-tsc` 与 `vite build` 通过。Edge 实测：上下文面板 7 层显示、宪法编辑保存后 `version 0→1` 且 `raw` 持久化、钩子添加/删除、失败回执拦截与用户覆盖；设置页 v2 开关回显与服务端一致；普通回答不弹满意度卡，交付型回合弹并成功写入 `feedback.jsonl`。

## 14. 接线点与实施顺序

新增包 `agent_runtime/memory/`：
`store / index / constitution / profile / episodes / hooks / receipts / taskbook / consolidate / promote / feedback / context_panel / migrate / metrics`

改动点：`agent.py`（注入位置与 flag、turn trace `injection`）、`api.py`（memory / feedback 端点）、`ChatComposer.vue` + `MemoryContextPanel.vue`（上下文面板）、`SettingsView.vue`（固化模型）、`plan_state.py`（任务书适配）、`verification_gate.py`（回执来源）。

实施顺序（每步一个 commit，flag 默认关）：

- **P0-1** 骨架：目录、文件存储、索引与重建、宪法加载与注入、flag 与回归测试
- **P0-2** 私有层：结构化回合、钩子、错误账本、回执
- **P0-3** 任务书：事件日志、状态机、回执裁决、系统兜底
- **P0-4** 共享层：晋升门、评分、固化 worker（计量优先）、迁移
- **P0-5** 界面：上下文面板（查看 + 编辑 + 审计）、星级卡、固化模型设置

## 15. 已定的小决策（2026-10-30）

1. **上下文面板 P0 只展示"已注入"条目**；"可召回但未注入"留到 P1，UI 预留折叠位。
2. **用户直接编辑共享记忆**后：`source=user_edit`、清空 `receipts`、`confidence=0.5`、晋升冻结直到重新验证；用户仍可显式 pin（用户意图高于自动门）。
3. **"须知"不单独成层**：并入项目规则 + 开工检查清单，避免第四块常驻内容。

## 16. P1 增量（2026-10-31）

本轮完成四项：按需检索、关联边、画像文件化、真实成本校准。P0 的六个层与开关不变。

### 16.1 按需检索（可召回未注入）
- `index.search` 按关键词打分并叠加 pin 分，**按当前项目隔离**（`global` + 当前项目），项目候选（status=candidate）也在检索范围内；索引新增 `body` 与 `project` 列，旧索引自动补列。
- `memory_search` 在 v2 开启时合并 v2 检索结果（带 `source=memory_v2`、scope、置信、关联来源），v2 关时输出保持旧形状。
- 语义召回：`memory_semantic`（设置页 v2 分区）或旧 `memory_embed` 开启时，重建索引会为条目写向量，检索按 `0.35·语义 + 0.20·关键词 + 0.20·重要度 + 0.15·置信 + 0.10·时效` 排序；嵌入后端故障自动退化为关键词。注意：当前环境 Ollama 尚无 `bge-m3` 时会退回本地哈希（非语义），要真实语义需选 qwen 嵌入或先拉取 `bge-m3`。
- 上下文面板「共享记忆」下新增「可召回但未注入」折叠区：共享未 pin 条目可直接 pin，项目候选可点「晋升」；晋升失败会展示具体原因（缺回执/缺采纳/通用化不通过）。

### 16.2 关联边
- 边类型：`supersedes / derived_from / used_in / refines / contradicts`；存储在条目 frontmatter 的 `edges`，索引同步到 edges 表。
- 晋升保留边；`POST/DELETE /api/memory/items/{id}/links` 增删；检索对前 3 条结果做 1 跳扩展（同样受项目隔离约束），返回 `related_to`。
- 面板支持增加/解除边：在 pin 条目下选择类型、填目标 id 即可；浏览器实测「解除 → 添加」两端生效。
- 语义召回已接入（见 16.1）；图数据库与 Personalized PageRank 仍未引入。

### 16.3 画像文件化
- 新增 `profile/declared.md`（frontmatter 存声明字段）与 `profile/learned.json`（只读镜像）。
- 首次读取从 SQLite 导入；旧接口/显式自我介绍更新 SQLite 后，下次读取按 `updated` 自动合并进文件；面板与 `PATCH /api/agent/profile` 在 v2 下写文件并镜像 SQLite。
- v2 开启时 Agent 注入改用文件画像；关闭时仍用旧 SQLite 画像，行为不变。

### 16.4 固化成本校准（真实 5 回合，qwen-plus）
只读任务（README/docs/memory 模块/测试/总结），`qwen-plus`，v2 开、旧蒸馏关：

| 项目 | 实测 |
|---|---|
| 主模型 | 11 calls / 477,962 in / 2,619 out / ¥0.1628（≈¥0.0326/轮） |
| 固化 | 5 calls / 3,383 in / 816 out / ¥0.0043（≈¥0.0009/轮），p50 3.6s / p95 4.9s |
| 记忆产物 | 5 个项目候选，0 晋升（无回执/采纳） |
| 外推（按轮数） | 60 轮 ≈ ¥2.01；120 轮 ≈ ¥4.01；200 轮 ≈ ¥6.69；固化约占 2.5% |

说明：这是**有界样本**，不是数小时长任务；外推假设每轮开销接近本样本（主模型 token 主要来自工具 schema/历史，长任务会波动）。固化已加 `max_output_tokens=1024`（qwen-plus 的 32768 上限下此前会 400），因此成本与延迟都受控；仍未设硬预算。

**完整 53 题长任务（qwen-plus，2026-10-31）**：只读黄金题库，排除 3 道会写文件的（G41/G43/G45），独立记忆/轨迹目录：

| 项目 | 实测 |
|---|---|
| 结果 | 53/53 完成；评测 **47 通过 / 6 失败，通过率 88.7%，平均分 0.96** |
| 运行 | 1440.5s（约 24 分钟），142 次工具动作 |
| 固化 | 49 calls / 4 keep=false / 0 error；28,601 in / 6,665 out；p50 4.7s / p95 7.3s；**¥0.0223** |
| 记忆产物 | 49 个项目候选，0 晋升（当时学习闭环未接；现在可采纳/按星级晋升） |
| 失败 | G50/G51 是 booklog 题但按 rag-agent 项目跑（项目不匹配）；G01 选 read_file 而非 grep；G26/G27 无工具动作；G42 复述了不该复述的原文 |

主模型精确账单未进 trace（golden runner 不记录 token）；按 5 回合样本 ¥0.0326/轮估算，53 题主模型约 ¥1.7。固化实测 ¥0.0223，仍只占约 1–2%。

### 16.5 仍未做
多用户/团队隔离（需要先定认证与共享边界）与跨设备同步（需要传输与冲突协议）。图检索已用本地 Personalized PageRank 落地（不引入外部图数据库）；其余（语义召回、边编辑、学习闭环、去重/保留、跨会话错误、bge-m3 语义、记忆评测、宪法闸门、真实迁移）均已落地。

### 16.6 应用状态与模型
- `.docmind_state.json` 已开启 `memory_v2: true`；默认模型现为 **opencode / deepseek-v4.1-flash**，Key 优先读环境变量 `OC_KEY`（其次 `OPENCODE_API_KEY`，最后全局密钥库）；`/api/config` 实测返回 `opencode/deepseek-v4.1-flash` + `has_key=true`，3 题冒烟 3/3 通过。
- qwen-plus 仍可用：`output_token_budget` 新增 qwen 厂商上限 32768，修复 `max_tokens` 400；5 回合与 53 题长任务均验证通过，可随时在设置里切回。
- 注意：opencode 的长任务曾在前 21 题后长时间无新结果（已停止）；短会话已验证正常。若长任务再次停滞，优先检查 opencode 会话/限流，或临时切回 qwen-plus。


### 16.7 学习闭环与真实迁移（2026-10-31）

- **候选采纳**：面板「可召回但未注入」里的项目候选新增「采纳」。采纳会生成 `review` 回执（`cmd=user_review`）、置 `adopted=true`、`usage+1`、清除冻结，并立即尝试晋升；成功后共享条目与索引同步 upsert。
- **星级归因**：4–5 星会对该 task 的候选生成 `review` 回执并采纳/晋升；1–2 星置 `promotion_frozen=true` 且 `evaluate` 拒绝晋升（不删除）；3 星中性。没有 task 的星级只统计，不做归因（防止误伤所有候选）。
- **复用计数**：`memory_search` 命中 v2 条目与采纳都会递增 `usage/last_used`，`pin_score` 的复用权重开始生效；索引 `touch` 同步。
- **索引一致性**：共享条目编辑、晋升、采纳、状态/pin 变化立即 `upsert_item`；`rebuild` 现在比较标题/状态/置信/重要度/pin/usage/时间，不再只看 body_hash。
- **真实迁移已执行（按原项目隔离）**：旧库只读导出 **471** 条归档、41 条事实 + 23 条经验教训（按原 scope 落项目候选、低置信、不 pin）、1 条偏好、354 条 checkpoint、23 条 experience、13 条退休；第二次运行 `skipped`；索引重建 **85 条，verified=true**。共享层 0（不再把项目记忆灌进 global）；当前项目候选 46 条可召回。第一轮误灌 global 的产物已移到 `archive/legacy/migrated-shared-*` 并按 scope 重跑。
- **验证**：后端 **283 passed**、前端 158 node、build/typecheck 通过；Edge 实测候选「采纳」后 1→0、提示「已采纳并 pin」、无控制台错误。


### 16.8 去重、保留与索引一致性（2026-10-31）

- **写入近似去重**：`create_candidate` 先找同 kind 的共享 active/项目候选；中文 bigram + 英文词 Jaccard，短句叠加 `SequenceMatcher`，阈值 0.88。命中则合并 receipts、重要度（取高）、usage、last_used，不再新增碎片；共享副本优先，不同 kind 不合并。
- **历史清理**：`python -m agent_runtime.memory dedupe --project <id>` 对存量候选做一次合并；当前环境 28 条检查、0 条命中（本轮候选彼此差异足够大）。
- **回合保留**：`episodes.jsonl` 超过 512KB 自动把旧行移到 `projects/<pid>/archive/episodes/`，保留最近 200 条；`latest` 仍只读尾部。
- **索引一致性**：`upsert_item` 在编辑/晋升/采纳/状态/pin 变化时立即同步行、边、FTS 与向量；`rebuild` 比较标题/状态/置信/重要度/pin/usage/时间，不再只看 body_hash。
- **验证**：后端 **289 passed**；前端 158 node、build 通过；历史去重 CLI 与真实迁移幂等均已实跑。

### 16.9 跨会话错误记忆（2026-10-31）

- `errors.record` 现在同时写会话账本与项目汇总 `projects/<pid>/errors.md`；同一错误签名跨窗口累计次数。
- 会话钩子（旧编号 L4）注入在会话错误之外追加「跨会话易错」，并排除本窗口已出现的签名，避免重复；总预算仍受 600 字符上限约束。
- 上下文面板会话钩子分开展示「本窗口易错点」与「跨会话易错点」，均为只读。
- 验收：后端 **288 passed**；跨会话签名计数、注入和面板数据均有测试覆盖。

### 16.10 bge-m3 语义后端与迁移隔离修正（2026-10-31）

- `ollama pull bge-m3` 完成（1.2GB，Ollama 0.40.13）；`EmbeddingClient` 实测 **1024 维、degraded=false**。
- 已落盘 `embedding_provider=ollama`、`embedding_model=bge-m3`、`memory_semantic=true`；索引重建 **85 条 / 85 个向量，5.5s**，混合检索的 `_semantic` 实测约 0.42–0.60。
- **迁移隔离修正**：原迁移把旧项目记忆写成 global 共享，检索会带出别的项目路径；已改为按原 scope 落项目候选（`project_item_id` 带项目前缀），旧 global 迁移产物归档后重跑。当前共享层 0，当前项目候选 46，跨项目不再互相召回。
- 注：语义向量按模型维度固定；若改用 qwen 嵌入需重建索引，避免维度不一致。

### 16.11 记忆评测与宪法闸门（2026-10-31）

**记忆专用评测**：`python -m agent_runtime.memory eval [--semantic]`
- 临时库种 6 条标准事实 + 6 条干扰项、6 个查询；同时跑晋升门（缺回执拒绝/采纳晋升）、历史去重、跨项目隔离、低星冻结。
- 实测：关键词 recall@3 **0.833 / MRR 0.833**；bge-m3 语义 **recall@3 1.0 / MRR 1.0**；7 项结构检查全 true。
- 每次运行使用临时记忆目录、结束清理，不污染真实库；`--semantic` 需要可用嵌入后端，失败时明确标注 `semantic_effective=false`。

**宪法条款代码闸门**：`agent_runtime/memory/gates.py`
- 8 条 `machine_check` 逐条绑定真实落点：C-001/002/006 命令黑名单、C-003 任务书回执门、C-004 无模型写入路径、C-005 密钥扫描、C-007 晋升脱敏、C-008 删除确认。
- 宪法加载时会校验并暴露 `gates_ok/missing_gates`；未绑定条款写入 ledger，面板常驻守则显示“未绑定闸门”。
- `tests/test_memory_gates.py` 对每条条款调用真实闸门做回归；`tests/test_memory_eval.py` 锁住评测最低线。
- 总回归：后端 **302 passed**；前端 158 node、build/typecheck 通过。

### 16.12 本地图检索 / Personalized PageRank（2026-10-31）

- 不引入 Neo4j 等外部图库：在现有 edges 表上做 **Personalized PageRank**，边按无向激活传播（关联/取代语义仍保留在边的 type 上）。
- 检索先用关键词 + 语义得到基础档序，再以 top-3 为种子做 PPR，把 1–2 跳关联条目带进结果（`_graph` 标记），并继续受项目隔离与状态过滤约束；无 edges 时回退到原来的 1 跳扩展。
- 测试：链式 A→B→C 中只查 A 的命中，PPR 仍能带出两跳 C；项目隔离与原有边测试保持通过。
- 总回归 **302 passed**。

### 16.13 长任务实测：钩子 / 压缩 / 固化质量（2026-10-31）

- **真实任务**：临时项目 ORCHID-2718，6 回合读代码、制造一次确定性读文件失败、修两个 bug、写决策文档、全量测试；用 `DOCMIND_SESSION_MAX_TURNS=4` 强制触发会话压缩；模型 opencode/deepseek-v4.1-flash。
- **自动钩子**：确实自动生成，但目前只有两类——工具失败（`error`）与用户明确“记住/约定”（`user_agreement`）；普通结论不会自动进会话钩子。首轮出现 4 条假/错钩子：pytest 缓存 `拒绝访问` 警告被 `_is_failure` 当失败、失败文本截到 400 字只剩警告头、钩子用 `journal.last_action` 把 `run_command` 失败标成 `grep`。已修：退出码 0 / 结构化 `ok:true` 直接判成功；`Turn.last_failure_tool` 记录真正失败工具；钩子按失败签名去重并只留 `FAILED/error` 行。
- **自动压缩**：压缩触发后摘要从 448 → 1110 → 1200 字符；首轮摘要因每轮只喂 400 字而丢掉两个 API 签名，且只追加不合并、无上限。已修：每轮源文本 1200 字、提示词只留长期事实/精确标识符/错误码、旧新摘要超 1200 时二次合并并封顶、硬截断带省略号。
- **压缩后记忆**：同会话重启（只靠摘要 + 保留轮次）能准确答出项目代号、三个 API 签名、`ERR_EMPTY_INPUT`、`ORCHID-2718 sum=6`、已废弃旧代号；新窗口通过 `memory_search` 也能召回 v2 候选与旧 episode。
- **长期记忆**：首轮 4 条候选，2 条有用，1 条“本轮未验证”中间态、1 条低价值；已修：`consolidate._trivial` 跳过明确“尚未完成验证”的回合。复测 3 条候选：规格偏差事实、终检清单、确定性读文件失败经验；0 条晋升（仍需回执 + 采纳/5 星 + 泛化，符合设计）。
- **候选时间失效**：固化时把最近 10 条项目候选一并交给模型；新回合若证明旧候选过时，输出 `supersedes` 旧 id。`promote.supersede` 把旧条目改为 `superseded`（不再检索/可召回），并在新条目上加 `supersedes` 边。真实 LLM 已在 scratch 项目上把“compute 返回 0、测试失败”的旧诊断替换为终检后的新事实。
- **中间轮验证**：`run_command` 命中测试命令（pytest/npm test/go test 等）且退出码 0，同时测试后未再改文件 → 收尾门接受为 `verification_status=test_command`，不再替换成“未验证”；`record_turn` 同步写 `type=test, result=pass` 回执，供后续晋升门使用。
- **仍未做**：已晋升到共享层条目的自动失效仍需人工/共享层流程；候选取代依赖模型判断，可能漏判；摘要提示词已收紧一次性指令/环境噪声，但仍需长期观察。
- **验证**：相关后端套件全绿（最近三组 **126 / 108 / 31 passed**：failure markers、session archive、memory v2、trace、memory opt/eval/gates）；真实复验 write+pytest 回合 final 未再被替换，状态为 `test_command`，回执含 `test/pass`；复测报告见 `artifacts/longtask/report.json` 与 `artifacts/longtask2/report.json`。

### 16.14 全量回归基线（2026-10-31）

- **后端 unittest discover**：5114 tests / 1300s，6 failures + 10 errors + 14 skipped。其中只有 `test_llmslice_clip` 是本次摘要改动引入的（提示词含“截断”被旧断言误读、源上限已从 400 提升到 1200）；已在 `2bca9da` 修正并单独 6/6 通过。其余 **15 条红全部在父提交 874257e 的干净 worktree 上同形复现**：engine_start 相关 10 条、voice secrets 2 条、workflow SSE 2 条、MCP live playwright 1 条，均为存量/环境问题，不属于本次改动。
- **CI pytest-style lane**：1084 passed / 1 failed / 1 skipped；唯一失败 `test_live_vision` 的 `origin not allowed` 同样在父提交复现。
- **前端**：`npm run test:node` **158 passed**；`npm run build`（含 typecheck）通过。
- **静态/评测门**：`compileall`、`workflow_eval --self-check`、`dev_eval --self-check` 均通过（pass_rate 1.0，无回归）。

### 16.15 共享层时间失效 + 定期维护 + 健康面板（2026-10-31）

- **共享条目失效**：`promote.supersede_shared(old, new)` 把旧共享条目置 `superseded`，写 `superseded_by` / `superseded_at` / `valid_until`，并给新条目加 `supersedes` 边；旧正文保留审计，但从 `shared_items`、可召回列表和索引检索中排除。手动入口：`POST /api/memory/items/{id}/supersede`、CLI `invalidate --old --new`。
- **晋升后生效**：固化时把 active 共享条目一并交给模型；若新候选声明取代共享条目，先写入候选的 `pending_supersedes`，**只有候选通过回执 + 采纳/星级 + 泛化晋升门后**才真正让旧共享条目失效，避免未晋升候选提前改坏共享层。
- **定期维护**：`health.maintain(project, apply=False, retention_days=90)` 先 dry-run，`apply=True` 才执行：项目候选去重、共享 active 去重（跳过 pin）、把超过保留期的 `superseded/merged` 条目复制到 `archive/memory/` 后移出工作区，最后重建索引。CLI：`python -m agent_runtime.memory maintain [--apply]`；API：`POST /api/memory/maintain`（apply 需 `confirm=true`）。
- **健康面板**：`GET /api/memory/health` + 上下文面板底部「健康」按钮；展示共享 active/pin/失效、项目候选/晋升、重复项、缺向量、待归档失效、上下文预算与近 7 天固化；提供「预览维护 / 执行维护」。当前实测：共享 0 / 项目候选 46 / 晋升 0 / 重复 0 / 缺向量 5 / 待归档 0。
- **验证**：记忆后端套件 **117 passed**；前端 typecheck、build 通过；Edge 实测健康面板与「预览维护」按钮正常（截图 `artifacts/shots/memory-health-panel.png`）。
- **仍未做**：pin 的共享条目不做自动去重；GC 只处理失效/已合并条目，不自动删除 active 事实；维护目前是手动/CLI，未接定时调度。（定时调度已在 16.16 接上，其余不变。）

### 16.16 定时器与 Plan 长跑（2026-10-31）

- **内部定时器（记忆体检）**：`agent_runtime/maintenance.py` 起一条守护线程，按用户在设置页填的「内部记忆检查间隔（分钟，0 = 关闭）」周期性跑 `health.report` + `health.maintain(apply=True)`，结果写 `.docmind/memory/maintenance-last.json`，健康面板的 `scheduler` 区块直接读它。**先睡后跑**：进程重启不会立刻补一发维护。间隔持久化在 runtime + `STATE_FILE`（`memory_check_interval_minutes`），API 走既有的 `GET/POST /api/memory-settings`。
- **外部定时器（模型自己挂）**：`agent_runtime/timers.py` 按 `projects/<pid>/session/<sid>/timers.json` 落盘，工具 `timer_set` / `timer_list` / `timer_cancel`（域 `plan`）。到期提醒在**每次准备把消息发给模型之前**注入 `trail`（`agent.py` 的 ReAct 循环内，不是回合开头），所以「本回合起个后台任务、下一迭代就被提醒」这条主用法成立；同时上抛 `notice` 事件让人类看得见（前端 `useChatStream` 已有 notice 通道）。重复定时器**不会自动关**，提醒正文里直接给出 `timer_cancel(timer_id=...)`；一次性提醒触发即 `fired`。上限只数**活动**定时器（`MAX_ACTIVE=24`），终态行留最近 12 条，否则长会话挂满一次性提醒后会永久设不动新定时器。
- **Plan 长跑**：`agent_runtime/plan_runner.py` 后台线程连续驱动真 `Agent`，每轮用 `system_context` 重申不变量（推进任务书 / 不许停下等用户 / 未验证不许勾 / 取舍记账 / 不能自关）。**停止门是任务书**：`_closed()` 只认 `done` 与 `done_pending_merge`；全部划掉后转入 `reviewing`，按 `review_interval_minutes` 反复问四件事（审查过全部改动？真实测试跑完？确定没有遗漏？还有什么可改进？），发现新工作就 `dev_plan(append)` 回到执行。runner 走的是真 `Agent.run`，所以每一轮照常落进该会话的历史与固化管线——回开发台能看到长跑期间每个回合的工具明细与 diff（那些「【Plan 长跑 · 执行】」开头的 user 消息是 runner 发的，不是用户打的）。
- **只有用户能关**：模型侧没有 stop 工具；`POST /api/plan/stop` 要求 `confirm=true`，前端还要过一道二次确认。关闭面板 ≠ 停止 Plan（实测钉住）。Plan 运行期间普通 `/api/chat` 返回 409，避免用户消息和 runner 同踩一个会话。
- **只开放在开发台**：`/api/plan/**` 全部经 `_require_workbench_surface` 校验 `X-DocMind-Surface: workbench`，问答页拿不到这个头即 403；前端 Plan 面板也只挂在开发台对话台。
- **决策账本**：`agent_runtime/plan_log.py` 每会话一份 `plan-log.jsonl`（start / turn / review / stop / error 由 runner 自动记，含动作清单与任务书快照；`plan_decision` 工具记模型主动写的取舍），超 1 MB 保留最近 2000 行。面板「决策账本」区展示，供用户事后逐条审查。
- **验证**：`tests/test_timers.py` 6 passed（含**回合内**设定时器 → 同回合回灌）、`tests/test_maintenance.py` 3 passed、`tests/test_plan_runner.py` 5 passed（含 runner 真驱动一轮并记账、空任务书首轮要求建计划）、`tests/test_plan_api.py` 9 passed（surface 403 / 记忆 v2 门 / confirm 门 / 会话互斥 / 状态透传）。前端 `npm run typecheck` + `vite build` 通过；`node verify_plan_ui.mjs` 在一次性夹具（独立 `DOCMIND_MEMORY_DIR`、Plan 请求走 route 桩，不发真实模型请求）上 **12 项全绿**，截图 `artifacts/shots/plan-panel.png`、`artifacts/shots/plan-panel-running.png`。
- **仍未做**：会话空闲时到期的定时器不会自己唤起一轮（只在模型下一次准备发言时回灌）；Plan 的复盘间隔仍是全局每会话一个值，没有按任务差异化；runner 复用会话历史，长 Plan 的上下文压缩仍走既有 L5 路径，未单独调预算。

### 16.17 评测流量与真实记忆隔离（2026-10-31）

- **实测到的污染**：真实项目 prj-af6142eae52c（rag-agent）的 56 个记忆会话里 **55 个是 `golden-*` 评测跑**，只有 1 个真实 web 会话；55 个 episode 全部来自评测；46 条候选里 28 条挂在评测 episode 上、18 条来自旧库迁移回填；另外留下 12 条 pinned 的误判 error 钩子（`_is_failure` 修好之前记的）。也就是说「记忆在长东西」这件事几乎全是评测流量制造的，真实使用反而一条没留下 —— 晋升门永远等不到回执。
- **机制**：`Agent(memory_write_project=...)` 只改**写入** scope，**读**仍按被问项目。落点有两处，缺一不可：v2 是 `agent.py` 回合收尾唯一的写入处（`turns.record_turn` + `consolidate.schedule`）；v1 是同一回合的 `_memory.remember(scope, "episode", ...)` 与两处 `capture_preferences(scope, ...)`，改投新增的 `Agent.memory_write_scope`。只隔 v2 等于隔了半个 —— `memory_search` 把 v1/v2 两张表一起回灌进提示词，实测真实项目 v1 库里 136 条 episode 有 **54 条标题逐字命中黄金题库**。空串 = 与今天逐字节一致。读不能一起隔离的理由：改读等于改提示词构成，黄金题基线就不可比了。
- **默认值即防线**：`run_golden.py` 的 `EVAL_MEMORY_SCOPE = "eval-golden"`，`--memory-write-project` 可覆盖（传空串退回旧行为，做记忆回归时才用）；banner 会打印「记忆写入=eval-golden」。与既有的 `DOCMIND_GOLDEN_NO_LOCK` 同一个理由：评测不该改动任何长期状态。
- **存量搬运**：55 个 `golden-*` 会话目录整目录先复制到 `archive/2026-10-31-golden-sessions-pre-isolation/`（含 manifest.json），再把 episode 记录里的 `project` 字段改成 `eval-golden`、move 进 `projects/eval-golden/session/`。真实项目会话数 56 → 1。索引不受影响（`_PATTERNS` 只扫 `facts/`、`lessons/`，不扫 `session/*/episodes.jsonl`），99 items / 99 vectors 不变。v1 侧：54 条命中题库的 episode 行整行导出到 `archive/2026-10-31-golden-rows-pre-isolation/memories.json` 后再删，本项目 136 → 82 条；删前另存了整库副本。
- **保留的判断**：46 条候选**没有**跟着搬 —— 它们是这个代码库的真实事实（常量默认值、集合名、护栏语义），只是获取路径是评测。要一并搬走是 `projects/prj-af6142eae52c/{facts,lessons}/*.md` 里 `source_turn` 命中评测 episode 的那 28 条，一条脚本即可，代价是真实项目候选从 46 掉到 18。
- **仍留的小口子**：`_memory.capture_explicit_profile(question)` 不按 scope 键控（它写的是用户画像），所以理论上仍有一条评测题能往用户画像里学一条偏好；实测题库里没有「我叫…/请用中文…」这类自述句式，故未动。
- **验证**：`tests/test_eval_memory_isolation.py` 5 passed —— 隔离写入只落 eval 桶且真实项目连 session 目录都不建、**反向守卫**（不传参必须逐字保持旧行为）、读取仍跟被问项目（任务书照样注入）、`run_golden.run_one` 的默认值本身就是隔离、v1 episode 行跟着走。两次变异各自把落点改回 `self.project_id` / `self.memory_scope`，对应用例立刻红（`0 != 1`、`'episode' not found in []`），改回即绿。

### 16.18 学习闭环第一次真正闭合（2026-10-31）

在此之前共享层一直是 0 —— 机制全绿但没人真的走过去。这次用隔离夹具项目 orchid-loop（`prj-7a57e11901e9`）跑通了一遍，通道是**真的** `POST /api/chat`（与工作台同一端点同一份表单），不是脚本自造的中间态。

- **真任务**：夹具的 SPEC.md 与实现有两处真实不一致 —— Known issue 声称 `parse("1, 2, 3")` 会抛 `ValueError`（其实 `int()` 容忍空白、已有测试通过），而 `compute(items, strict=True)` 的 `ERR_NEGATIVE_INPUT` 既没进 SPEC 也没测试覆盖，而 SPEC 自己写着「Every behavior change needs a test」。要求：核实、补齐、**最后一次改动之后**再跑 `python -m pytest tests -q`。
- **链路实测**：基线 6 passed → 改 SPEC + 补 2 条测试 → 终跑 **8 passed / exit 0** → 回执 `rc-20261031081954-df5e65 = test/pass` → 固化出候选 `mem-bd4d8a4f8c531e62`（正文含 strict 与非严格路径两条事实，并挂 2 条回执）→ 采纳 → **`shared.active=1 / pinned=1 / confidence=0.85 / receipts=3`**，项目侧 `by_status` 变成 `candidate 5 / promoted 1 / superseded 1`。
- **晋升门是"差一步"被证实的**：采纳前实跑 `promote.evaluate()`，未满足项只有一句「缺采纳/复用信号」；回执、重要度 0.7、泛化（正文一字未被削）、无冻结全过。也就是说门没写坏，之前只是从来没有真实信号。
- **对照（关键）**：晋升**之前**在另一个空项目 `prj-b6cd69a42c54` 开新窗口问「strict 负数的错误码 + 你从哪层知道」→ 注入侧共享记忆 **0 字符**，回答侧模型**拒绝编造**并自述「来源层 = 无（证据缺失）」。晋升**之后**同一问题同一项目 → 注入侧共享记忆 **252 字符**命中该条，回答侧给出正确错误码且自述「来源层是共享记忆（跨项目沉淀），本轮没有调用任何工具」。唯一变量就是那次采纳。
- **采纳落点**：`POST /api/memory/items/{id}/adopt` → 写 `review/pass · user_review` 回执 + `adopted=True` + `usage+1` → 立刻 `promote()`。面板按钮是「采纳即晋升」，成功文案「已采纳并 pin」（confidence 0.85 ≥ 0.8 且 importance 0.7 ≥ 0.7 才 pin）。
- **踩到的真问题**：第一次点击**没落到后端** —— 账本无 `memory.promote`、没有 `user_review` 回执、候选文件 mtime 未变。根因是 `/api/memory/items/{id}/adopt` 按**请求头里的项目**找候选（`_request_project_id()`），顶栏停在别的项目时同一 id 得到的是同一句 404「未找到待晋升候选」，红字极易被当成"点了没反应"。把顶栏切到候选所属项目后一次成功。
- **告警侧的可观测变化**：`shared_empty` 与 `no_promotion` 两条告警在项目晋升后**消失**，只剩 `consolidation_errors`（2026-10-30 一次 402 余额错误，非代码问题）。
- **善后**：为对照临时登记的 `prj-b6cd69a42c54` 已注销（`remove_project` 只注销不删盘），一次性服务已停、端口 8000 已释放，服务端当前项目已还原为 rag-agent；orchid-loop 保留在册，因为晋升条目的 `promoted_from` 指向它。

### 16.19 采纳失败要说清「在哪个项目里找的」（2026-10-31）

- **动机**：16.18 里第一次采纳白按一次 —— `/api/memory/items/{id}/adopt` 与 `/promote` 都按请求头里的项目取候选，顶栏停在别的项目时返回的是光秃秃一句「未找到待晋升候选」，和"点了没生效"在界面上完全同形。
- **改法**：`api._memory_project_hint(project, reasons)` 只给含「未找到」的原因补上出处（项目**名**，取不到名字时退回 pid），晋升门本身的原因（「缺采纳/复用信号」「重要度不足」…）**原样透出**，不许被后缀稀释 —— 用户要照那句话去补条件。
- **实测响应**：`{"detail":"未找到待晋升候选（当前项目：rag-agent；该候选可能属于别的项目，请先把顶栏切过去）"}`；`/promote` 同形。
- **验证**：`tests/test_memory_adopt_project_hint.py` 4 passed（adopt 带项目名、promote 带项目名、**反向守卫**门原因逐字不变、注册表读不动时至少报 pid）。变异验证：把 adopt 那行退回 `reasons[0]` 后两条立刻红（`'orchid-loop' not found in '未找到待晋升候选'`）。

### 16.20 注入上限改为「固定下限 + 随窗口缩放的天花板」（2026-10-31）

- **为什么不整体改成按比例**：压缩的历史是无界的，比例合理；注入的内容是有界的 —— 常驻守则不会因为换个大模型就该写得更长。实测两套口径的差别很直白：5% 预算在 8k 窗口模型上只给 230 tok，**连常驻守则一条（472 字符 ≈ 425 tok）都装不下**；在 1M 窗口上给 35,101 tok，而各层真实占用是 常驻守则 79% / 用户画像 67% / 任务书 36% / 共享记忆 32% / 会话钩子 **0%** —— 卡住注入的一直是内容量，不是预算。所以比例只能当**帽子**，不能当**分配**。
- **做法**：`injection.DISCRETIONARY_FLOORS = {shared:800, project:400, hook:600}`（就是原来的固定值，即下限）与 `DISCRETIONARY_CAPS = {shared:3200, project:1200, hook:2400}`；`discretionary_budgets(prompt_tokens)` 先把**整池** clamp 到 `[1800, 6800]`（`池 = 预算 × GROW_RATIO(0.02) × CHARS_PER_TOKEN(1.1)`，比例可 `DOCMIND_MEMORY_INJECT_RATIO` 覆盖），再按各层下限占比分余量 —— 保持 800:400:600 的相对比例不随窗口漂移。
- **常驻守则 / 用户画像刻意不进这张表**：`layer_chars` 对它们直接 `ValueError`。这两层没有"这轮先不注入"的退路，换模型也不会变长。
- **实测生效值**：8k/16k 本地窗口 → 逐字等于今天的 800/400/600；当前 deepseek（预算 87,307）→ 853/426/640；1M 窗口 → 3022/1200/2266（项目层先顶到帽，余量**不挪给别层** —— 宁可少注入也不失控，所以有效总池 6488 < cap 合计 6800）。
- **接线**：`agent._build_messages` 三处按 `self._prompt_budget()` 传（用的是**本模型**的预算，会话级换模型会自动跟着变）；`context_panel.next_view` 用运行时模型估一份，并把同一个数字同时用于取数和**面板显示的 budget**，否则界面会显示一份假的。估不出预算时 `_current_prompt_tokens()` 返回 0 → 退回下限，绝不放大。
- **验证**：`tests/test_memory_inject_scaling.py` 7 passed —— 小窗口逐字等于今天（反向守卫）、大窗口增长但逐层 ≤ cap 且相对比例不漂、常驻守则/用户画像拒绝缩放、估不出预算退回下限、builder 真接到更大天花板（注入内容确实变多）、**Agent 确实把自己那个模型的 prompt 预算传给三层**、面板显示的预算与它真正用的同一份。变异验证：把任务书那处接线删掉，接线守卫立刻红（`Items in the second set but not the first: 'project'`）。

### 16.21 `test/pass` 回执只认退出码（2026-10-31）

闭合学习环之后回头查会话钩子，顺出这条：**回执凭证原先取自 `_tool_ok`，而 `_tool_ok` 来自 `_is_failure` 的反面 —— 那个判据认不出测试失败。**

- **根因**：`_FAILURE_MARKERS` 是一串**中文工具错误文案**（"读取失败/拒绝访问/计算失败"…），没有任何通用英文失败标记。于是真正的 pytest 失败输出被判成"非失败"：`[exit code 1] FAILED tests/test_a.py::x` → `_is_failure False` → `_tool_ok True` → 写出一条 `test/pass`。这是**主路径**，不是边角。同理 `[exit code 4] ERROR: file or directory not found`、`[exit code 2] can't open the file` 也过 —— 一次根本没跑起来的测试能拿到"通过"凭证，而这条凭证正是晋升门 `_has_pass_receipt` 唯一信任的东西。
- **为什么不顺手把 `_is_failure` 改严**：它还得继续放 `grep` 无匹配过关（合法答案，误判会喂 `_TOOL_FAIL_LIMIT=3` 熔断并给出误导性结论）。往 markers 里加 `FAILED`/`Traceback` 会把"文件内容里正好含这些字样"一并判成失败 —— 正是当年加无匹配白名单要救的坑。
- **做法**：新门口径独立 —— `_EXIT_CODE` 解析 `run_command` 恒定的 `[exit code N]` 头（`_render_command_result`，tools.py:7762），`_test_command_passed(obs)` **只认 N==0**；拿不到退出码（后台化、超时、被截断）一律按"没有凭证"。两条派发路径（顺序、并行批处理）都改用它。
- **验证**：`tests/test_test_command_receipt_gate.py` 6 passed —— 四种非零形状不得产出凭证、无退出码不得产出、**反向守卫**（`_is_failure` 对真实测试失败依旧判非失败，这条被钉住是为了阻止有人用错层修它）、两处赋值点源码级钉死（漏一条即红）、`_test_command_verified` 仍要求有待验证文件改动。

### 16.22 跨回合 prompt 前缀与命中率视图（2026-10-31）

- **先纠正一次假测量**：我一度报"命中率 0%"，是因为按 API 原始字段名（`cached_tokens`/`cache_read_input_tokens`）去扫轨迹，而落库键叫 **`cache_read_tokens`**（agent_trace.py:229）。搜错键 = 探针自己造了个零。真实基线：**6150 回合、123,833,918 输入 token、109,500,023 命中读 = 按 token 88.42%；但只有 794 个回合命中 = 按回合 12.91%；累计省 ¥96.61**（deepseek 94.0%/76.0%，custom 62.3%/74.2%，ollama 与 mock 恒 0 —— 本地与假模型没有 provider 缓存）。
- **打断前缀的东西**：`【当前时间】` 带秒级时间戳，原先作为 `messages[2]` 插在渠道提示词与宪法之后。`now` 每回合只取一次，所以**回合内**逐步重发的前缀是稳的（88% 就是这么来的）；被打断的是**跨回合** —— 下一回合历史只在尾部追加，本可整段复用，却从第 3 条起全废。
- **试过的做法与它的下场（已撤销）**：把整块（值 + 天气/票价政策文字）移到历史之后、当前问题之前。**全量回归当场拒绝**：`tests/test_fit_budget_head_prune.py::test_prunes_only_history_pairs_never_orphan_assistant_first` 红（`'system' not found in ('user', 'assistant')`，单独跑 0.13s 即复现）。`_fit_budget` 的成对删除建立在一条不变量上 —— **`_head_fixed_end` 与当前问题之间只允许 user/assistant 成对历史** —— 插一条 system 进去就把它打破了。对照实验同时证实这是代码问题而非数据问题：干净 worktree 空数据 28 红，加上这批改动、同样空数据 149 红，两次跳过数都是 52，数据变量被排除在外。
- **结论**：想拿这份缓存收益，要改的是**裁剪器**（跳过非历史消息，或把易变块正式纳入固定区），不是挪消息。已留一条守卫钉住这条不变量：`test_memory_v2_p0.test_time_block_stays_in_the_fixed_head` —— 断言时间块位于 `_head_fixed_end` 之前，且可裁区只剩成对历史。
- **度量（已落地）**：`agent_trace.summary()` 早就算好了 token 与 `cache_saved_cny`，缺的是**按回合**那条。新增 `cache_hit_turns / cache_hit_rate / cache_hit_turn_share`（顶层 + 每个 provider），设置页「用量与费用」加一行同时报两条率 —— 只看 token 率会把"跨回合几乎没复用"这件事完全藏住。
- **验证**：撤销后针对性复跑 **176 passed / 0 failed**（`test_fit_budget_head_prune`、天气恢复、票价澄清、指代门、回执门、注入缩放、memory v2 全套 88 条含新增守卫）。前端 typecheck + build 通过。

### 16.23 失败判据改走结构：退出码 + 命令文本（2026-10-31）

§16.21 只堵住了这个洞的一个出口。同一个 `_is_failure` 还牵着另外三条更要紧的路，所以这次把判据本身改掉。

- **三处下游**（`_tool_ok = _result.ok and not _is_failure(obs)`，agent.py 顺序与并行各一处）：
  1. `turn.failure_count += 1` / `last_failure` → 回合收尾 `agent_runtime/memory/turns.py:126` 决定**写不写会话钩子错误条目**；
  2. `tool_fail_streak` / `fail_total` → `_TOOL_FAIL_LIMIT=3` **熔断**与重试配额；
  3. `turn.tool_step(ok=…)` → episode 里的 actions 与证据链。
  于是一条真跑失败的 pytest：**既没沉淀成"下次别再这么干"的记忆，也没触发换路重试，模型还收到"这一步成功了"**。会话钩子（旧编号 L4，已废弃）长期空转（真实项目 0 钩子）与这条直接相关。
- **为什么不往 `_FAILURE_MARKERS` 里加 `FAILED`/`Traceback`**（ tempting 的错修法）：那会把 `grep` 无匹配、以及**文件内容里恰好含这些字样**的合法 `read_file` 一并判成失败，喂给 3 次熔断并给出误导性结论 —— 正是当年加无匹配白名单要救的坑。已在测试里反向钉住：`test_marker_table_still_has_no_generic_failure_words` 断言这些词**不许**出现在表里。
- **新口径**（`_exit_code_verdict`）：只有拿到工具上下文且 `tool == "run_command"` 时接管。`[exit code 0]` → 非失败；非零 → 失败；`[exit code ...]` 头里不是整数 → 失败（`process_runner.run_bounded` 只在"命令不存在 / 命令无法启动"两个分支回 `exit_code=None`）；没有头（后台任务 JSON）→ 交回原判据。
- **非零即答案的豁免族**（`_NONZERO_IS_ANSWER`，只豁免 **1** 号码，≥2 仍失败）：`grep/egrep/fgrep/rg/ag/sift/findstr`（查无匹配）、`diff/cmp/fc/comm`（有差异）、`test`/`[`（判假）、`which/where/dir`（查无此项）、`pgrep/pkill/killall`（查无进程 —— 本项目数泄漏的浏览器进程就靠它）、`git diff|grep`（`--quiet` 靠退出码传结论）。命令前缀 `cd x &&` 与 `sudo`/`env` 先剥掉再比开头。
- **接线三处**：顺序派发、并行派发、PTC 服务环。`execute_tool(function, argument, legacy_failure)` 的契约是只喂观察文本，所以上下文用 `_failure_for(tool, arg)` 在派发点绑好再交出去；`_ptc_build_server` 新增**可选** `failure_for` 参数，不传时逐字节走原 `is_failure`（PTC 的测试替身就是 `lambda obs: …`，多传一个参数会当场 TypeError）。
- **刻意保留的三个缺口**（都写成了断言，不留在注释里等人发现 —— `KnownLimitsTests`）：`pytest | tail` 的退出码是 `tail` 的（shell 语义，要修得改 `run_command` 的输出协议）；`dev_region_verify` 把头印在第二行（`运行 X 的 verify 命令：…\n[exit code N]`），结构判定只看首行所以仍走字符串判据；只拿 1 个参数的调用点（如 `_audit_live_answer` 的文本协议兜底）保持原判据。
- **验证**：`tests/test_failure_verdict.py` **21 passed / 20 subtests** —— 四种真失败形状、九种"非零即答案"、同一族 2 号码仍失败、`exit code None`、结构判定压过 markers、后台 JSON 不受影响、**没给上下文等于今天**（反向守卫，含其它工具）、`_failure_for` 恰好 1 参数、`execute_tool` 级别的真接线断言、PTC 两条、两处派发点源码级钉死、画像拒写三条。
- **三次变异都有牙**：关掉结构判定 → **11 红**；去掉豁免族 → **9 红**；只把并行派发点退回旧判据 → **仅接线守卫 1 条红、20 条行为测试全绿**（这条最能说明为什么纯行为测试不够：漏接一条路径时它照样发版）。
- **回归网未破**：既有判据相关 10 个文件 **194 passed / 94 subtests**（`test_failure_markers`、`test_no_match_is_not_failure`、`test_web_search_markers`、`test_ptc_attribution`、`test_ptc_write_bridge`、`test_region_apply_and_stream_fixes`、`test_self_verify`、`test_tool_arg_syntax_tolerance`、`test_test_command_receipt_gate`、`test_failure_verdict`）；记忆与长跑套件 **157 passed**。
- **顺带（第 8 条）**：`capture_explicit_profile` 原先无条件写 `DEFAULT_USER_ID` 那一行**全局**画像，评测题里只要有一句"我叫…/我在…"就会永久进真实用户的常驻背景并注入之后每个窗口。画像表按 user 键、**不按 scope 分行**，所以不能像 `capture_preferences` 那样改投 scope（改键等于改读，`profile_context()` 和设置页读的是同一行）；正确做法是**拒写** —— 新增 `write_project` 参数，非空（隔离流量）直接返回现有画像。三条测试：隔离回合不写、真实回合照写（反向守卫）、不传参等于今天。

### 16.24 内部定时检查：默认真开 + 排期按「上次真跑过的时刻」（2026-10-31）

- **实测到的吃灰**：`maintenance-last.json` **不存在** = 这个功能在真实安装里一次都没跑过。两个原因叠在一起：① `get_memory_check_interval()` 默认 0；② 就算设了值，`_loop()` 用 `time.monotonic()` 从**进程启动**起算 —— 间隔一天，而机器每天重启，就永远触发不了。
- **做法**：`DEFAULT_MEMORY_CHECK_INTERVAL = 1440`（`load_state` 只在键**不存在**时给默认，用户显式存 0 仍然关闭）；新增 `_seconds_to_next(minutes)` 按 `last_status()["ts"]` 算剩余，超期（含从没跑过）只等 `STARTUP_GRACE_SECONDS = 20` 再跑，之后每轮重算 —— 用户把间隔改小也能跟上。时间戳读不出来时**宁可多查一次**，也不静默再也不查。
- **代价确认有界**（这才敢设默认开）：`health.maintain(apply=True)` 的索引重建按 `body_hash` 逐条比对，没变就不重嵌（`index.rebuild` 的 `unchanged` 分支）；gc 只归档超过保留期的失效项；所有动作落 `archive/memory` 可回溯；不做 active 事实删除。
- **验证**：`tests/test_maintenance.py` **10 passed** —— 默认开、显式 0 仍关（反向守卫）、从没跑过即刻到期、满间隔要等、**重启不重置时钟**、坏时间戳 fail-open、以及一条走真线程的集成守卫。变异：把 `_loop` 退回 monotonic 起算 → **只有那条集成守卫红，9 条纯函数测试全绿**（证明纯函数测试挡不住接线写错）。
- **第 6 条脏钩子清理**：两个探针项目（`prj-7a57e11901e9` orchid-loop 夹具、`prj-f86113b0ed62` 长跑探针）里 10 条 pinned error 钩子 + 对应错误账本（会话级 10 条 + 项目级 10 条）清空；先整档复制到 `archive/2026-10-31-probe-hooks-pre-cleanup/`（8 个文件）再删，删后复核三处计数全 0，真实项目 `prj-af6142eae52c` 保持 0。
- **更正一个我自己的计数**：把这 10 条统称"误判钩子"是我混了数。按今天的判据逐条回放（`hooks.md` 里的原文）只有 **5 条是误判**：3× `[exit code 0]`、1× `grep` 的 `[exit code 1]` 无匹配、1× `memory_search` 的 `{"ok": true…}`；另外 **5 条是真失败形状**（2× `read_file 文件不存在`、1× `[exit code 4]`、2× `[exit code 1]` 的 pytest/脚本失败），新判据现在也会判它们失败。清它们的原因是**它们属于探针残留**（会话名 `longtask-*`，不是真实使用），不是因为 10 条都判错。

### 16.25 「下一步」接上证据型生产者；健康警告按项目过滤；压缩生效范围写清（2026-10-31）

活体收口（#28）之后顺着会话钩子往下查，补了三件事。

- **「下一步」通道原先没有普通回合的生产者**：`turns.record_turn` 的 `next_step` 只来自调用方显式传值或 `_plan_next_step()`（读 Plan 模式的 `plan_state`）。普通回合没有计划文件 → 实测 **77 个 episode 里 0 条带 next**，会话钩子的这一支等于没接线。新增 `_unverified_next_step(turn, journal)`：本回合改了文件（`verification_targets` 非空）却还没有通过回执（测试快照不一致、或 `journal.verified` 不为真）→ next = 「验证改动：<paths>（跑测试或验收，取得回执后才算完成）」。这是普通回合里真实存在、不需要编造的待办，正好是 C-003 要盯的那件事。**已验证 / 没改文件一律返回空**，绝不造一个下一步出来；Plan 与显式传值仍优先（顺序有守卫）。
- **健康面板的固化错误警告被别的项目污染**：`metrics` 落盘是全局的（成本要能跨项目合计），但 `health.report` 直接拿 `metrics.report(days=7)` 的全局 `errors` 挂警告。实测那条「最近固化有 1 次错误」来自 **2026-10-30 17:47Z 的评测会话 `golden-…-G27` 撞 DeepSeek 402**（余额不足，已知条件）—— 隔离写入之后，这是评测流量残留在真实项目体检上的最后一块污染面。`metrics.report` 加 `project=None` 参数（缺省保持全局口径，成本视图不变），`health.report` 传 `project_id`。
- **压缩的生效范围写进文档而不是加硬上限**：触发线 = 本模型 prompt 预算 × `COMPACT_TRIGGER_RATIO`(0.8)，另有 `MAX_TURNS=200` 硬上限与 `DEFAULT_TRIGGER_TOKENS=7000` 兜底。活数：**923 个会话文件里只有 3 份 summary，全部是探针/验证夹具**（`longtask-20261031-104557/105719`、`verify_compact_0916`），最长真实会话 **10 轮**，离两条线都极远。结论：大窗口模型上压缩事实上从不触发，它真正服务小窗口本地模型；不加绝对 token 上限（会在大窗口引入没人验证过的截断行为）。两份 README 各加一条「压缩的实际生效范围」。
- **验证**：`tests/test_memory_v2_p0.py` **97 passed**（88 旧 + 9 新）。新增 `NextStepProducerTests` 6 条（未验证产出 next 且进会话钩子注入、已验证不产出、无改动不产出、journal 已验证不产出、测试快照过期仍算未验证、Plan/显式优先）与 `MetricsProjectScopeTests` 2 条（别项目的 402 不挂本项目警告、全局口径不变；按项目只数自己的调用）。变异：删掉 `_unverified_next_step` 接线 → 2 红；删掉 `metrics.report` 的项目过滤 → 2 红；恢复即绿。

### 16.26 先改裁剪器再挪时间块：跨回合前缀缓存接通（2026-11-01）

§16.22 里那次「裸挪时间块」被 `test_fit_budget_head_prune` 当场拦下后撤销了。这次按当时留下的结论做：**要拿这份收益，改的是裁剪器，不是消息位置**。

- **新契约（两边界）**：head = `[固定块(永不动) | 历史单元(可裁) | 尾部易变块(永不动) | 当前问题(永不动)]`。左边界仍是 `_head_fixed_end`；新增 `_head_tail_start` 标注右边界（「当前时间」那条 system）。`_fit_budget` 只在 `[_head_fixed_end, _head_tail_start)` 内删。
- **整单元删除**：历史单元 = `(user, assistant)`，带「上轮未完成现场」时是 **3 条**（`_RESUME_CONTEXT_MARK`）。旧代码固定删 2 条，遇到 resume 会留下孤儿 user、下一刀删成 `(user, user)` 产出 assistant-first —— 这是个**本来就存在的潜在 bug**，不是这次挪消息引入的；整单元删顺带修掉。
- **时间块后移**到历史之后、当前问题之前。于是 `[固定块 + 全部历史]` 跨回合逐字节稳定，分叉只发生在尾部两条。收益的直接证明是一条离线测试：第二轮 head 与第一轮的公共前缀 = `len(head1) - 2`；旧位置下这个数只有 **2**（按回合命中率 12.91% 的根因）。
- **测试没牙的两个坑，修的是测试不是代码**：① 极小预算把历史裁到地板时，删除顺序里的错位/孤儿会在最终结果里「自愈」，变异（3 条单元当 2 条删）照样全绿 → 改成**部分裁剪**：把预算精确设成「固定块+尾部+最近 3 单元」的 token 数，断言存活切片**恰好等于**那 3 个完整单元；② 单元尺寸取 `[3,2,3,2,3,2]` 太对称，拆着删 4 刀碰巧又对齐回整单元 → 换成待删总量为**奇数**的 `[3,2,2,3,2,3]`，成对删除不可能恰好删完。
- **变异结果（如实）**：拆单元（span 3→2）→ 1 红；易变块回到历史之前 → 2 红（前缀测试 + 不变量测试）；**去掉右边界 → 全绿，且这是对的**：整单元删除从前往后删、剩不足 2 条就停，尾部那条 system 结构性碰不到，右边界是显式守卫而非承重墙。不假装它杀了变异。
- **positional 断言同步更新**：`test_memory_v2_p0` 里 `messages[2] 必须是时间块` 改成按内容找 + 钉住新位置（`len-2`）；宪法仍在 `[1]`。其余 positional 断言只碰 `messages[0]/[1]`，不受影响。
- **验证**：提示词相关 12 个套件 **277 passed / 1 failed**，唯一那条红就是上面待更新的 positional 断言（更新后复跑绿）；`test_fit_budget_head_prune` 5 passed。全量 7 lane 在跑，落定后按红集合身份归因再提交。
- **不预支收益**：按回合命中率的新数要等真实流量重新积累（`cache_hit_turn_share`），这里只报结构证明，不报一个还没测出来的百分比。

### 16.27 学习环七级漏斗进健康面板（2026-11-01）

第 5 条「零真实流量」此前只能报端点数（真实项目 0 回执 / 46 条候选全来自评测），说不清**断在哪一级**，于是既没法归因、也没法判断有没有变好。先把漏斗做成可见的。

- **七级**（`health.FUNNEL_STAGES`）：真实回合 → 改了文件 → 跑过测试 → 拿到回执 → 被采纳 → 晋升共享 → 共享层回注。数据源分别是 episode 计数、`files`、新增的 `test_run`、`receipts`、候选 `adopted`、候选 `status=promoted`、新计量事件 `memory.inject`。最后一级**只统计共享记忆**（`memory.inject` 在 agent 的共享记忆分支记），所以标签叫「共享层回注」而不是「回注提示词」—— 任务书/会话钩子的注入不在这条计量里，写成全部就是谎报口径。
- **为此新增的四处**：`episodes.iter_project()`（项目级全量扫，`latest()` 只读单会话尾部，做不了聚合）；episode 落 `test_run` 布尔（`actions` 里只有工具名和 ok，**认不出跑的是不是测试命令**）；`metrics.report()` 增加 `by_event` 事件计数；`agent` 的共享记忆分支在真的注入时记一条 `memory.inject`（没有这一条，"环闭了"和"环在空转"在面板上长得一样）。
- **实测当场打掉我自己的假设**：注释里写的是「每级都是上一级的子集」。真实数据是探针项目 `真实回合 10 → 改了文件 0 → 跑过测试 0 → 拿到回执 4` —— 后级比前级多，因为 `test_run` 是这次才加的字段，历史回合压根没有。照原逻辑 `stalled_at` 会报「断在 真实回合→改了文件」，那是**纯误导**。于是加 `inversions`（后级 > 前级的倒挂清单），断点文案在存在倒挂时自动带上「别按断点解读」，注释也改成「对新回合成立」。
- **真实项目当前读数**：`turns=0`、`stalled_at="还没有真实回合"`。这就是第 5 条的真相 —— **断在第一级**，不是门太严；配套证据是全库 6372 个回合里只有 44 个含 `run_command`（0.69%），即这套环唯一信任的凭证路径在真实使用方式里几乎不发生。
- **前端**：健康面板加一行 chip 链 + 断点/全通提示。`verify` 脚本 `.tmp/funnel_ui.mjs`（msedge headless，真接口 + route mock 三种状态）**25/25 通过**。其中一条把我自己拦下了：第一版 chip 用 `--fs-cap`，实测计算值 **11px** 不满足我写的「≥12px」可读性下限 → 换 `--fs-sm`（12px），提示行同理；另钉了告警色 `rgb(141,95,20)`、通过色 `rgb(21,119,77)`、431×56 不溢出视口。
- **验证**：`FunnelTests` 6 passed（逐级喂流量看断点**往后挪**、`test_run` 落盘、评测流量不进真实项目漏斗、倒挂守卫、`by_event` 计数）。变异：episode 不落 `test_run` → 2 红；断点检测置空 → 1 红；恢复即绿。

### 16.28 回合级撤销：写盘漏斗 + 写账本 + `dev_undo_turn`（2026-11-01）

先更正我自己：**上一轮我说「没有回合级撤销」是错的**。项目里早就有一套**任务级**快照回滚 —— `game_workbench.task_snapshot` 存任务声明文件的改前内容，`task_revert` 恢复（快照里是 `None` 的按"本任务新建"删掉，其余退回 `workbench_fs.revert_file` 走 git）。它真实可用，但四个前提把它限制住了：

1. **粒度是任务，不是回合** —— 想退"刚才那一轮"退不了；
2. **要预先声明 `task.files`**（还要过 `validate_task_scope`），没声明的文件不在快照里；
3. **要人先点「存快照」** —— 忘了存就没有旧内容；
4. 快照读旧内容用 `open(..., encoding='utf-8', errors='replace')` —— **非 UTF-8 文件会在"存快照→回滚"这一趟里被替换字符污染**（见文末缺陷）。

而 `lanes` 那张写账本只存**改前内容的 sha256**、不存内容，且**只有绑了 lane 才记**（注释写明"单用户模式零 I/O"）。所以真正的缺口是：**agent 改了文件、没 commit、也没存快照时，没有任何东西能退** —— 这是最容易真丢东西的一档。

- **写盘漏斗** `_write_project_file`（tools.py:5636）：项目内写点原本散在 8 处，其中 2 处（`create_external_file` / 外部编辑）写的是 **code_root 之外**的允许目录 —— journal 按项目根存，硬塞进去撤销时必然被越界检查拒掉，所以纳入的是 **6 处**（`apply_edit`、`dev_apply_edits` 的主写与失败回滚写、`create_file`、`confirm_edit` 的暂存创建与暂存修改）。各点原有的锁与"并行修改冲突"检查**一律不动**，只把落盘与记账收成一个动作。
- **为什么不复用 lanes 账本**：`_write_ledger` 是整本 JSON 重写，每写一次 O(n)；改成每写必记等于把 O(n) 压到每一次写入。新账本用 append-only JSONL + 内容寻址 blob（键就是已经记过的 sha256，天然去重）。两个账本各管一件事：lanes 管**归属与冲突**，journal 管**恢复**。
- **两处口径被实测打回**：
  - `after_sha` 必须取**写完再读回的磁盘字节**。Windows 文本模式把 `
` 翻成 `
`，第一版断言拿"新内容 encode 一下"去比立刻对不上；冲突比较读的也是磁盘字节，两侧必须同口径，否则每次撤销都被自己误判成"别人改过"。
  - turn 标识必须是 **contextvar** 而不是 `threading.local`：并行工具批次走 `copy_context()`，线程本地在工作线程里读不到，那一批写入会记成"没有回合"、撤销时整批漏掉。变异（退回 threading.local）→ 16 红。
- **二次撤销会来回搬文件（真实现过又改掉）**：撤销会记一笔 `op=undo` 作补偿，第一版重放时把补偿记录也当原始写入，于是第二次撤销把同一批文件又搬一遍，结果和第一次一样 —— 那**不是**"退回来"。现在只重放原始写入，且同一回合**拒绝第二次撤销**；撤销前的内容仍存 blob，数据不丢，正向 redo 不提供（留给以后显式做）。
- **安全阀**：默认干跑，真落盘必须显式 `apply: true`（不可逆类操作，宪法 C-006）；磁盘内容 ≠ 账本 after_sha 就**跳过并如实报冲突**，绝不覆盖别人/后续回合的改动；改前内容超 1MB 或二进制就明说"恢复不了"；`prune` 按 200 回合 + 7 天双上限清账本与孤儿 blob —— **保留期从第一天就在**，当前环境上 5 GB 无保留期快照就是前例。
- **验证**：`tests/test_write_journal.py` **21 passed**（记录/恢复/新建即删除/同回合两次改动退到回合开始前/冲突跳过/超限如实报/干跑不落盘/无 turn 时取最近回合/漏斗 AST 守卫/只删无引用 blob）。四次变异各有牙：去掉冲突检查 1 红、允许二次撤销 1 红、turn 退回 threading.local 16 红、漏斗不记账 16 红。
- **连带重标定**：新增 `dev_undo_turn`（登记进 `verify/回滚` 分面）使裸提示词 22262 → **22315** 字符，带 309 记忆时 22624，旧下界 `MIN_TASK_TOKEN_BUDGET=21534` 只撑 2/3 轮 → 重量得 **21576**（21575 只撑 2，贴线成立）。
- **顺手查出的既有缺陷（本轮未修）**：`task_snapshot` 用 `errors='replace'` 读旧内容、`task_revert` 又把那段文本写回去 —— **非 UTF-8（GBK/二进制）文件在"存快照 → 回滚"这一趟里会被不可逆污染**。修法应按字节存、按字节写（与本 journal 同口径），但要动 `game_workbench` 及其既有测试，不塞进这个提交。
- **本轮明确没做**：外部文件写路径（2 处）、redo、UI 入口（目前只有工具能撤销）、以及「撤销产回执」—— `receipts` 的语义是**某事通过了的证据**，回滚不是通过；且晋升门 `_has_pass_receipt` 刚用退出码焊死，往同一张表塞新类型再小心排除，等于在刚修好的凭证面上开第二道口子。撤销该做的是把由它产生的候选/钩子标 `superseded`（记忆层已有该机制），那是另一轮。

### 16.29 丢档之后：账本把「最新内容」也存下来（2026-11-01）

**先记我自己的错**：把 `docs/notes/citation-precision.md` 与 `evidence-checkability.md` 判成「评测流量写进真仓库的污染」，还向用户索要删除确认并删掉了 —— 实际那两份是 DocMind 按用户原话产出的正式设计稿（12:16 / 12:23 两笔 `create_file`）。**根因是断言了一个没查过的成因**，而证据就在一次查询之外（`.docmind_sessions/*.json` 的 `user` 字段就是原始任务原文）。§16.28 之前那条「评测流量把文件写进真仓库」的前提**同时被证伪**，第 1 条不能按原前提做。

- **恢复路径穷尽、全部落空**（这才是要害）：`write_journal` 当时只有 3 笔 `create`，`blobs/` 目录**根本不存在** —— `record()` 对 create 只写 `after_sha` 这个**指纹**，字节只存在于工作树一处；83 个 `project_checkpoints` 无命中；回收站无；会话 `assistant` 字段被验证门文案替换；`resume_context` 里的正文被观测预算截断。两份文件从 `resume_context` 逐字恢复了前段（citation-precision 约 3.0 KB／原 3923 字节、evidence-checkability 约 2.0 KB／原 7167 字节），尾部按原任务原文补写，文首标明逐字／补写边界。原件 sha256（`131d4124…` / `2954eaa3…`）留档，日后出现完全一致副本可当场验证。
- **修复**：`record()` 现在把 `after` 也落内容寻址 blob，新增 `read_blob(root, digest)` 按指纹取回（**指纹非 16 进制直接拒绝，不照它拼路径**）。代价是 blob 最坏翻倍，由内容寻址去重 + 回合／天数保留期压住。
- **补上 `prune` 的引用集合漏洞**：`referenced` 原本只算 `before_sha`。单独看它没错（那时确实只存改前），但 `after` 一落盘，漏这一条就会在保留期截断时**把存活条目的最新内容当孤儿删掉** —— 修完新功能的同一轮就把旧保留逻辑的引用集补全，这是配套，不是两件事。
- **验证**：`tests/test_write_journal.py` 21 → **25 passed**。两处不变量各做行为级变异：`after` 不落 blob → 断言真红（`AssertionError: False is not true`）；`prune` 漏 `after_sha` → 断言真红。**第一次变异我写成了空 `if` 体**，得到的是 collection error 而不是真红，重写成「标记恒 False」才算数 —— 语法坏掉的变异不算变异。
- **顺带消掉一个跨文件顺序依赖红**：`test_tool_domains.py` 的提示／注册表脱节守卫单跑全绿、排在 `test_ptc_write_bridge.py` 之后必红。根因不在提示也不在注册表：`importlib.reload(tools)` **换掉**了 `TOOLS` 这个 dict 对象，而 `agent` 早已导入、`agent.TOOLS` 还指着旧表；`orchestrate` / `delegate` / `dev_use_skill` / `tool_search` 只在 agent 侧 `_register_dynamic_tools()`（agent.py:4554）注册，于是守卫拿**新表**比**旧提示**报脱节 —— **假阳性**。修法：两处 reload 后重新对齐并补回动态注册，另加一条守卫测试断言「reload 后两侧共用一张表且四个动态名仍在」；把对齐改成 `pass` 做变异，同一配对立刻 2 failed。9 文件同进程回归 **249 passed**。
- **文档引用自检升为常驻**：`.tmp/check_docs_refs.py` → **`tools/check_docs_refs.py`**（`.tmp/` 被 gitignore，一次清理就没；本仓库已有 `tools/gh_api_push.py` 这类开发脚本，同一个落点）。覆盖从 3 份笔记扩到 6 份（含两份 README 与本设计稿），实跑 **55 条引用全绿**。扩的瞬间就抓到一处既有漂移：`docs/memory-v2-p0.md:536` 写成裸文件名（当时指向第 105 行）—— 本仓库同名文件散在多个目录，且 `agent_runtime/memory/turns.py` 第 105 行现在是 `else:`，真正决定写不写会话钩子错误条目的是 **126 行**（`if failure_count > 0 and failure_text:`），已改全。守卫自己有牙：把该条改回裸名 → 「文件不存在」；行号改成 9999 → 「超出实际行数 179」。**仍未做**：挂进 CI 门（要先定它算硬门还是提示）。

### 16.30 漏斗口径：七级数的不是同一种东西（2026-11-01）

第 16.27 节那版漏斗把七级当成一条单调链来读，实测**读错了两处**，本节把口径钉死。

- **量纲混着**：`turns/with_changes/test_run/with_receipt` 数**回合**，`adopted/promoted` 数**条目（存量）**，`injected` 数**注入事件**。真实项目的形状是「回执 3（回合）→ 采纳 0（条目）→ 晋升 0（条目）→ 回注 63（事件）」，旧版据此报「断在「晋升共享 → 共享层回注」」—— 条目和会话之间没有子集关系，这个断点是量具造出来的。
- **窗口不是同一个窗口**：`metrics.report(days=N)` 取的是「最后 N 个**日文件**」而不是 N 天（实测 3 个日文件里 63 条 `memory.inject` 全落在 11-01 一天）。和按 `ts` 过滤的 episode 放一起比就是错位。新增 `metrics.rows(days, project, event)` 逐行按真实时间窗过滤，漏斗改用它；`report()` 保留原语义（成本视图够用），docstring 里写清两者差别。
- **结构里带口径**：每级新增 `unit / unit_label / scope / scope_label / measurable / stock / events`；相邻级新增 `comparability` 与 `handoffs`（跨单位处）；整级无判据字段进 `unmeasurable` + `skipped_breakpoints`；断点措辞分成「断在「A → B」（单位：X）」（同量纲）与「交接处停在「A（回合）→ B（条目）」」（跨量纲）；口径说明从 `stalled_at` 里拆出来单独放 `caveats`，面板分两个节点渲染。
- **倒挂分三种，不许一律说成「缺字段」**：`missing_field`（判不了）/ `cross_unit`（量纲不同，本来就该不等）/ `legitimate`（真发生了）。
  我上一轮把「回执 3 而改文件 0」归因成「早期回合缺字段」—— **实测是错的**：21 条 episode 全都带 `files`、`test_run` 键，值为空是真没记上或真没改。
- **顺着这条测出上游真缺陷**：主代理路径的写盘**从来没进过 `file_changes`**。`file_changes` 只有两个生产者 —— 子代理的 observation 出口（`agent.py` 的 `_run_child`）与 resume 账本合并；`Agent.__init__` 里那个 `self._pending_file_changes` 只初始化、没有任何代码往里写。实测真实项目 21 个回合里 3 个调了 `create_file`，episode 的 `files` 全空 → 漏斗「改了文件 0」有一半是记录漏了，不是用量形状。修法是把收集挪到主路径发 observation 事件的地方（`agent.py:7396` 附近，`_result.artifacts` 落事件的那一处），取值口径与子代理一致、**不填 `kind`**（它是 `preview_adapters` 的路由键，填过 `"file"` 会让产物清单变 0 条）。

**验证**

- 后端：`tests/test_memory_v2_p0.py` 103 → **109 passed**（新增 6 条，各钉一个口径面：单位角标、会话数≠事件数、条目级窗口、无判据级不当断点、真实形状判为 legitimate、`rows()` 的真实时间窗）。
- 主路径：新增 `tests/test_file_changes_main_path.py` **3 passed**（正向 / 反向只读不记 / 同文件去重）。
- 变异各有牙：漏斗 6 处（断点跨单位乱走、回注按事件数、条目级不卡窗口、无判据级当断点、一律归因缺字段、时间窗退回文件数）逐条 1 failed；主路径 1 处（不收集）→ 2 failed 而**只读守卫仍绿**，说明没把漏报换成误报。
- 真机：`frontend/tests/memoryFunnel.browser.mjs` 从 23 项扩到 **47/47 通过**，新增载荷覆盖「缺字段」「全通」「真实形状」三种；1020px 窄档实测不溢出；单位角标对比度实测 14.53:1，chip 正文 5.62:1，都过 4.5。
- 联合回归 10 个文件同进程 **200 passed**。

**如实记下的限制**

1. **历史回合不回填**：修复前录下的 21 个回合里那 3 个写文档回合，`files` 仍是空 —— 漏斗对旧数据只能报「记录时没拿到」，新回合才开始对得上。面板上「近 30 天」这一段仍会被旧数据拉低，判读时要看 `missing_field` 与新回合。
2. **正在跑的服务是旧代码**：:8000 的进程早于本次改动启动，`/api/memory/health` 回的还是旧文案（真机 pass 里那行 ℹ 就是这个），要等它重启才切到新口径；浏览器脚本对真接口只验渲染，不做版本耦合的文案断言。
3. **采纳/晋升没有自己的时间戳**：条目级窗口只能用 `updated` 作代理（面板脚注写明），一次「改标题」会把条目挪回窗口内 —— 这是已知偏差，不是 bug 掩盖。

### 16.31 磁盘保留期：三类有界副本第一次有了过期语义（2026-11-01）

新增 `agent_runtime/disk_retention.py`。起因是第 16.30 之后排"还剩什么"时量的数——**上一轮我报的数还是错的**：
我只量了 `.docmind/projects`（0.04 GB），漏了同级的 `project_stages`。全量实测：

| 位置 | 实测 | 说明 |
|---|---|---|
| `.docmind/project_stages` | **5.02 GB / 57 区 / 5.8 万文件**，单区最大 728 MB | 工作流试做区（baseline + workspace 两份整项目复制） |
| `.docmind/project_checkpoints` | 0.78 GB / 82 区 | 每批 cp 上限 32 MB，但批数无上限 |
| `dist/` 一次性副本 | 3.37 GB / 7 项（4 个 `DocMind_*` + 2 个 `regression-*` + 1 个 `acceptance-*`） | 最老 52 天 |
| `.docmind` 合计 | 6.25 GB | 其中 80% 是 `project_stages`（5.02 / 6.25） |

判据（三条都刻意保守）：

1. **只清终态**：`completed / completed_unverified / failed`；`interrupted`（可续跑）与 `awaiting_choice`（等人选方案）**永不动** —— 那些副本存在的理由就是能回滚。
2. **认不出状态的不自动删**：试做区里有 5 区、检查点里有 11 区找不到 `workflows/wf-*.json`。没有状态文件不等于已结束（图状态在 `langgraph_checkpoints.sqlite` 里），这类进 `needs_review`，要 `include_orphans` 才放行。
3. **`dist/` 认前缀 + 认代码引用**：白名单三类才判；`release/` `installer/` `*.zip` 永不碰；命中若只在 `golden/*.jsonl`、`docs/`、`tests/fixtures/` 里出现，**不算依赖**。

**被自己的量具抓到的两次误判（都是自己造的）**

- 第一版引用扫描在全仓搜目录名，`dist/` 那 4.06 GB **全部**被判「仍被引用 → 保留」，可回收从 4.01 GB 掉到 0.64 GB。唯一命中是 `golden/results_baseline.jsonl` 里的历史评测输出文本 —— 那是**记录不是依赖**，按它判等于给这批副本发永久豁免。于是把引用面收紧到代码/构建定义后缀，并排除数据目录前缀；早期夹具文件（已删除）里的这条用例专门钉它（早先用 `.txt` 样本会被后缀规则先判掉，前缀规则等于没测）。
- 收紧之后重测，数字又掉了一次（4.01 → 2.69 GB）：`git grep` 显示 `DocMind_p0_000000` 的引用来源是**我自己的测试文件和模块注释**。也就是说，把真实副本名写进代码注释和测试样本，就等于当场给它造了一个依赖。两处都改成占位符名，并把 `tests/` 排除出依赖来源。同一条守卫由 `test_name_appearing_only_in_tests_is_not_a_dependency` 钉住（去掉 `tests/` 前缀后该用例真的会红）。

**最终实测（默认规则 14/14/30 天）**：可回收 **4.01 GB / 44 项**（试做区 0.64 + `dist` 3.37 + 检查点 0.0 —— 检查点最新一批只有 9.2 天，还没到保留期）；`--days 7 --include-orphans` 可到 **6.17 GB / 54 项**。这几个数是快照，`.docmind` 由正在跑的实例继续写入，别当常数引用。

**踩到又改掉的一条规则**：`keep_per_workflow` 用在试做区上等于**永不回收**（一个工作流只有一个区目录，"每区保留最近一份"就是全部保留）。改成全局 `keep_newest=3`。

**执行边界**（本节写于当天上午，**当天下午就被 §16.34 取代**：后台现在按用户设的间隔动手，默认 30 天一次、首轮只记基线）：`run_check()`（后台线程）只调 `scan()` 出计划、写 `maintenance-last.json` 的 `disk` 段，**不调 `apply`**；`scan()` 实测 2.6 s（只扫 `.docmind`）/ 5.3 s（含 `dist` + `git grep`），所以**不进 `health.report()`** —— 那是面板每次加载都要跑的路径。真回收是 `python -m agent_runtime.disk_retention --apply`（默认 dry-run，宪法 C-006）。`apply()` 还钉了一道根目录校验：条目路径必须落在 `state_root/project_stages|project_checkpoints` 下，越界一律拒绝（试做区走 `project_stage.cleanup_stage` 原有守卫，不自己拼删除）。

**验证**：`tests/test_disk_retention.py` **24 passed** + `tests/test_maintenance.py` 12 passed（新增磁盘 2 条）。七处变异逐条真红：未终态也回收 / 最近区不保护 / 无状态当可回收 / 忽略保留期 / 数据文件也算依赖 / 根校验不生效 / 无视 dry-run。两处变异是**测试自己先错**：一是 `plan_checkpoint_dirs` 里写了 `item["age_days"]`（`KeyError`，被测试当场抓出）；二是引用前缀那条用例用 `.txt` 样本会空过，换成 `.py` 才真的有牙。

**没做**：没执行任何实际删除（本轮只交付机制与数字）；~~`maintenance` 的磁盘段没进健康面板 UI~~（同日 §16.34 已渲染，并给了设置与手动回收入口）；`project_stages` 的复制本身仍是整项目两份，`_MAX_TOTAL_BYTES` 只管 cp 不管 stage —— 那是「让副本变小」的另一件事，不在保留期这一条里。

### 16.32 任务快照改成按字节存，并停止谎报还原成功（2026-11-01）

§16.28 记下的那条「本轮未修」缺陷今天修了。它不是理论风险，是**可复现的静默数据损坏 + 一次假绿**：

- `task_snapshot`（game_workbench.py:2378 旧版）用 `open(..., encoding='utf-8', errors='replace')` 读内容存进快照；
- `task_revert` 再以 utf-8 把那段文本写回去。

最小复现（本轮实测）：一个 27 字节的 GBK 文本文件，「存快照 → 改 → 回滚」之后变成 **45 字节**，开头是 `efbfbd`（U+FFFD 的 UTF-8 编码），逐字节还原失败 —— 而返回值是 `{'ok': True, 'restored': 'snapshot'}`。损坏与谎报是同一条代码造成的，所以一起修。

- **存储**：`content_b64` + `sha256`（按字节，≤512 KB 上限不变）；`content` 只在能无损 UTF-8 解码时才给，作为预览 —— 反向守卫钉着这条，免得"改成一律 base64"把文本可读性一起弄没。
- **回滚**：按字节写，写完重读比对 `sha256`，**不一致就 `ok: False` + `restored bytes hash mismatch`**；不再出现"没还原成功却报成功"。
- **旧快照**（修复前存的、只有 lossy 文本）：仍写回文本以尽量恢复结构，但结果标 `restored: snapshot-lossy` 且 `ok: False` —— 那些字节本来就救不回来，不能假装可以。

**验证**：新增 `tests/test_task_snapshot_bytes.py` **6 passed**（GBK 逐字节 / 含 NUL 的二进制 / UTF-8 预览仍在 / 旧快照不许报干净 / 快照被篡改要报错 / 超限不内联）。三处变异逐条真红：退回按文本存 1 failed、写完不校验指纹 1 failed、lossy 仍报成功 1 failed。回归 `test_agent_workflow` + `test_task_route_wiring` + `test_game_workflow` + `test_write_journal` **102 passed**；前端 `engine.ts` 的快照响应类型同步补上 `content_b64` / `sha256`。

**没做**：`task_snapshot` 的 512 KB 上限之上仍是「不落内容、回滚走 git 路径」，非 Git 项目里超限文件的回滚仍只有 mtime/size 记账 —— 那是另一个决定（要不要把大文件内容放 blob 存储，而不是内联进任务 JSON）。

### 16.33 CI 为什么"每次推都红"：一条夹具错误挡住了后面所有步骤（2026-11-01）

一直记着的事实是「仓库 Actions 每次推都红 → 门等于不存在」。今天把它量到底了：

- `sqlite tests` job 里 `Run pytest-style lane` 步骤的结果是 **1 failed, 1081 passed, 4 skipped**，
  唯一红项是 `tests/test_live_vision.py::test_live_stream_delivers_...`，异常是 `starlette WebSocketDisconnect`。
- 这条**不是活体网络测试**（`analyze_live_frame_ep` 被 patch 掉了），当前环境同形复现：
  测试发 `origin: http://testserver`，而 `_origin_allowed`（api.py:3964）只放
  「origin == host 且 host 指向本服务」或 `DOCMIND_CORS_ORIGINS` 显式列出的来源 → 握手被 1008 关掉。
  守卫是后来加的（`503e27e4`），测试夹具没跟上（`d9b59223`）—— 所以错的是夹具，不是守卫。
- **真正的危害是级联**：GitHub Actions 步骤失败即跳过后续步骤，于是排在这条 lane 之后的
  `python -m unittest discover -s tests` 长期**根本没执行过**。本轮新增的写账本、
  磁盘保留期、快照字节、漏斗口径那批测试一次都没被 CI 跑过 —— 我一直以为"测试都在 CI 里红着或绿着"，
  实际是"它们没进过 CI"。

修：夹具换成当前环境同源对（`origin == host == 127.0.0.1:8000`），顺带把"带 origin 的浏览器套节能连上"真验上。
另加反向守卫 `test_foreign_origin_live_stream_socket_is_closed`。它第一版是**假守卫**：
只断言"连接被关"，而这条端点先查项目再查 origin，真实关闭原因是 `unknown project`，
所以把 `_origin_allowed` 放宽成恒真它照样绿。补上 `get_project` 的 patch 与**原因断言**之后，
放宽守卫才会红（`DID NOT RAISE`）。双向变异都验过：夹具退回 `testserver` → 正例红；放宽守卫 → 反例红。

**下一层的判据要先看 CI 实测**：红被修掉之后，那条一直没跑的 `unittest discover` 第一次真跑会报什么，
我现在不知道。所以本轮不预先建"已知红名单"机制（没有数据的白名单就是自欺）；
等 `ae7f486` 这条 run 的结果出来，按它的真实红集合再定。

### 16.34 磁盘回收交给用户：间隔 / 白名单 / 面板 UI（2026-11-01）

用户指令原话：「默认按时间回收，由用户自己设定多久清一次磁盘，然后加上白名单，可以不清除，记得加上前端 ui」。

**三个可设项**，落在 `.docmind/disk-retention-settings.json`：

- `interval_days`（默认 **30 天一次**，0 = 关闭自动清）—— 多久清一次，就是用户点名的「默认按时间回收」。
- `idle_days`（默认 30，下界 **1**）—— 闲置多少天算过期，三类共用一个数。下界不给 0：0 天等于「工作流一终态就删」，一次误设能清掉刚跑完的副本。
- `whitelist` —— 名单里的名字永不清。`normalize_whitelist` 把内置 `release / installer / *.zip` **叠在任何用户输入之前**，传 `[]` 也拿不掉；上限 64 条、单条 200 字符。

**做反过一次，就地改回**：第一版把默认间隔设成 0（"不可逆动作默认关闭"），而指令说的是**默认按时间回收**、由用户设频率。默认 0 等于装好即静默，正好是指令的反面。改回 30 天后出现的新风险是「升级完第一次体检当场删 3 GB」，所以调度锚点改成：**上次真动手的时刻**；从没真清过时用 `first_seen_ts`（第一次有记录的时刻）——首轮体检只记基线，第一轮真清落在 30 天后。`first_seen_ts` 跨记录保留，否则用户每点一次「重新扫描」就把自动清往后推一个周期；`_last_apply_ts` 仍然只认 `applied=True`，干跑不续期。

**白名单是两道，不是一道**：计划阶段 `filter_whitelisted` 把命中项从 `reclaim` 改回 `keep` 并写上 `whitelisted_by`（面板据此回答「这条明明超期为什么不清」）；`apply_items` 在动手处再过一遍，因为 `items` 可能来自别的调用方。两道互为备份的代价是**单点变异测不出来**——所以 `test_apply_items_refuses_a_whitelisted_name_even_when_told_to_reclaim` 直接喂给执行器，并带一条「不带名单就真删得掉」的对照组，证明挡住它的是白名单而不是别的守卫。

**调度**：`schedule_state()` 一处给出 `due / last_apply_ts / first_seen_ts / next_due_ts`，面板与后台线程读同一份判定，不各写一套。后台 `scheduled_pass()` 每次体检都刷新计划，只有到点才 `apply=True`。界面里写的是诚实口径：体检本身每天一次，真正动手可能比你设的日期晚一天；从没跑过体检时显示「首轮只记基线」，不写成「未到点」。

**三个专用端点**（不走 `/api/config`，理由与记忆开关同一条）：`GET /api/disk-retention` 给设置 + `ranges` + 到点判定 + 上次记录，**不现扫**；`POST /api/disk-retention/settings` 只覆盖请求里出现的字段（一次改一格不许把另外两格写回默认）；`POST /api/disk-retention/run` 的 `apply=true` 必须带 `confirm`，缺了直接 400，与 `/api/memory/maintain` 同一道闸。

**边界单源**：`ranges` 由后端下发，前端 `input` 的 `min/max` 读它。浏览器回归属意用**非默认**载荷（400 / 800）——组件若把 3650 写死在模板里，那一遍就红；同一脚本再跑一遍真接口断言 `max === 3650`，两头钉住同一条链。

**实测**：真接口 `POST /run {apply:false}` 在当前环境上 **13.4 s**，可回收 **3.37 GB / 7 项**（全部来自 `dist/`），`kept_items` 159。13 秒意味着按钮必须有反馈，忙态文案写成「正在扫描整盘副本，要十几秒…」。顺带核实一条与项目记忆相反的环境事实：记忆里写着「当前环境 `shutil.rmtree` 被换成回收站」，实测本 venv 里它是 stock —— 那条是某沙箱工具的条件，不是这里；所以 UI 不写「记得清空回收站」。

**验证**：`tests/test_disk_retention.py` 27 passed、`tests/test_disk_retention_api.py` 18 passed、`tests/test_maintenance.py` 12 passed。变异十三条真红：局部更新丢掉 `None` 守卫 / 丢 `confirm` 闸 / `interval=0` 判到点 / 干跑真删 / 白名单丢内置项（端点层 5 条）+ 动手处白名单失效 / 单次上限失效 / 越界根校验失效 / 干跑标志失效（执行层 4 条）+ 干跑不继承真动手时刻 / 调度只看基线 / 从没记录就判到点 / 默认间隔退回 0（调度层 4 条）。计划层白名单那一条单独变异**不红**（被执行层兜住），按上面的对照组拆开各钉一层。前端 `frontend/tests/diskRetention.browser.mjs` 40/40，`memoryFunnel.browser.mjs` 47/47 未回归，`vue-tsc` 干净。

**没做**：设置页没再放一份同样的三格——面板那三格旁边就是实时数字，两处放等于两个真值来源；`dist/` 条目在 `apply_items` 里没有根目录校验（`roots` 只映射 `.docmind` 下那两类），因为它的路径来自 `project_root/dist` 现场扫描、且 API 不接受调用方传路径 —— 将来接第三方调用方时得先补这一道。

### 16.35 学习环最后两格为什么是 0：回执被结论文本压过去了（2026-11-01）

量了才看清。30 天里固化实际跑了 106 次（keep 60 / skip 39 / 错误 1）、产出 57 个候选，而**采纳 0 / 晋升 0**；本项目 57 个候选里 **0 个带 `receipts`**。所以断点不在"没人点采纳"，在**证据根本没挂到候选上**。

根因在 `_trivial()`：只要最终答复里出现「尚未完成验证 / 不能确认任务成功 / 未通过验证」，整轮固化就被跳过，不管这轮有没有回执。全库 12 个带回执的回合里 **6 个**因此被跳过（`consolidate.skip` 的原因分布：`status:failed` 27、`keep_false` 6、`unverified_turn` 6）；本项目唯一那个带回执的回合（`ep-4aa02e6892d9`）正是这么被跳过的。那句措辞的真实含义通常是"没把整套套件跑完"，而 pass 回执说明验证确实跑过并通过——结构化的回执应当压过散文措辞。

判据改成**回执优先**：有 `result == "pass"` 的回执时文本不再决定跳过；`fail` / `uncertain` 回执不改变保守方向（仍然跳过）。

写这段时踩到一个自己的坑：`_has_pass_receipt` 第一版把 `receipts.get` 包在 `except Exception` 里，而 `receipts` 根本没 import —— `NameError` 被吞成「没有回执」，连跑两次测试才看出来。现在不吞（`receipts.get` 自己已经把坏文件归成 None），编程错误要能当场炸。

**没做**：没有回填历史回合（被跳过的那几轮不会重跑固化），所以第一个带证据的候选要等下一轮真实带回执的回合；采纳仍然必须由人点（不代点）。

**验证**：`tests/test_memory_v2_p0.py` 的固化用例 9 条全绿，整套记忆测试 **174 passed**；两条变异真红（退回"文本压过回执"、任意回执都当通过）。

### 16.36 CI 红名单通道：先让红可读，再逐条归因（2026-11-01）

CI 日志的下载域名（objects.githubusercontent.com）在当前环境上不可达，"CI 红"一直是零信息量。做法：两个测试 lane 把输出落盘 → `tools/ci_red_summary.py` 解析（unittest 的 `FAIL: x (mod.Cls.test)`、pytest 的 `FAILED path::node - reason`）→ 打成 `::error file=,title=::` 注释 → `gh api .../check-runs/<job>/annotations` 走 api.github.com 可读。注释带 traceback 最后一行（异常文本），只给用例名等于还要回去捞日志。

**两个踩坑，都记进守卫**：

1. `run:` 默认 `bash -e`。测试返回 1 就直接终止，`rc=$?` 与摘要步骤从未执行 —— 第一次上线后 CI 一条注释都没有。两步都加 `set +e`，并由 `test_shell_errexit_is_disabled_around_the_test_command` 钉住。
2. `python -m unittest` **默认不缓冲**测试输出，而 `main()` 会往 stdout 打 `::error` 行 —— 于是**夹具里那条假红**（`test_engine_single_instance`）进了 step 日志，被 GitHub 当成真注释。夹具的「红」和真的红在 API 里长得一模一样，这是这次最贵的一课：测试里改用 `redirect_stdout` 接住，并断言它确实打出了注释行。

**归因结果**（真 CI 跑 + 本地 5322 条全量交叉核对）：

| 红 | 结论 |
|---|---|
| engine_start 10 条 | **真缺陷**：`api_routes/engine.py` 调 `ctx.engine_start`，api.py 没导入它 → `POST /api/engine/start` 一调就 AttributeError。补导入后 66 passed |
| MCP live playwright 1 条 | **真缺陷**：浏览器连接器走 stdio，被 10-15 的本地引擎豁免顺带放行，联网关关着浏览器工具仍在工具集里。按服务名归到 `group="web"` |
| voice 2 / SSE 2 | 本地全量与 CI 绿色 run 都没复现；探针 run 里那两条注释其实是上面第 2 条的夹具泄漏，不是它们真的红了 |
| ScheduleTests 1 条 | **测试自身的竞态**：等 `call_count` 一加一就停线程，检查还在跑（磁盘扫描十几秒），时间戳没落盘。改成等副作用 |

**方法结论**：原来的"14 红基线"里有 **11 条是真缺陷**。基线红不等于已知无害 —— 它们被当成环境噪声忽略了若干轮，其中一条是端点一调就崩。

### 16.37 采纳为什么是 0：不是被错误跳过，是根本没有通过的回执（2026-11-02）

§16.35 把"结论文本压过回执"改掉之后，我在真实语料上重放了一次固化（目标是当时被 `unverified_turn` 跳过的 `ep-4aa02e6892d9`）——结果仍然跳过，原因换了：**它的回执是 `fail`**，不是 `pass`。静态判断对新规则是保守正确的。

于是量了整条上游：

- 全库 12 个带回执的回合，只有 **2 个**含 pass 回执，且都在早期项目里，早已被固化过；
- 当前项目 30 天 **3 条回执，全部 `verify/fail/self_verify`**（证据是三个 docs 文件的校验值为 `False`）；`test` 类型回执 0 条。

所以"采纳 0 / 晋升 0"不是链路断了，是**这项目没有产出过可采纳的证据**。这两件事的处理方式完全不同：前者修代码，后者改工作方式（跑测试并让它通过），面板必须把它们分开说。

**改动**：`health.report` 新增 `receipts`（近 30 天 total/pass/fail/uncertain）与两条警告——`no_receipt`（一条都没有）、`no_pass_receipt`（有但全没通过）；健康面板加一行「近 30 天验证回执 3 条（通过 0 / 未通过 3）——采纳/晋升要的是「通过」的回执」。窗口与漏斗同步（30 天），别出现两处各说各的时间段。

**验证**：健康用例 9 条（含"60 天前的回执不算进 30 天"）；三条变异真红（不报缺证据 / 有 pass 也报全未通过 / 窗口失效）；浏览器 47/47 未回归，新行对比度 14.89、12px、不溢出。

**没做**：没有为了让数字好看去生成或回填回执——采纳要有证据，证据不能造。

### 16.38 30 天没有 pass 回执：`.md` 写入没有校验器，被记成了「校验失败」（2026-11-02）

§16.37 只说"没有通过的回执"，没说为什么。追到那一轮的台账原句：

```
observation: 已创建 docs\notes\passed-vs-score.md（513 字节，路径沙箱校验通过）
observation: [自验证未完成] docs\notes\passed-vs-score.md：无可执行的校验（该文件类型无对应校验器）…
```

写成功了，但 `self_verify` 对 `.md` 没有可跑的检查 → `finalize_verification` 给 `status=skipped`、`passed=False`；而 `verification_message` 对 skipped / partial / failed **都返回 False**，于是 `turn.verification_targets[file]=False` → 台账 `"verification": {"…md": false}, "verified": false` → 回执 `result=fail` → 固化按「未验证回合」跳过。整条链上「没能校验」被压成了「校验失败」，30 天 3 条回执全是这么来的（三个 docs 写入）。

**改法：把结论改成三态**，一路透传：

| 位置 | 之前 | 现在 |
|---|---|---|
| `verification_message` | skipped/partial → False | → **None**（没能校验） |
| `_run_self_verify` 异常 | False | → **None** |
| `turn.verification_targets` | bool | `True / False / None`（`verified = all(is True)`） |
| 台账持久化 / 恢复 | `bool(v)` | 原样保留 None |
| `turns.record_turn` 回执 | 任一 falsy → fail | **只有 `is False` 才是 fail**，其余 uncertain |

**没做**：没有给 `.md` 加一个「文件存在且非空」式校验器去凑 pass —— 那是把没验过的东西标成验过，比记 unsure 更糟。要让文档写入产出真证据，得有一个有判别力的文档校验（外链可达 / 代码块配平 / 引用可解析），那是另一件事，单独做。

**验证**：`test_self_verify.py` 新增三条（无校验器→None、只跑一部分→None、异常→None），`test_memory_v2_p0.py` 新增两条（None→uncertain、同时有 False 时仍 fail）；两文件 **153 passed**；三条变异真红（skipped 退回 False / 回执层不区分三态 / 异常退回 False）。

### 16.39 校验器覆盖审计：还有哪些写操作「没有校验器」（2026-11-02）

§16.38 修完 `.md` 之后问了一句"别处是不是也缺"，按两条轴量了一遍。

**轴一：文件类型**（`_sv_classify` 的桶 vs 仓库实际文件数；数字来自 `os.walk`，排除 `.git/.venv/.docmind/dist/web/__pycache__`）

| 类型 | 之前 | 现在 | 仓库里有 |
|---|---|---|---|
| `.py` | backend | — | 2001 |
| `.ts/.tsx/.vue/.js` | frontend | — | 101 / 32 |
| **`.mjs`** | **无** | frontend | 45 |
| `.html/.htm/.css` | web（html 另挂 visual） | — | 46 / 39 |
| **`.json`** | **无** | data（json 解析） | 1399 |
| **`.jsonl`** | **无** | data（逐行解析，报行号） | 33 |
| **`.yaml/.yml/.toml`** | **无** | data（safe_load / tomllib） | — |
| **`.md`** | **无** | docs（UTF-8 / 无 NUL / 围栏成对） | 215 |
| `.sql` | 无 | **仍未做** | 80 |
| `.gd/.tscn` | 仅路径含 `scene` 才进 scene 桶 | **仍未做** | — |

**轴二：写工具 vs 写后收尾门**。收尾门只认 `apply_edit / dev_apply_edits / create_file / dev_region_edit` 四个工具；17 个写类工具里另外 13 个不在门内：`dev_patch`、`dev_apply_regions`、`dev_move`、`create_external_file`、`edit_external_file`、`delete_external_file`、`create_artifact`、`dev_skill_create`、`dev_preview_adapter_create`、`dev_mcp_remove`、`dev_asset_get/register`、`memory_save`。其中 **`dev_patch` / `dev_apply_regions` 是改代码的工具**：用它们改完代码，回合里没有任何验证目标，于是既不 pass 也不 fail —— 是**没有证据**，比 `.md` 那条更隐蔽（那条至少落了一笔错的 fail）。

**本轮做的**：`.mjs` 归前端；新增 `data` / `docs` 两个 scope（只做解析与可读性，宁漏不误报 —— 收尾门每次写都跑，假红会诱导模型改本来正确的文件）。八条用例 + 四条变异（`.mjs` 不算前端 / `.json` 不进数据桶 / 围栏不配对也放行 / NUL 不查）逐条真红。

**本轮没做，以及为什么**：
- `dev_patch` / `dev_apply_regions` 接进收尾门 —— 要先弄清它们 observation 里的写入路径格式（`_parse_written_rel` 目前只认「已写入 / 已创建」与批量原子写两种），盲接会把路径解析错、去验证另一个文件。
- `.sql` 语法校验 —— 标准库没有解析器，为它引第三方依赖不划算。
- `.gd/.tscn` —— 现有 scene 桶按"路径里含 scene"判断，`scripts/player.gd` 会漏；要按扩展名重建桶，得先有 Godot 侧的校验器。

### 16.40 补上 SQL 与 dev_patch：两条最贵的「没有校验器」缺口（2026-11-02）

§16.39 审计出两处：`.sql` 没有校验器（仓库里 80 个），`dev_patch` 不在写后收尾门内 —— 而它是**改代码**的工具，用它改完，回合既不 pass 也不 fail，是「没有证据」。

**SQL**：`_sv_verify_sql` 用标准库 `sqlite3.complete_statement` 切句，检查"最后不许剩下没以分号收尾的半截语句"。它按 SQL 字面量规则切，所以字符串里的分号、`CREATE TRIGGER … BEGIN … END;` 的内部分号都不会误切。**刻意不连库执行**：迁移脚本引用尚不存在的表是语义问题不是语法错误，执行它会把正确脚本判红。纯注释文件按 0 条语句通过。

**dev_patch**：`patch_apply.render_patch` 成功时的输出是「补丁已应用：N 个文件…」+ 每行「  路径  +a -r（新建）」。`_parse_written_rel` 增加该格式（多文件返回逗号分隔）；`dry_run` 的文案是「校验通过（dry_run，未写盘）」，此时返回 None —— 没写盘就不能触发验证。写工具集合抽成 `agent._VERIFY_AFTER_WRITE_TOOLS`，测试可以直接断言门内有哪些工具。

**验证**：`test_self_verify.py` 新增 10 条（SQL 5 + 观测解析 5，其中一条是**真打补丁**的往返：真实 render → 解析 → 自验证，格式一变就红）；`test_self_verify.py` + `test_memory_v2_p0.py` **171 passed**；四条变异真红（SQL 截断不报 / 按行尾分号硬切 / dry-run 也触发验证 / dev_patch 不在门内）。其中「按行尾分号硬切」第一次**没抓住** —— 原用例的两条语句恰好都在行尾结束，补了一条"分号在字符串行尾"的用例才有牙。

**仍未做**：`dev_apply_regions`（写的是 `regions.json`，不是代码）；`.gd/.tscn`（要先有 Godot 侧校验器）。

### 16.41 补上分区配置与 Godot 文本资源的校验器（2026-11-02）

§16.40 之后还剩两项，这次一并补掉。

**`dev_apply_regions`（写 `regions.json`）**：它 apply 时已经 `validate_region_config` 过一遍方案，所以再验一遍方案没有信息量。真正会坏的是**落盘之后**的状态：文件被写成非法 JSON，或者分区目录被别的写操作删掉 —— 后者一旦发生，后续所有按分区限定的写都会以"越区"被拒。`_sv_verify_regions` 因此只查三件事：JSON 可解析、每条 key/dir 齐全且 key 不重复、目录真的存在。`regions.json` 从 `data` 桶里摘出来单独走这个桶（不重复报两次），并加进写后收尾门集合。

**Godot 文本资源**（`.gd` / `.tscn` / `.tres` / `.gdshader` / `project.godot`）：不调 Godot 本体（`--check-only` 要二进制、会拉引擎，CI 与大多数写后场景都没有），只做**结构**校验：

| 类型 | 判据 |
|---|---|
| `.gd` | 跳过字符串与 `#` 注释后 `() [] {}` 配平 |
| `.gdshader` | 跳过字符串与 `//` `/* */` 注释后配平 |
| `.tscn` | 配平 + 必须以 `[gd_scene` 开头 |
| `.tres` | 配平 + 必须以 `[gd_resource` 开头 |
| `project.godot` | 配平 |

字符串里的 `{`（如 `print("{ok}")`）不算括号 —— 收尾门的通则是宁漏不误报。它抓的是截断（`var d = {` 写到一半），不是语义错误；语义只有 Godot 能判。

**验证**：`test_self_verify.py` 新增 11 条（Godot 5 + 分区 4 + 观测解析/门内 2），连同记忆套件 **180 passed**；四条变异真红（分区目录不查 / `.gd` 不查配平 / `.tscn` 不查文件头 / `dev_apply_regions` 不在门内）。变异脚本用 `try/finally` 保证还原，并按字节比对确认 `tools.py`、`agent.py` 已还原。

**仍未做**：`.tscn` 里 `ext_resource path="res://…"` 的悬空引用 —— 需要先定位 Godot 工程根并区分「导入期生成」的资源，误报风险比收益大。

### 16.42 那 20 条「本环境未验证」在当前环境逐条验掉（2026-11-02）

CI 跑 `run_all.py --no-live`，live 变异只记「本环境未验证」，既不算抓住也不算活下来。当前环境是 Windows + 真 Edge，逐条跑了一遍：

| 电池 | 条数 | 怎么验的 | 结果 |
|---|---|---|---|
| `windows_sandbox` | 10 | 整块去掉 `--no-live` 重跑 | **28/28 抓到，0 未验证**（304 秒） |
| `app_test` | 3 | `LivePageTests`（基线 8 条全绿，161 秒） | 就绪探测恒真 → `test_a_backend_that_cannot_start_is_red_not_silent` 红；服务不回收 → 6 条红（含 `test_nothing_is_left_behind`）；不带假设备 → `test_the_stream_tier_actually_hears_the_fake_microphone` 红 |
| `page_action` | 4 | `BrowserActionTests` 两条（基线 9 条全绿，35 秒） | 四条各自判红 1 条（可见性判定、不可见命中单独计、`full_length` 上报、读取截断） |
| `workflow_events` | 3 | `ToolHooksActuallyFireTests`（基线 6 条全绿，30 秒） | 不转发 → 2 红；只转 before → 1 红；配额压到 1 → 3 红 |

**踩到的是我探针的坑，不是电池的坑**：多行锚点用 `open(newline='')` 读进来带 `\r\n`，跟电池里写死的 `\n` 锚点对不上，命中数 0 —— 我一度以为"这条变异没有锚点"。引擎的做法是 `read_text`/`write_text`（读时归一成 `\n`，写时按平台还原），照它改完就命中 1 次并判红。**锚点命中数必须按引擎的读法量**，否则会把"我的探针错了"记成"电池坏了"。

**结论**：`363/383 + 20 未验证` 在当前环境的真实覆盖面是 **383 条全部抓住、0 条活下来**。全部跑完后 1126 个跟踪文件的 SHA-256 汇总与开跑前逐字节一致。

### 16.43 写后收尾门补上 `dev_move` 与 `dev_add_region`：移动断链终于有人验（2026-11-02）

§16.39 列的 13 个「不在收尾门内」的写工具里，真正会弄坏代码的只剩两个：`dev_move`（移动/重命名后没有任何东西验引用是否断掉）和 `dev_add_region`（与已做的 `dev_apply_regions` 同一载荷、同一目标文件，纯属漏网）。这次一并补掉，门内工具从 6 个变成 8 个。

**`dev_move` 原来是什么情况**：`patch_apply.render_move` 落盘后只回一句「已移动 src → dst（engine）」，而它自己的工具文档写着「移动后请用 dev_find_references / grep 检查旧路径的 import 与引用，再用 dev_diagnostics 确认没有打断」——那句话本来就该是收尾门干的，交给模型自觉等于没做。更糟的是门当时也认不下这条输出：`_parse_written_rel` 只解析新文件，而 `py_compile` 只编译新文件，旧引用一条都不查，**门"跑过了"却什么都没验到**，比不跑更像已验证。

**`_sv_verify_moves`（新 scope `moves`）** 按 `dev_move` 的 observation 拿到 (旧路径, 新路径)，三件事按顺序判：

| 判据 | 红的样子 |
|---|---|
| 新路径必须是存在的文件 | `移动后目标不存在：<dst>` |
| 旧路径必须已不在（防「只复制没移动」） | `旧路径仍然存在（移动没有生效）` |
| 全仓跟踪文件里不该再有人引用旧路径 | `<引用方> 还在引用已移走的 <src>` |

第三条只搜两种**足够具体**的形态，守收尾门「宁漏不误报」的通则（每次写都跑，假红会诱导模型去改本来正确的文件）：
- ① `git grep -F` 搜带目录的相对路径原文。**只在 `src` 含 `/` 时才搜**：裸文件名（`foo.py`）到处都在写，搜它必假红。
- ② `git grep -E` 搜 Python 导入行：`(^|[^A-Za-z0-9_.])(import|from) +<点号模块名>([^A-Za-z0-9_]|$)`。`pkg/old_name.py` 变成 `pkg.old_name`，`__init__` 折成包名；前置排除 `[A-Za-z0-9_.]` 让 `from pkg.old_name_v2` 不算命中，后置排除 `[A-Za-z0-9_]` 让 `old_name_backup` 不算命中；同时覆盖 `import x`、`import x as y`、`from x import y`、缩进与行首。
- TS/Vue 的相对说明符（`./foo/bar`）要逐个引用方解析才能判，本轮不做，写进 `note` 说明没覆盖。

**`git grep` 的返回码是三态，不是两态**：0（有命中）和 1（查过、无命中）才算"知道"；其他（不是 git 仓库、pattern 非法、git 不在 PATH）返回 `None` = **不知道** → 记 `skipped`，既不记失败也不记通过。这条差点没牙：见下面变异。

**`dev_add_region`**：`tools.py:9617` 的成功文案是「已新增/更新分区 key（dir/）并写入 regions.json。」，`_parse_written_rel` 原先只认 `dev_apply_regions` 的文案，这条没进 → 现在两条都落到 `regions.json`，`_sv_verify_regions`（§16.41）跟着跑。

**验证**：`tests/test_self_verify.py` 新增 `SelfVerifyMovesTest` 8 条 + `WriteGateCoverageTest` 2 条。moves 那 8 条在**真临时 git 仓库**里跑（建包、写真 import、真移动、再让门去 grep），其中一条直接用 `render_move` 的真实输出文案做端到端，文案一改就红。合跑 `test_self_verify` + `test_memory_v2_p0` + `test_dev_patch_move` = **227 passed**（230 秒）。

**五条变异里两条一开始活下来，都是我的用例没造出现场**：
- 变异「关掉 ①（路径原文搜索）」活下来 —— 8 条用例的引用全是 Python import 行，① 一条都没被触发过。补 `test_path_reference_after_move_is_red`（引用写在 `.md` 里的路径原文，只有 ① 抓得到）→ 红。
- 变异「把 git 报错当成没人引用」（`if proc.returncode not in (0,1): return None` → `if False:`）活下来 —— 原 `test_no_git_is_skipped_not_green` 是**整块 patch 掉 `_git_grep_files`** 让它返回 None，函数内部「返回码不是 0/1 就算不知道」那条分支根本没被执行到。补 `test_git_error_is_not_read_as_nobody_references_it`：仓库照常、只把 `subprocess.run` 里 git grep 那一步换成返回码 2，断言判 partial/skipped 而不是通过 → 红。**patch 掉整个协作者 = 该协作者内部的所有分支都没被这条用例碰过**，这是它活下来的根因。
- 另三条（新文件不查在不在 / 旧文件仍在也放行 / `dev_add_region` 不在门内）第一次就各自判红。

**为什么剩下那 11 个写工具仍然不进门**：`create_external_file` / `edit_external_file` / `delete_external_file` 写的是仓库外的用户文件，代码校验器管不着，也不该把用户桌面判红；`create_artifact` / `dev_skill_create` / `dev_preview_adapter_create` 产的是文档、技能、适配器；`dev_mcp_remove` / `dev_asset_get` / `dev_asset_register` / `memory_save` 改的是注册表与记忆。共同点是**不产生会被 import 的代码**，硬接进代码收尾门只换来假红。至此「写工具 vs 收尾门」这条轴的覆盖问题收尾。

### 16.44 CI 补上前端 lint 门与 job 超时（外加一条被变异逼出来的「邻门」断言）（2026-11-02）

§16.43 收尾后按根因排下来的第一条：**能力躺在仓库里、CI 从不执行它**。实量：`frontend/eslint.config.mjs` 配着、`eslint` 在 devDependencies 里、`lint` 脚本也在，agent 的 `dev_diagnostics` 甚至会按需跑它（`diagnostics.py` 的 `LINT_GATES = True`）—— 但 `harness.yml` 里 `lint / eslint / coverage` 出现 **0 次**；同一份文件里 `timeout-minutes`、`concurrency`、`upload-artifact` 各 **0 处**。也就是说前端源码在**合并前**没有任何 lint 门，红只会在某个恰好去诊断的时刻冒出来。

第一次以 CI 口径跑 `npm run lint`：**退出码 1，1 条 error** —— [frontend/src/workbench/components/ChatDock.vue:1109](../frontend/src/workbench/components/ChatDock.vue) 的 `no-useless-assignment`（`sid = await createSession()` 赋完再没被读，下游读的是 `currentSessionId()`）。改动只把 `let sid` 收成 `const`、去掉那次赋值，行为不变；`npm run typecheck` 退出码 0、`npm run test:node` **158 passed / 0 fail**。

**做了三件事**：① 修掉那条死赋值；② sqlite lane 加 `Lint workbench frontend (eslint)` 步骤（必须挂 sqlite —— `setup-node` 只在那条 lane 装，挂 postgres 会因为没 `npm ci` 而红）；③ job 补 `timeout-minutes: 60`（整条 lane 正常耗时实测 20–30 分钟；默认 6 小时意味着一次死锁就把 runner 占满，而红名单摘要只有走到那一步才打印）。

**守卫 `tests/test_ci_lint_gate.py`（13 条）**：步骤在不在（按命令本体找，改名绕不过）、`working-directory` 对不对、跑没跑在 `npm ci` 之后、挂在哪条 lane、退出码有没有被 `|| true` / `continue-on-error` 吞、eslint 是不是真依赖、flat config 存不存在、`lint` 脚本是不是真扫 `src`（扫一个空目录=恒绿的假门），以及**当场真跑一次 linter 证明它现在绿** —— 一个当场就红的门接进 CI 只是把 CI 点着。

**一条变异活下来，逼出「邻门」断言**：变异「删掉步骤头三行（`- name:` / `if:` / `working-directory:`）」跑完守卫 **10 条全绿**。原因不是守卫失灵，而是删完只剩一行 `run: npm run lint`，它**并进上一条步骤的 YAML 映射**，同键后者覆盖前者 —— 于是「跑前端行为测试」那一步悄悄变成了跑 lint，而所有断言都只盯 lint 自己。补 `SiblingGatesSurviveTests`（lint 命令恰好只出现在 1 个步骤、`npm run test:node` 与 `npm run build` 都还在）后：整块删除与只删头三行两种变异**都判红**。最终 10 条变异 **0 条活下来**，三个被改文件按字节还原一致。教训：**接新门必须同时断言邻门的命令没被吃掉**，YAML 同键覆盖是静默的。

**刻意不做，以及为什么**：
- **不把 `ruff check` 裸接进 CI**。`ruff` 在 `requirements.txt` 里、`dev_diagnostics` 会按需跑，但本仓库没有 ruff 配置，`diagnostics.py` 自己记着原因（默认规则会把上千条风格提醒刷给 Agent）。接进去的第一天就是上千条噪声，比没有门更坏 —— 它让人误以为有人在管。要接得先定规则集并量存量。
- **不加 `concurrency`（并发取消）**：它会取消同一 ref 在飞的验证 run，而现在每次推送都想要一份完整结论。
- **不把 `frontend/tests/*.mjs` 纳入 lint 范围**：`eslint src` 只扫 `src`，仓库里 205 个 `.mjs` 大多在测试目录；扩范围要先量存量，不能凭想象。

### 16.45 Python 侧同族缺口：ruff 真缺陷门接进 CI，接的门当天抓到 3 条活的（2026-11-02）

§16.44 之后同形状的第二条：`ruff` 在 `requirements.txt:43`、`dev_diagnostics` 会按需跑它，但 `harness.yml` 里 `ruff` 出现 **0 次** —— Python 侧合并前没有静态缺陷门。

**先量存量再决定放哪几条规则**（这条决定整道门的成败）：`ruff check --select F` 在本仓库 **195 条** —— F401 未用 import 132、F841 未用变量 50、F541 4、F402 3、F811 3、F821 3。裸接整组 `F` 的第一天就是 195 行噪声，比没有门更坏（它让人误以为有人在管）。所以只放**真缺陷类**三条 `F821`（未定义名）/ `F811`（重复定义且旧值没被用）/ `F402`（循环变量遮蔽导入）= **9 条**，逐条修掉：

| 位置 | 规则 | 实况 |
|---|---|---|
| `agent_runtime/app_test.py` 425/686/775 | F821 | `Mapping` 只写进注解却没 import。文件第 24 行有 `from __future__ import annotations`，**导入期不炸**，但 `typing.get_type_hints(server_env)` 实测抛 `NameError: name 'Mapping' is not defined` —— 一做类型内省就死，与本仓 `receipts` 未导入那类同族 |
| `regions.py:246` | F811 | 函数里再 `import sys`，模块级第 20 行已有 → 删局部 |
| `tests/test_log_view.py:232` | F811 | 函数里 `import tools` 会**绕过电池注入的被变异模块**（模块级那份就是为 `BIND='tools'` 准备的）→ 删掉局部导入后电池反而更有效，复跑 `job_logs` **6/6 抓到** |
| `tests/test_workflow_three_valued_status.py` | F811 | `review_status` 模块级导了、函数里又导一次，而模块级那份没人用 → 从模块级列表摘掉，保留函数内那份（按 `sys.modules` 现取，重载后仍拿到新实现） |
| `tests/test_memory_v2_p0.py` 1048/1531/1570 | F402 | `for index in range(...)` 把同文件导入的 `index` 模块遮蔽 → 循环变量改名 `n` |

**接线**：`Static defect gate (ruff F821/F811/F402)` 步骤，排在装 Python 依赖之后，**两条 lane 都跑**（不带 `if`，防止被悄悄 park 到一条上）。

**守卫 `tests/test_ci_static_defect_gate.py`（9 条）的核心设计：规则集从工作流里解析出来，再拿它当场真跑一次。** 于是「把规则改宽成整组 `F`」被现场 195 条判红、「缩到只剩 `F821`」被子集断言判红 —— 两种方向都跑不掉。其余断言：扫描目标必须是仓库根（缩成一个子目录就只守一小块却仍然显示绿）、退出码不许被 `|| true` / `continue-on-error` 吞、ruff 必须在 `requirements.txt` 里、以及**邻门的命令仍在**（`npm run lint` / `npm run test:node` / `compileall`）—— 那是 §16.44 今早刚付过学费的一条：只删步骤头三行时，剩下的 `run:` 会并进上一条步骤、YAML 同键后者覆盖前者。

**验证**：10 条变异（整块删步骤、只删头三行、`|| true`、放成 `F`、缩成 `F821`、目标缩到子目录、`continue-on-error`、park 到单条 lane、排到装依赖之前、ruff 从依赖消失）**0 条活下来**，两个被改文件按字节还原一致。受影响用例：`test_log_view` + `test_workflow_three_valued_status` + `test_app_test` **133 passed / 145 subtests**，`test_memory_v2_p0` + 两份 regions **142 passed**，`job_logs` 电池 6/6，两份接线门守卫 22 passed。CI 侧 §16.44 那批已双矩阵 success（`Lint workbench frontend (eslint)` 步骤 conclusion=success，是这道门第一次在 CI 环境真跑）。

**刻意不做**：整组 `F`（195 条噪声）；`ruff check --fix` 一把梭（140 条可自动修，会连带改到别的 lane 的文件，并把真缺陷和无用 import 混进同一个提交）。F401/F841 的存量按批单独清，**清一批再把那条规则放进门** —— 门的规则集只增不减，由守卫的子集断言钉住。

### 16.46 第二批：F541 与 F841 清零并把门放宽到五条（2026-11-02）

§16.45 立的判据是「清一批放一条」，这一批就是第一次执行它：F541（f-string 根本没有占位符）**4 条**、F841（赋值后没人读）**50 条**，共 54 处，42 个文件、新增 29 行 / 删除 57 行。清完把规则放进门：`--select F821,F811,F402,F541,F841`。

**为什么不用 `--fix`**：ruff 把 F841 全标成 **unsafe fix** —— 它不知道右边那次调用有没有副作用。判据写成显式规则，由 `.tmp/clear_f841.py` 逐处分类：

| RHS 形状 | 处理 | 例子 |
|---|---|---|
| 没有调用（字面量、算术、`None`、推导） | 整行删 | `seen = 0`、`root_repo = None`、`events = []` |
| 全部调用都在**纯函数白名单**里（`len` / `sorted` / `str` / `json.load` / `os.path.join` / `.get` / `.split` / `re.search` / `struct.unpack_from` / `unittest.TestLoader` …） | 整行删 | `ref=set.intersection(*keys.values())`、`orig = detached.get('restored_rect') or rect_after` |
| 只要有一个**不认识的调用** | **保留调用、去掉绑定** | `q1 = self.mgr.subscribe(wid)` → `self.mgr.subscribe(wid)`；`abandoned = make(...)`；`result = hooks.run_workflow(...)` |
| `except X as e:` 里 `e` 没人用 | 去掉 ` as e` | `dev_server.py` 的 `except urllib.error.HTTPError as exc:` |
| `with ctx() as v:` 里 `v` 没人用 | 去掉 ` as v`（手工，2 处） | `patch.object(gw.subprocess,'Popen',...) as popen` |

**两处必须人判的**：`head_check.py` 的 `cleaned = safe_relative(str(argv[0])) or str(argv[0])` —— `safe_relative` 是**校验器**，可能抛错，所以保留调用（去掉无副作用的 `or` 尾巴）而不是删整行；`tool_install.py` 的 `stderr = str(getattr(completed, "stderr", ...) ...)` 是纯取值，整行删（它的兄弟 `stdout` 才是被用的那份）。

**自己造的一个新缺陷（被 ast 全量扫描抓到，不是被单测抓到的）**：脚本按行删除时把 `tests/test_projects_qa.py` 里 `with open(config.STATE_FILE, ...) as f:` 的**唯一语句体**删掉了 → `SyntaxError: expected an indented block after 'with' statement`。这类"删除把块掏空"的形态，靠跑测试也可能被跳过（该文件不在快子集里），所以改完对**全部 43 个被改 py 文件**跑一遍 `ast.parse`，一处坏全部现形。补法保留原意：`with open(...) as f: json.load(f)`（读回一遍，写进 STATE_FILE 的必须是合法 JSON）。另有一处 `desktop.py` 被编辑器从 LF 改成 CRLF，按原风格还原。

**棘轮有没有牙，另外单独验**：往 tracked 文件里注入一条新死赋值（F841）与一条新的无占位符 f-string（F541），各跑一次守卫 → 两次都判红（`1 failed`），文件按字节还原一致。这条是必须的：加了规则却没人因此变红，等于门里放了个装饰。

**验证**：被改动的 30 个测试文件 + `test_dev_server` / `test_head_check` / `test_tool_install` / `test_symbols` / `test_workbench_fs` 合跑 **547 passed / 72 subtests，退出码 0**（11 分 25 秒）；全量变异电池 `--no-live` **363/383 抓到、20 条本环境未验证、0 条活下来、1184 秒** —— 与基线逐条一致，说明这批删除没碰到任何锚点；`ruff check --select F841,F541` 现场 0 条；两份接线守卫 22 passed。

**还剩**：F401（未用 import）**129 条** —— 这批**不能**按同一脚本走。现场样本里就有三种不同性质，判据是「谁通过这个**模块名**在引用它」，只能逐条查：

| 形态 | 例子（实测） | 处理方式 |
|---|---|---|
| 确实没人用 | `agent_runtime/acceptance.py:13` 的 `os`、`agent_runtime/plan_runner.py:14` 的 `time`、`agent_runtime/langsmith.py:17` 的 `datetime`/`timezone` | 删 |
| 疑似**再导出**（本模块不用，但可能有别的模块从本模块拿这个名字） | `agent_runtime/game_workflow.py:48` 的 `VALID_KINDS`、`:53` 的 `SINK_TOOL_HOOKS`。**这两条已实测**：`tests/test_workflow_profiles.py:20` 是从源头 `workflow_profiles` 直接导入，`SINK_TOOL_HOOKS` 的消费方（`agent.py:8611`、`agent_runtime/dev_eval.py:1170`）也都在定义处 `agent.py` 一侧 —— 所以它们**不是**再导出，可以删。但这是 129 条里的 2 条抽样，不是结论 | 按名字全仓查「`from <本模块> import <名字>`」有没有命中；有就保留并写 `__all__` 或注明是再导出，没有才删 |
| **电池 BIND 注入点** | `tests/test_log_view.py` 模块级 `import tools`（注释自己写着「电池要把被变异的 tools 塞进这个属性」） | 保留 —— §16.45 刚为它删过**局部**副本 |

清完这批再把 F401 放进门。规则集仍遵守**只增不减**：守卫的子集断言会拒绝任何人把 `--select` 缩回去。

### 16.47 第三批：F401 清 119 条、留 10 条带证据的豁免，门放宽到六条（2026-11-02）

§16.46 留下的 F401（未用 import）129 条是这条轴的最后一批。它不能照 F841 的脚本走，因为**「本文件没用到」不等于「没人用」**。删之前先把每条归类，三种形态分开处理：

| 形态 | 判据（查什么） | 实测例子 | 处理 |
|---|---|---|---|
| 真死导入 | 全仓没有下面两类命中 | `agent_runtime/acceptance.py` 的 `os`、`plan_runner.py` 的 `time`、`langsmith.py` 的 `datetime/timezone` | 删（共 119 条，`ruff --select F401 --fix`，96 个文件） |
| **穿过本模块的再导出** | 有人写 `from <本模块> import <名字>` | `game_workbench.py` 的 `scene_tree/runtime_events/set_scene_property`（`api.py:299`、`tests/test_agent_workflow.py:3`）、`vectorstore.py` 的 `CODE_COLLECTION_NAME`（`game_workbench.py:2610`） | 拆成独立语句 + `# noqa: F401`，注释写清消费方 |
| **走模块对象的属性取用** | 有人写 `<本模块>.<名字>` | `mcp_autoconnect.py` 的 `registry_fn_for`（`tools.py:988` 是代码不是注释）、`ALLOWED_LAUNCHERS`（`tests/test_mcp_registry.py:175` 断言两份白名单必须相等）、`render_diagnostic_svg`/`DEFAULT_DIAG_STAGES`/`PROVIDER_ADAPTERS`（`tests/test_mcp_autoconnect.py` 三处代码） | 同上 |
| **静态扫描的盲区** | 取用方拿到的是模块对象本身 | `api.py` 的 `engine_start`：`api_routes/engine.py:85` 写的是 `ctx.engine_start`，而 `ctx = sys.modules[__name__]` 就是 api | 必须留 —— 本仓 2026-11-02 刚为「api.py 少了这个导入」修过一次生产缺陷，删回去等于复发 |

**两处刻意做严的地方**：
1. **不整行豁免**。要留的名字在原语句里往往和真死名字同行（`from mcp_validation import (ALLOWED_LAUNCHERS, TRUSTED_SOURCE_DOMAINS, …)`），一行 `# noqa: F401` 会顺手把同行的真死导入也豁免掉。做法是把要留的名字拆成独立语句单独标，剩下的交给 `--fix`。
2. **注释命中不算消费方**。`mcp_registry.py:33` 提到 `mcp_autoconnect.ALLOWED_LAUNCHERS` 只是句注释，真正的取用是测试里的断言行 —— 判「谁在用」时把每条命中打开看过是代码还是注释，否则豁免理由会是我自己编的。

**这道门的真实含义**（避免误解）：仓库里本来就有 **134 行** `# noqa: F401`，所以把 F401 放进门不是「消灭豁免」，而是「**新增**的未用 import 会被抓，且每条豁免要带证据」。

**自己犯的错**：第一批豁免注释里我把 5 条「属性取用」写成了「再导出：`from X import …`」，与实际消费方形式不符；逐条打开消费行后改成准确措辞并带上行号。

**验证**：
- 六条规则 `ruff check --select F821,F811,F402,F541,F841,F401 .` → **All checks passed**；`compileall` 退出码 0；`config/tools/agent/game_workbench/mcp_autoconnect/vectorstore/api` 六个入口导入通过。
- `ruff --fix` 改动的 96 个文件，改动前/后逐个比字节，**行尾风格零翻转**（这个坑在本批第一次踩：`desktop.py` 被编辑器从 LF 改成 CRLF，已还原）。
- 全量 `unittest discover`：**Ran 5392 tests in 1264.436s — failures=1, skipped=14**；那唯一一条是 `test_frontend_bundle_fresh`（环境绑定，见下），**这批删除没有引入新的红**。
- 变异电池：`--no-live` **363/383 抓到、20 条本环境未验证、0 条活下来、1144 秒**，与基线逐条一致。
- 棘轮单独验：往 tracked 文件追加一条 `import zlib`（没人用）→ 守卫当场判红（断言里带着 `F401 [*] `zlib` imported but unused`），文件按字节还原。
- 门与守卫：`--select` 抬到六条后 `tests/test_ci_static_defect_gate.py` + `tests/test_ci_lint_gate.py` **22 passed**。

**顺带归因并修掉的那条红**：`test_the_bundle_is_not_older_than_the_sources` 比的是 `frontend/src/**` 与 `web/assets` 的最新 mtime —— 实测 src 03:46:45 vs `web/` 00:06:13，产物确实旧了 3 小时 40 分。这是当前环境状态而非仓库状态：`git ls-files web` 只有 3 个文件，构建产物不入库（`35f704ac`、`523d0ce7`），CI 绿是因为 `Build workbench frontend` 排在测试 lane 之前。跑 `npm run build`（10.19 秒，退出码 0）后复跑该文件 **7 tests OK**。次序上刻意等电池跑完才构建：电池会临时改写源码，此时构建会把被变异的内容烘进产物。


### 16.48 改动行覆盖率门：不盯全仓百分比，盯「这次改的行有没有人走过」（2026-11-02）

「工具躺在仓库里没人执行」这一族的第三件：`agent_runtime/code_coverage.py`（两趟跑法 + 三条 fail-closed）、`coverage>=7,<8`（`requirements.txt:48`）、`dev_testrun coverage:`（`test_run.py` 21 处引用）都在，但 `harness.yml` 里 `coverage` 出现 **0 次**。

**先量，再决定门长什么样**（这一步决定了后面所有选择）：
- 拿今天这批真实改动跑一遍：`git diff dc6246e~1..HEAD` 里生产 .py 有 **41 行新增/修改**；在一组相关测试上带 coverage 真跑（332.96 秒，203 passed / 40 subtests），得到**改动行覆盖率 95.1%**，未执行的两行是 `desktop.py:319/363`。
- 同一份报告里的**全仓数字是 15.4%**（19237/124712 条语句）。这两个数放一起就说明：全仓百分比当门是无效的 —— 它涨跌都回答不了「我改的那几行被走过吗」。我原本打算做的「基线不回退门」其实就是这个百分比门槛的变体，**当场放弃**。
- 口径换成三条：合计 ≥ **90%**；单文件改动 ≥5 行而**一行都没执行** → 直接红（合计会把这种形状藏起来）；改动的生产文件**不出现在报告里 → 红**（未知不许读成已覆盖）。
- 为什么不取 100%：今天量到的未执行行就是活例子 —— `agent_runtime/dev_server.py:140`（把 `except HTTPError as exc:` 的 `as exc` 去掉）与 `agent_runtime/head_check.py:194`（保留下来的校验器调用）。要求这种行必须被执行，会把人逼去写「只为覆盖而存在」的用例，而那正好污染变异电池（它靠「改坏实现有测试变红」判有没有牙）。这类改成 **warning**，照样以 `::warning` 注释露出来。

**范围口径的教训（我差点把量具当结论）**：第一遍我用自己随手挑的 10 个测试文件量出 **88.1%** → 门会把今天的批次判红。不是批次有问题，是**我的子集没带上 `test_dev_server.py` / `test_head_check.py` / `test_desktop_entry.py`**；把该带的带上，同一批改动就是 95.1%。所以门的口径必须是 **CI 自己那两条 lane 的并集**（两趟 `coverage run` + `coverage combine`），不能是任何人手挑的子集。

**门的形状**：`agent_runtime/coverage_eval.py`（纯函数 `parse_diff_added_lines` / `missing_lines_from_report` / `evaluate` + CLI），CI 里三条 lane 命令包成 `coverage run`、门那一步 combine→json→判定，红就退出码 1，warning/error 都走 `::` 注释（沿用 §16.36 那条不依赖日志域名的通道）。两个结构性配套：`actions/checkout` 必须 `fetch-depth: 0`（浅克隆取不到 base，门会 fail-closed 变恒红）；`run_golden.py` 归入「人工脚本」，理由是**结构性**的 —— 它导入期就写进程环境，进程内导入会把 unittest lane 的红从 30 放大到 146（`tests/test_eval_memory_isolation.py` 里那句「不许在这里 import run_golden」就是证据），它的行永远不可能被进程内用例覆盖。

**12 条变异、0 条活下来**，其中三条是「守卫自己被证伪」后才补的：
- 「把 `tests/` 的排除那行删掉」一开始**活下来**（`tests/...` 本来就不在生产允许清单里 → 等价变异）。补法：运行时把 `PRODUCTION_PREFIXES` 打上 `tests/` 再断言仍不判，把「排除」变成显式契约。
- 「把 fail-closed 那句 `"ok": False` 改成 True」**活下来**：退出码仍是 1，只看退出码的断言看不见那句谎。补成同时断言打印体 `ok=false`。
- 「把 pytest lane 的 `coverage run` 摘掉」**活下来两次**：第一次因为整份文件里别处还有 `coverage` 字样（改成按步骤找）；第二次因为**我自己给那一步写的注释里正好有「coverage run」这四个字**，字符串断言被注释糊过去了 —— 补成先剥 `#` 开头的行再看命令。**用字符串断言审 shell 步骤，必须先剥注释行**，这是本轮最便宜也最容易再犯的一条。

**成本实测**：同一组测试 plain 29 秒 → 带 coverage 34 秒（1.17 倍，这组子进程多，生产代码密集的会更高）；CI 侧 pytest lane 365 秒、全量 unittest 480 秒、sqlite lane 全程 22 分 21 秒 —— 把两 lane 包进 coverage 后离 60 分钟 job 超时仍有大余量，而且**没有为此再跑一遍测试**。

**验证**：`tests/test_coverage_eval.py` 首版 27 passed（修完 CLI 进程内验之后 34 passed）；`--self-check` 9 个合成判据全过；真仓库端到端（临时 git 仓库 + 合成报告）：整块未执行判红、补齐覆盖判绿、base 取不到 fail-closed；12 条变异 0 存活；两份接线守卫（lint 门 + 静态缺陷门）与邻门命令仍在。

**门上线第一次真跑，就把作者自己判红了**（run 41394706664，sqlite lane）：`::error 改动行覆盖率 87.3% 低于门槛 90.0%`，未执行的 35 行全在 `coverage_eval.py` 自己身上 —— `self_check()`、`main()` 的人话分支、fail-closed 的打印。根因不是"门太严"，是**我的验法把最要紧的断言放进了子进程**：`tests/test_coverage_eval.py` 里用 `subprocess` 跑 `--self-check` 与 CLI，子进程不被 trace，所以那些行在 CI 的覆盖率视野里等于不存在。

修的方式是照单干活，不是降门槛：把这些用例改成**进程内**调用（`cov.main([...])` + `contextlib.redirect_stdout` 断言打印体），顺带补了三个真留白 —— `classify` 落到最后一条 `not_tracked` 的路径、`normalize_key` 的空 root 与跨盘符分支、以及 `present` 与 `missing` 必须共用同一套归一化（原来 `main` 里那句 `split("rag-agent/")[-1]` 是个目录名耦合的土办法，抽出 `normalize_key`/`normalize_keys` 后，报告键是绝对路径也不会把文件误判成"没被测"）。另外 `if __name__ == "__main__"` 那一行标 `# pragma: no cover` —— 它结构上不可能被进程内用例执行，而 `evaluate` 明确减去 `excluded_lines`，所以排除是可见的、不是伪造覆盖。

改完实测：`coverage_eval.py` 被自家测试覆盖到 **100.0%**（0 行未执行），四份接线/红名单守卫 **74 passed**，六条静态规则干净。同时把注释升级成 `::warning file=<路径>,line=<行>::`，让"改而未执行"直接落在 diff 的那一行上 —— 这次那 35 行只给了一串行号，作者还得自己去数。

这条是本节全部立论的活证据：**门说的"这次改的行没人走过"，通常是真的没人走过**，包括写门的人自己。

**复跑结论（run 41398743596，两条 lane 全 success）**：`Changed-line coverage gate` 步骤 **success**，用时 7 秒。它留下两条 `::warning file=agent_runtime/coverage_eval.py,line=119/120::` —— 正是 Windows 跨盘符 `relpath` 抛 `ValueError` 那两行：它们在 CI（Linux）上永远不执行，在当前环境（Windows）才走得到。我**不**给它们加 `pragma: no cover`：留着这条 warning 才是实情（"平台专用分支在另一个平台上没被走过"），抹掉它等于让门少说话。这也验证了 `file=,line=` 格式的作用 —— 两条 warning 直接落在源码行上，不用数行号。

**成本重测（不再用外推）**：同一条 lane 包进 `coverage run` 前后 —— pytest lane **365s → 376s**、全量 unittest **480s → 481s**、整条 sqlite lane 22.4 分 → **20.9 分**（波动小于测试自身的抖动），加上线程/解析开销也不到 3%。我之前按 1.17 倍外推担心要重排 CI 结构，是多余的：**这两条 lane 的耗时大头本来就在子进程与 I/O，不在解释器执行**。

**零改动那条分支也被真实 run 走了一遍**（run 41401092750，只推文档的一次提交）：diff 里生产 .py 新增行为 0，门那一步按「无改动生产行」判 100% 放行，两条 lane 全 `success`。这条分支在单测里有用例，但它真正的意义是**门不会拦住不含代码的提交** —— 否则每次写文档都要先凑覆盖率。

### 16.49 天天挂在红名单旁边的两条弃用告警，今天变成门（2026-11-02）

每次 run 的 job 注解里都有这两句，已经连着好几天没人理：

- `warning`：`Node.js 20 is deprecated. The following actions target Node.js 20 but are being forced to run on Node.js 24: actions/checkout@v4, actions/setup-python@v5`
- `notice`：`The ubuntu-latest label will migrate to Ubuntu 26 beginning October 19, 2026`

「被强制跑到 node24」此刻还没炸，是因为 GitHub 在替我们兜着，而这个兜底**有截止日期**：真被 runner 拒绝那天，两条 lane 会一起变成「Set up job 就红」，红名单里只有一句环境噪声，看不出是我们自己没升版本。

**先量，不猜**：
- 每个大版本跑的 node 从动作自己的 `action.yml` 逐 tag 读（GitHub API）：`checkout v4=node20 / v5=node24`、`setup-python v5=node20 / v6=node24`、`setup-node v4=node20 / v5=node24`。所以「最低能用的大版本」是三条确定数字，不是印象。
- 这批 node24 动作要求的 runner 是 **v2.327.1**；托管 runner 实测 **2.338.2** —— 满足。
- `ubuntu-latest` 今天解析到什么镜像，去 completed run 的 `Set up job` 日志里读：run 41398743596 是 `Image: ubuntu-24.04`（`Included Software` 指向 `ubuntu24/20261025.353`）。也就是说**迁移还没落到我们头上**，所以钉成 `ubuntu-24.04` 不是换环境，是把已经量到的环境说出口；标签继续飘着，飘的那天行为变了没人知道原因（浏览器启动、用户命名空间沙箱、AppArmor 全在镜像里）。
- 升版本前把三个动作 v→v7 的 breaking 逐条对过：checkout v7 只挡 `pull_request_target`/`workflow_run` 的 fork 检出（我们只有 `push`/`pull_request`）；setup-node v6 把自动缓存限到 npm（本来就是 npm），v7 删掉的是那个用不上的 `NODE_AUTH_TOKEN` 占位导出；setup-python v7 删的 `pip-install` 输入我们没传。**没有一条命中我们**。

**落点**：`actions/checkout@v7` + `actions/setup-python@v7` + `actions/setup-node@v7`（取最新大版本而不是最低可用大版本 —— v5/v6 那条线更老，等着下一轮再升一次没意义），`runs-on: ubuntu-24.04`。

**守卫的形状比版本号更重要**（`tests/test_ci_runner_and_action_pins.py`，12 条）：升这三个动作的连带风险不是版本本身，而是改步骤时顺手吃掉输入，而每个输入正守着另一道门 ——
- `fetch-depth: 0` → 改动行覆盖率门（§16.48：浅克隆取不到 base，门会 fail-closed 变恒红）；
- `node-version: "24"` → npm ≥ 11.6 才认 `min-release-age`，本仓唯一的 npm 侧供应链防护；
- `cache` / `cache-dependency-path` → 掉了就每次重装，lane 时长直接变形。
再加一条 `uses:` 必须是 `vN` 标签（不许 `@main` 这种可变引用），以及邻门命令仍在。

**9 条变异 0 存活**，两条值得留档：
- 「只删 `- uses: actions/setup-node@v7` 这一行」被 **4 条断言**同时抓住 —— 掉下来的 `with:` 会并进上一个步骤，YAML 同键后者覆盖前者，于是 setup-python 的 `python-version/cache` 被 npm 那份输入悄悄替换。这正是 §16.44 付过一次学费的那个形状，这次是**按构造**抓住的，不靠运气。
- 「`checkout@main`」被两条抓住（可变引用 + 解析不出大版本）。
- **探针还抓住守卫自己的假阳性**：我在文档里先写了「精确补丁标签 `checkout@v7.0.1` 不会被误判」，实测 `1 failed` —— `_major` 只认 `^v(\d+)$`，于是**钉得比 `v7` 更死的那种写法被判定成违规**。已放开成 `vN` 与 `vN.M.P` 都解析得出大版本（docstring 里写清为什么），放开后 9 条变异仍 0 存活。假阴比假阳危险，但假阳性会把人推向「绕过守卫」，一样要当缺陷处理。

**刻意不做的两件事**：① 不按完整 commit SHA 钉动作。本仓没有 dependabot 配置，SHA 钉死会一路烂到某天突然不兼容，而 tag 钉版 + 这道门是当下能维持的组合；② 不抢先上 `ubuntu-26.04`。没量过的镜像不进 CI —— 要换就在一次专门的往返里换，让红名单只可能有一个原因。

**验证**：新守卫 12 passed（含把精确标签探针从判红改成放行之后）；把 `harness.yml` 整份读进断言的测试一共 8 份（lint 门、静态缺陷门、覆盖率门、红名单摘要、git log 取 base、npm 输入、windows 沙箱、本守卫）**154 passed**；9/9 变异杀死；CI 往返以本次推送的 run 为准，红了就整批回退（回退只动这四行，不牵连别处）。

### 16.50 门自己的日志里挖出三件事：一条假红、一条哑豁免、一条每次必产的告警（2026-11-02）

起因只是确认「零改动那条分支」走没走过 —— 把 run 41401092750 的门步骤日志整份拉下来看。分支确实走了（`改动行覆盖率 100.0%（门槛 90.0%）｜生产改动 0 行、被执行 0 行` → `通过`，两条 lane 全 success），但同一段日志里还有三行没被当成结论的东西：

**① `SyntaxWarning: invalid escape sequence '\S'`（`tests/test_launchers.py:56`）**
`coverage json` 解析源码时把解释器的警告打了出来。这正是 ruff 的 **W605**：文档字符串里写 `.venv\Scripts\python.exe`，`\S`/`\p` 不是合法转义。Python 3.12 只警告，往后就是 `SyntaxError`。全仓实测 **2 条**（同一行），改成 raw 文档字符串后清零，并把门从六条放宽到**七条**：`--select F821,F811,F402,F541,F841,F401,W605`。守卫仍是从 CI 里读规则集再当场真跑一次，所以「加了规则但仓库过不了」这种形状进不了主干。

**② `warning: Invalid # noqa directive on tests/test_ci_static_defect_gate.py:38`**
这条更难看，因为它是**一条哑豁免**：我在静态缺陷门守卫的注释里写了字面量 `` `# noqa: F401` `` 来解释豁免怎么写 —— ruff 会把注释里的这种字面量当成**本行**的豁免指令解析，格式不对就只留一句 warning。后果不是判错，而是「写 noqa 的人以为自己在豁免，其实什么都没豁免」。已把那句改写成正文描述（不出现井号紧跟 noqa 的形态），并在旁边写下这条禁忌。

**③ `CoverageWarning: Couldn't parse '.../tools.py:TOOLS'`（每次跑都产一条）**
`tests/test_tool_taxonomy.py:102` 用 `compile(源码切片, "tools.py:TOOLS", "exec")` 在不碰真 import 的前提下取 `TOOLS` 注册表 —— 名字是合成的，coverage 却把它记进数据文件，报告阶段真去 open 它。修法精确到只有一个目标：`coverage json` 加 `--omit "*:TOOLS"`（路径里带冒号的不可能是真文件）。本地对拍过加与不加的两份报告：**690 个文件、125116 条语句一字不差**，也就是说这条排除不吞任何真实测量。守卫 `test_report_step_omits_the_synthetic_filename` 不只看 CI 那一行，还回头读测试里真正用的那个 filename，两边必须对得上 —— 否则有人把它改名，omit 就悄悄失效而守卫仍绿。4 条变异（摘 `--omit`／改成对不上的模式／摘 `--ignore-errors`／改 filename）0 存活。

**顺手关掉一条当前环境恒红的假阳性**。`test_a_failing_inner_launcher_keeps_the_window...` 断言的是 `pause` 提示语的英文字面「Press any key」，而那行字由 cmd.exe 按控制台代码页印：中文 Windows 上是「按任意键继续. . .」，stdout 还是 cp936（用 utf-8 解码只剩乱码）。**先证明这不是我改出来的**：把 `HEAD` 那版文件写回去跑，同样 `1 failed, 8 passed, 1 warning`；换成我的版本是 `1 failed`（改完 `r"""` 后 warning 归零）→ 红的是断言，不是产品。修法是把断言换成它代指的**机制**：失败路径真会阻塞等人按键（`feed=False`：stdin 是一根保持打开、不写也不关的管道，脚本 5 秒内没退出即算「停住」），成功路径不会（`feed=True`：喂一个回车让它跑到 `exit /b`，退出码必须传出来）。两趟分工是因为被 kill 的那趟拿不到真实退出码。第一版我用了 `communicate(timeout=…)`，它**会先把 stdin 关掉**，`pause` 立刻走过去 —— 于是「停住」验不出来；这就是 `DEVNULL` 那一类坑的另一种形态。4 条变异 0 存活，其中 M2（把 `pause` 改成无条件）恰好由「成功不该拖住窗口」那条抓住，说明两条断言各管一边。

**电池自己的一个坑**（记下来防止误读结论）：多变异循环里必须以**进入前的干净文本**为底本，不能 `path.read_text()` —— 我这版写了后者，第一个变异把 `--omit` 摘掉后，后面两个变异的锚点就不存在了，输出里显示成「未施加」。它没造成假绿（未施加会被单列），但会把「4 条变异」悄悄报成「2/4 杀死」，读起来像是守卫没牙。

**同一段日志又挖出第四件，加上我自己造的两处误读**（复跑 run 41406783090 之后）：
- **测试把自己编的假红句子打进了 CI 的测试日志**。`Run full test suite` 步骤里出现过 `"改动行覆盖率 0.0% 低于门槛 90.0%"` —— 那不是门判红，是 `EndToEndRepoTests` 三条用例直接 `cov.main([...])` 而**没接 stdout**，合成夹具（假模块文件改了 5 行全未执行）的报告被原样打印。修法：加 `_main_json()` 收成载荷，既收音又顺手断言 `ok / changed_total / failures / percent`（断言反而变强了）。当前环境对拍：改前泄漏 2 份合成 JSON，改后 0 份。
- **第三次栽在「用字符串审 shell 步骤」上**：我验证 `--omit` 生效时 `grep -c "Couldn't parse"` 得到 **1**，差点报成「告警没消掉」。那 1 次命中的是**我自己写在那一步里的注释**（GitHub 会把整段 `run:` 脚本连注释一起回显）。换成不可能出现在注释里的签名 `No source for code` 才是 **0** —— 同一条教训在 §16.48 已经记过两次，这轮轮到 grep 命令自己犯。
- **当前环境全量的 7 条红是我自己配错环境**：那条 lane 我按「少写盘」的想法设了 `DOCMIND_TRACE=0`，而 CI 明写着 `DOCMIND_TRACE: "1"`。7 条全是 `agent_trace.recent(1)[0]` 越界。A/B 当场做完：同一批 7 条 `TRACE=0` → 7 failed、`TRACE=1` → 7 passed。**跑别人的口径之前先抄别人的 env**，否则报出来的红名单要人替你归因。
- 按 CI 口径的当前环境全量结论：**`Ran 5439 tests in 1313.769s`，除上面那 7 条配置性错误外 0 红**（skipped 17）。本轮新加的启动器用例在 Windows 上真跑通过 —— 那条路径 CI 上 `skipUnless(os.name == 'nt')` 跳过，只有当前环境验得到。

### 16.51 lane 死于 `[Errno 28] No space left on device`：往没有 GPU 的 runner 上搬 CUDA 才是根因（2026-11-02）

run 41411405586 的 sqlite lane 红了，红在 `Install dependencies`，报的是 `Installing collected packages` 解包时 `OSError: [Errno 28] No space left on device`；同一份 `requirements.txt` 在另一台 runner（上一轮 run 与本次重跑）上过了。**两条 lane 都在拿磁盘余量赌运气**，而红名单只会给你一句 errno 28，看不出根因。

**根因是依赖形状**：`requirements.txt:69` 的 `sentence-transformers` 会连带 PyPI 的 `torch`，而 linux 上那份 `torch` 依赖整套 `nvidia-cudnn-cu13 / cublas / cusolver / cusparse / cufft / nccl / nvshmem / triton`。按该步骤日志里逐条 MB 级下载加总：**3.27 GB**，步骤耗时 **2 分 12 秒**。GitHub 托管 runner 没有 GPU，所以这些字节永远是死重 —— 只挤磁盘、只拖时间，换不来任何被验证的行为。

**改法的关键是顺序**：先从 PyTorch 官方 CPU 索引装 `torch`，再装 `requirements.txt`。两个前提都核过而不是靠印象：
- 抓 `download.pytorch.org/whl/cpu/torch/` 的索引页，确认存在对得上 runner 的轮子 `torch-2.15.0+cpu-cp312-cp312-manylinux_2_28_x86_64.whl`（cp312 / x86_64，正是 `Image: ubuntu-24.04` + Python 3.12.15 那台）。
- **取那个轮子的 PEP 658 元数据把 `Requires-Dist` 逐条读出来**：只有 `filelock / typing-extensions / setuptools / sympy / networkx / jinja2 / fsspec`（外加三个 `extra ==` 可选件）—— **一条 nvidia/cuda/triton 都没有**。也就是说装它**结构上不可能**把 CUDA 那批带回来。
- PyPI 上 `sentence-transformers` 的约束是 `torch>=2.2`，PEP 440 下 `2.15.0+cpu` 满足它；第二步没有 `--upgrade`，pip 看见「已满足」就不回头换 PyPI 那份。**把两行调个顺序就等于没改** —— 所以顺序必须有断言。

**守卫**：`tests/test_ci_cpu_only_torch.py` 10 条 —— 顺序（CPU 行在前、requirements 在后）、索引只能是 `/whl/cpu`（混进 `/whl/cu` 判红）、退出码不被吞、不许挂到单条 lane、`requirements.txt` 里确实还有那个拖 torch 的包、邻门命令仍在。另有一条**夹具**证明「模块级导入」判据本身不是空的：我**没有**真去把 `retrieval.py` 的懒导入提到模块级做变异 —— 那会让当前环境没装的包进入导入链、收集阶段就 `ModuleNotFoundError`，是一次「为了错误的原因变红」的杀死，证明不了任何事。**5/5 变异杀死**，其中「两行调换顺序」只有顺序断言抓得到。

**同轮两次「测具自己骗人」**：① 多变异电池必须以进入前的干净文本为底本 —— 我第一版写了 `path.read_text()`，于是 P1 调换两行之后，P2 要删的锚点已经不在文件里，被记成「未施加」；没造成假绿，但把「5 条变异」报成了不足数。② 我用 `grep -c "Couldn't parse"` 验 `--omit` 生效，得到 **1**，差点报成「告警没消掉」—— 命中的是我自己写进步骤的注释（GitHub 连注释一起回显 `run:` 脚本）。换成注释里不可能出现的签名 `No source for code` 才是 **0**。**§16.48 立的「审 shell 步骤先剥注释行」这条，这轮轮到 grep 命令自己犯。**

**其余实测**：当前环境 10 份读 `harness.yml` 的守卫加上启动器用例合跑 **174 passed（245.88 秒）**，无跨文件干扰；三组变异电池 9/9（动作与 runner 标签）、4/4（启动器语义）、5/5（CPU 索引）全杀；被电池改过的五个文件（`harness.yml`、`retrieval.py`、`启动DocMind.bat`、`test_coverage_eval.py`、`test_tool_taxonomy.py`）跑完**全部与 HEAD 按字节一致**，无残留。

### 16.52 句柄那一族：SIM115 清零、把规则放进门，然后发现门有个看不见的盲区（2026-11-02）

上一节量到当前环境全量有 **181 条 ResourceWarning**（129 `unclosed file` / 49 `TemporaryDirectory` 靠回收 / 3 `subprocess still running`）。这一条先处理它的**静态对应物**：ruff `SIM115`（文件打开后没用上下文管理）。

**先量形状再动手**：`--select SIM115` 全仓 **90 处**，按区域分成 生产/根级 **23**（`game_workbench` 8、`tools.py` 4、`ci_status` 3、`api.py` 3、另 5 个单点）、`tools/` 脚本 **6**、`tests/` **61**（36 个文件）。顺序按「生产 → 工具脚本 → 测试」。拆法：能机械化的三种形状（`名 = open(...).read()`、`assertIn(..., open(...).read())`、整行的 `open(...).write(x)`）用一次性脚本改（每条规则要求唯一命中、改完逐文件 `compile()`），其余（多行、带分号并列、`NamedTemporaryFile`、以及**句柄本身就是被测对象**的锁）手改。

**留下的 3 处是带证据的豁免，不是漏网**：`game_workbench.engine_start` 的引擎日志句柄（子进程通过它写 stdout/stderr，关闭点在 `engine_stop`）、`file_locks` 的锁句柄、`test_temp_state` / `test_visual_acceptance_runtime` 里那两个**用来制造「目录被占用」**的 fd（with 一退出占用就没了，断言也不成立）。

**顺手抓到三个真缺陷**（机械替换之外）：
- `engine_stop` 的**早退分支**（进程自己已经退出）从来不摘 `_ENGINE_LOGS`，句柄要等 GC —— 正常停止分支才关。抽出 `_close_engine_log(root_abs)` 两处共用。
- `visual_acceptance.spawn_browser_in_job` 把 `stderr=_browser_stderr_target(argv)` 直接塞进 `Popen`，父进程那份句柄**从此没人关**（每起一次浏览器漏一个 fd）。改成先拿住、`Popen` 之后在 `finally` 立刻关 —— 子进程已经 dup 了自己那份。
- `game_workbench` 读记忆文件写成 `return open(path).read() if ... else ""`。

**把规则放进门之后，电池暴露了门自己的盲区**。我按老规矩做变异：M1 摘掉规则、M2 换成别的代码 —— 都被守卫抓住；M3「往被扫描路径里放一个真实的未关闭句柄」**活下来了**。追下去发现不是接线问题，是 **SIM115 的形状盲区**。用形状探针实测：

| 写法 | SIM115 |
|---|---|
| `text = open(p).read()` | ✅ 判 |
| `if "x" in open(p).read():` | ✅ 判 |
| `handle = open(p); handle.close()` | ✅ 判（**假阳性**：这类其实关得对） |
| `return open(p).read()` | ❌ **不判** |
| `return json.load(open(p))` | ❌ **不判** |

假阴性的方向最危险：把「SIM115 清零」当成「没有内联句柄」，而泄漏恰好躲在 `return` 里。**真的在仓库里找到 6 处**（去掉 `dist/`、`_archived_builds/` 里的第三方副本、以及 `webbrowser.open`/`opener().open` 这类非文件调用）—— 于是同一个批次里补了一道 **AST 守卫**：`tests/test_no_inline_open_in_return.py`，只扫活代码（根级 `.py` + `agent_runtime/` + `api_routes/` + `tools/` + `tests/`），要求「return 里被消费掉的 open」为 0。判据的边界写死在夹具里（`return open(...)` 直接把活句柄交出去的形状不算，它要求调用方写清关闭点；`webbrowser.open` 不算）。**3/3 变异杀死**（普通形状 / `json.load(open())` / `io.open` 绕道）。

**门现在八条规则**：`--select F821,F811,F402,F541,F841,F401,W605,SIM115`，守卫的 `REQUIRED_RULES` 同步抬到八条、并真跑一次（所以「规则往回缩」和「仓库过不了」都会当场红）。

**一次跨文件假红的归因（顺手记下方法）**：15 个文件合跑时 `test_handoff` 里一条用例红，单跑却绿。用 `git worktree add` 把 **HEAD 干净副本**开出来跑同一组合 —— `1 failed, 314 passed`，与工作树**一模一样**，结论：既有的测试隔离缺陷（全局 `CODE_ROOT` 被别的用例污染），不是本批次引入。**「单独绿、合跑红」先怀疑全局状态泄漏，再用 HEAD 副本在同一组合里复现，才算归因闭合。**

**当前环境全量复跑（CI 口径 `DOCMIND_TRACE=1`）**：`Ran 5454 tests in 924.623s — OK (skipped=14)`，**0 红**。ResourceWarning 三类合计 **181 → 76**：`unclosed file` **129 → 24**、`Implicitly cleaning up TemporaryDirectory` **49 → 49**、`subprocess still running` **3 → 3**。也就是说这一批只吃掉了句柄那一类的静态可判部分；后两类（运行期对象生命周期）原样留着，是下一批的目标。起手先做了一次归因尝试：开 `PYTHONTRACEMALLOC=20` 跑 `test_connector_routing` + `test_visual_acceptance_runtime`，3 条 `Implicitly cleaning up <TemporaryDirectory '…'>` 被直接点名 —— 创建点在**测试侧**的预览目录，而不是 `visual_acceptance.browser_session`（那条路的 `finally` 里本来就有 `_release_profile`）。**归因要先看对象名和创建栈，别按「哪个文件里出现过 TemporaryDirectory」猜。**

另一个必须记住的数：这次全量 924.6 秒，比上一轮 1451.2 秒快 36%。两轮都在同一环境中、测试数还多了 3 条（新守卫 `test_no_inline_open_in_return.py`）。原因没查：可能是缓存变热、也可能是那几次 CI 轮询与当前环境全量同时跑造成的负载差异。**别把「变快了」当成修复的功劳** —— 要报就报「本轮没测这一项」。

**改动行覆盖率门把这批改动判红了，而它是对的**（run 41430694766，head `e93c066`）：**70.4%（81 行生产改动、57 行被执行）**。点名的都是我这批 `with` 改造里**从没被用例走过的分支**：`engine_inspect` 的 Unity 分支（`ProjectVersion` / `.meta` guid）与 unreal 的 `.Build.cs` 依赖解析、`_close_engine_log` 的 except 分支、`api.py` 自动连接状态端点的三条读取路径；再加上 `game_workbench` 五个普通产品函数里的 13 行（`project_memory` / `asset_dependencies` / `create_placeholder` / `impact_analysis` / `_extract_symbols`）。处理方式是补用例，两处 manual 分类则改成**结构性**判断（`tools/mutation/mutate_*` 与 `tools/design_seed.py` 按定义手工跑、测试里不该有调用点）。复算：**100.0%（94/94）**；CI run 41440110928（head `96475fc`）两条 lane `success`、门 `通过`（本次增量 5/5）、八规则静态门 `success`、非 notice 注解 0 条。

**这一轮最值钱的方法教训：注解 ≠ 清单**。GitHub 对 `::warning` / `::error` / `::notice` **每类每步只留 10 条**，而门是**逐行**打注解的；超出的既不出现在注解里、也不回显到步骤日志（被平台吃成注解了）。我第一次按注解清，只拿到 15 行，而真实未执行是 24 行 —— **按注解清会永远差一截，而且看不出来**。正确量法是本地按 CI 同一套算法复算：两条 lane 各跑一遍 `coverage run` → `coverage combine` → `coverage json` → 用同一个 `coverage_eval` 对**批次前的基线提交**算一遍，拿到的才是完整清单。这条对任何「平台有配额的可视化产物」都成立：**配额内的样本不能当全集**。

**两处按真实行为写的用例**（不是按我的想象）：① `_extract_symbols` 的正则在 `public class Hero` 上只会抓到 `class`（关键字自己当了名字），夹具改用 `class Hero`，局限写进注释；② `impact_analysis` 先走向量分支，而当前环境装着真的 `.chroma` 代码库 —— 用 `sys.modules` 把 `vectorstore` 置空，测到的才是回退 grep 那条路（CI 没有 `.chroma`，走同一条）。另外两个环境事实：`engine_inspect` 会跳过任何路径段叫 `Temp` 的目录（默认临时目录的路径段就叫 `Temp`，夹具必须放仓库内 `.tmp`）；coverage 那条 unittest lane 在当前环境会因为 `test_frontend_bundle_fresh`（前端产物比源码旧）红，那是既有的当前环境专属红，要 `npm run build`，与代码无关。

**CI 往返结论（run 41414220773，head `0adbb33`，两条 lane 全 success、注解 0 条）**：
- 装到的是 `torch-2.15.0+cpu-cp312-cp312-manylinux_2_28_x86_64.whl`（**209.5 MB**），`Successfully installed` 里就是 `torch-2.15.0+cpu`。
- 整份 sqlite job 日志里 `nvidia_` 出现 **0 次**；第二步的 `Installing collected packages` 清单变成 `sqlite-vec, pypika, proxy_tools, flatbuffers, durationpy, bottle, zstandard, …` —— CUDA 那批**根本没进解析**，也没有任何 `Uninstalling torch` 之类的回换，说明「先 torch 后 requirements」这个顺序按设计生效。
- `Install dependencies` 步骤的 MB 级下载合计 **3.27 GB → 0.48 GB**（28 条）。改完最大的单件是 `transformers-5.22.1`（13.1 MB），也就是说没有同量级的死重留在树里了。
- 诚实交代边界：`errno 28` 这次没复现，而**同头提交重跑本来就绿**（run 41411405586 重跑后两条 lane success），所以这条改动消掉的是「每条 lane 拿磁盘余量赌运气」这个风险，不能报成「我把它从红修成绿」。

### 16.53 Plan 审批等待态：无人值守不等于跳过用户审批（2026-11-28）

子代理的写授权/工具审批以前只有 Observation 文本，Plan runner 只收 action/final/error，会把 `needs_confirmation` 当普通完成继续迭代，用户既看不到也答不了。现在 `Turn` 使用线程安全的审批队列：`delegate` 与 `orchestrate` 把子代理的非派发类审批上浮，顺序路径在 observation 后 yield 并立即停止后续工具，并行批次统一排空审批队列后同样停止；Plan `_run_turn` 收到首个事件即关闭生成器，不再消费后续动作。

Plan runner 收到首个 `needs_confirmation` 后持久化 `status/phase=waiting_approval` 与 `pending_confirmation`，停止迭代且线程退出不覆盖该状态；`is_active/status` 仍把等待审批视为占用会话，普通聊天继续 409。`POST /api/plan/decide` 只接受开发台显式 `approved`，批准或拒绝都清空 pending、把用户答复一次性注入下一轮 prompt 后恢复 running。Plan 面板显示审批问题、操作名与批准/拒绝入口；停止 Plan 仍走二次确认。

并发收口使用 `runner_id` 代际、状态文件锁内的 CAS 写回、与聊天共用的跨进程会话租约，以及大小写/长短 ID 无碰撞的组件编码。`status` 在远端仍持租约时不会把 running 误标为 interrupted；旧 runner 的 except/finally 不能覆盖 stopped，也不能摘除新 runner。

验证：`tests/test_plan_runner.py` 覆盖等待期间 iteration 不增长、批准/拒绝答复进入下一轮；`tests/test_plan_api.py` 覆盖 surface、显式决策与透传；`tests/test_subagent_needs_confirmation.py` 覆盖子代理事件上浮。`node verify_plan_ui.mjs` 14 项通过，包含等待态批准与拒绝两条真实点击路径。


