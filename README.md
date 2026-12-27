# Agent 工作台

> **面向工程代码的 Agent 运行时（Harness）** —— 把「能跑的 agent」补齐成**可观测、可编排、可回归**的工程系统。

[![CI](https://github.com/j77156057-art/agent-workbench/actions/workflows/harness.yml/badge.svg)](https://github.com/j77156057-art/agent-workbench/actions/workflows/harness.yml)
![Python](https://img.shields.io/badge/Python-%3E%3D3.11-3776AB?logo=python&logoColor=white)
![Node](https://img.shields.io/badge/Node-%3E%3D22-339933?logo=node.js&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/UI-Vue%203.5-42b883?logo=vuedotjs&logoColor=white)
![Offline](https://img.shields.io/badge/offline-zero--API--key-8b949e)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**▶ 免安装直接跑：[Releases · DocMind-20261227-ca82477-win64.zip](https://github.com/j77156057-art/agent-workbench/releases/tag/v1.1.0-beta.3)**（v1.1.0-beta.3 预发布）—— 解压双击 `DocMind.exe`。不需要 Python、不需要 API Key、不需要联网，默认本地 mock 模型就能跑通完整流程。

**▶ 60 秒演示** —— 在一个真实 Godot 工程上走完五步：提问 → 模型写出数值配置文件并给出可点开的产物卡 → 关系图展开类的继承与场景挂载 → 场景画布里改节点属性、写回 `.tscn` → 一键撤销还原。

<div align="center">
  <img src="docs/screenshots/demo-poster.png" alt="60 秒演示：提问、产物卡、关系图、场景画布与撤销还原" width="760" />
</div>

<sub>演示里的每一步都是真操作：写入的文件落在工程里，关系图来自真实的继承与挂载解析，场景属性真的写回 `.tscn`，撤销真的把它还原。
[看 MP4（1440×900，62 秒）](https://raw.githubusercontent.com/j77156057-art/agent-workbench/main/docs/screenshots/demo.mp4) · [仓库内文件](docs/screenshots/demo.mp4)</sub>

<div align="center">
  <img src="docs/screenshots/trace-ledger.png" alt="Trace 账本：逐回合的 token / 延迟 / 工具序列 / 结局，只记元数据" width="49%" />
  <img src="docs/screenshots/scene-canvas.png" alt="场景画布：Godot .tscn 的可视化与可编辑节点图" width="49%" />
</div>

<sub>左：Trace 账本 —— 逐回合 token / 延迟 / 工具序列 / 结局，**只记元数据，不落 prompt 与回答正文**。
右：场景画布 —— Godot `.tscn` 的可视化与可编辑节点图，父子边与实例化边分色，改动逐字节可撤销。</sub>

**▶ 在线展示站** —— 一页看完全部能力：六层架构、21 个面板、真实界面截图，以及一段 84 秒的产品走查录屏（项目概览 → 流式推理与过程时间线 → 配色与自备字体 → 右侧浮层 → 上下文记忆）。

<sub>[打开展示站](https://37kr9u7jhirnnrv8qde.traesite.cn) · [页面源码](landing-site/index.html) · [录屏文件（84 秒，1600×1000）](landing-site/assets/demo.mp4)</sub>

---

## 它是什么

「Agent 工作台」有两个身份，合起来才完整：

| | |
|---|---|
| **Harness（主体）** | 一个离线可跑的 Agent 运行时。成体系的工具注册表、HTTP 端点与后端测试之外，还有逐轮 trace 账本、能力租约、人工审批台账、区域治理、DAG 多代理编排、黄金题回归门 —— **可观测、可编排、可回归**。 |
| **工作台（落地）** | 面向游戏 / Mod 工程的本地工作台：代码问答、受控改写、场景画布、运行时时间线、引擎嵌入、GPU 协调、EDA 验收。 |

它不是运行时外面套的一层皮，而是 Harness 的**真实落地环境** —— 一个复杂、有副作用、会被改坏的真实工程。没有这样的环境，护栏都是纸面上的。

**零 API Key 即可运行**：默认 provider 就是本地 `mock`，装完依赖就能问答、能改代码、能跑验收。云端模型随时切换，界面里改完即生效，不用重启。

## 为什么需要它

Agent 接进真实工程时，栽的是同两个跟头：

**一、幻觉。** AI 凭印象说"伤害计算在 `player.py`"，而这个文件根本不存在。工程化的解法不是"请模型更小心"，而是**让每条结论都带可核对的证据**：文件行号、代码块哈希、检索命中数、工具返回原文。

**二、失控。** 改完不知道改了什么、烧了多少 token、下次会不会再犯。解法是把 Agent 拆成六层，每层都有**能被测出来的**护栏，而不是写在提示词里的祈祷。

<div align="center">
  <img src="docs/architecture.svg" alt="Agent 工作台 · 六层架构" width="86%" />
</div>

| 层 | 职责 | 关键实现 |
|---|---|---|
| **E 执行循环** | ReAct + 反思重试、原生 function-calling、plan 模式、风险分档的子代理委派、并行只读批次、DAG 多代理编排与失败重规划 | `agent.py` · `agent_runtime/delegation.py` · `orchestrator.py` |
| **T 工具注册** | 声明式工具注册表；参数校验、域名白名单、**受控写**（先读后写 + 体积上限 + 语法校验 + 人工确认） | `tools.py` · `agent_runtime/tool_domains.py` |
| **C 上下文管理** | prompt token 预算、观察截断、轨迹裁剪（保 system 与当前问题）、历史滚动摘要 | `agent.py::_fit_budget` |
| **S 状态存储** | 逐轮 trace 账本（**只记元数据不记正文**）、会话隔离与持久化；SQLite WAL 外部 Run 状态机记录事件游标、检查点、工具副作用认领与 outbox，支持多实例并发和续跑代际 | `agent_trace.py` · `sessions.py` · `agent_runtime/run_store.py` |
| **L 生命周期钩子** | 钩子 / 技能热插拔、人工审批门、按 provider 计价的成本熔断；工具策略经统一网关决策，工具内路径 / DNS / 重定向 / 幂等硬检查继续作为纵深防御 | `hooks.py` · `skills.py` · `pricing.py` · `agent_runtime/policy_gateway.py` |
| **V 评估接口** | 黄金题规则打分 + 可选 LLM-judge + **baseline 回归门**；统一 `eval-v1` 协议分离规则与模型评审，评审故障为“无法判定”，规则失败不可被翻案 | `agent_eval.py` · `run_golden.py` · `agent_runtime/eval_protocol.py` · `golden/` |

### Harness 控制面与执行体

- **一个策略判定权威**：`PolicyContext` / `ToolCall` / `PolicyDecision` 覆盖顺序、并行、程序化调用（PTC）与写确认；参数哈希和策略包哈希统一计算。白名单、联网、租约、阶段、预算和截止时间都在网关判定，真实路径越界、DNS 解析、重定向、命令黑名单和工具幂等账本不被删除。顶层聊天不再用正则猜写意图；委派层的任何变异工具都只认 `ToolSpec` 白名单与父级能力租约，EXEC/ADMIN 也不例外。顶层父 Agent 只按子代理实际白名单派生租约，子代理不能自行扩权。
- **一个外部 Run 账本**：`turn_id` 复用为 `run_id`，SSE 帧契约不变。事件按单调 `seq` 追加，写事务使用 `BEGIN IMMEDIATE`；检查点内容寻址去重，dispatch claim 防止重复副作用，模糊副作用进入 `unknown` 且不能自动完成。`turn.started` / `turn.finalized` 组成续跑代际，原子结算避免旧待确认写终结新回合。
- **四类执行体接入同一状态模型**：Plan 支持中断后原地恢复；DAG 已完成节点不重跑；工作流保留原事件序号并投影到 RunStore；后台 Job 重启后只恢复元数据，不复活操作系统进程。迁移期旧 JSON / journal 仍承担专用恢复，RunStore 同时记录统一事件。
- **统一评估数据面**：`POST /api/evals` 创建黄金题或工作流评估，`GET /api/evals`、`/api/evals/{id}` 与事件游标读取结果；服务端绑定当前项目和真实策略包 / 工具注册表哈希。`baseline_ref` 按项目、数据集和 case 解析基线，通过→失败或阈值不足都参与最终裁决；基线缺失/跨项目为无法判定。AI 运行台“评估”页展示规则、模型评审与基线回归状态。
- **PTC 延后写确认**：登记时冻结项目、会话、Run、代码根、试做区、记忆作用域、读证明、journal turn，以及来源 Agent 的租约、白名单、`ToolSpec`、工具实现与 dispatch generation；确认时按这份来源授权快照恢复执行作用域并复核策略，不回退到新建缓存 Agent 的当前权限。pending → in-flight → outcome 在同一锁内交接，多个 pending 按 Run 聚合，全部解决后才原子结算；`EDIT_CONFIRM=1` 时拒绝桥接确认，避免内层暂存被误记成功。

三条设计取向贯穿全部实现：

1. **护栏复用** —— 原生 function-calling 与并行批次都不新开执行路径，直接走既有护栏。避免"两套语义"。
2. **有界** —— 轨迹、观察、历史、批次全部截断或摘要，不让上下文与提示词爆炸。
3. **不越权** —— 编排器只改未执行的任务；写工具绝不并发；钩子异常一律吞掉。

## 界面

问答页与代码工作台是**同一套 Web UI 的两种模式**，桌面端只是把它装进原生窗口。2026-12 起默认使用 **知源白 · DocMind**（内部键 `harness`）：雾青画布、纯白卡片、松石绿主操作色、琥珀证据色，默认不使用玻璃材质。

| 维度 | 当前取值 |
|---|---|
| **默认皮肤** | 知源白 · DocMind（`harness`） |
| **可切换皮肤** | 锌白细线 · 石墨夜航 · 素纸朱红 · 深色·深蓝 · Seeds（可换种子重掷） · 暖白·砖橙 · 深墨·砖橙 |
| **工作台配色** | 浅色 · 观测舱 · 墨屿纸感 · 墨屿夜航 |
| **统一导航** | 顶部只留产品级模式「AI 问答 / 代码工作台」；会话、知识库、出处、轨迹与洞察都围绕**当前对话**展开 |

- **统一外壳**：全局顶栏负责模式、平台助手、子 Agent、记忆与新对话；右侧「会话与知识」栏承载项目知识库、工作区会话（搜索/分叉/删除）、模型与设置。主区在标题栏下一排六个页签：**对话 / 出处 / 轨迹 / 知识库 / 上下文 / 编队**，窄屏时页签换行、顶栏图标保持可点。
- **对话内运行洞察**：上下文页按当前对话展示轮次、正文、轨迹事件、工具统计与模型窗口占用；编队页只列本会话的主控与子 Agent，单主控用紧凑摘要而不是空网络。历史账本与项目归档必须显式切换「历史账本」，不会混进当前对话指标。
- **逐轮上下文用量**：生成中实时刷新，成功收尾后为每轮保存白名单数值快照（不含提示词/正文），重开上下文页显示「已保存用量」；旧会话没有快照时仍诚实显示等待态，不估算、不借用其它对话的账。
- **执行轨迹可折叠筛选**：默认只展开最近一轮，旧轮折叠为两行问题摘要；可按「仅失败 / 仅工具」筛选，失败按结构化成败判定而不是日志里有没有「失败」二字。示例/模拟账本与真实模型在独立入口 `/trace` 中可按来源、结果和关键字筛选分页，默认只计真实模型。
- **出处可核对**：回答正文里的「文件路径:行号」与产出文件按轮列出，只用真实存在的路径；空态会说明检查了几轮，并区分「工具读过」与「回答引用」。

面板按用途分四组：

| 分组 | 面板 | 解决什么 |
|---|---|---|
| **理解代码** | AI 助手 · 代码地图 · 关系图 · Unity 图 · 流程图 · 改动总览 · 分区图 | 符号级检索、继承与引用关系、每轮问答的决策链路、未提交改动、区域依赖 DAG |
| **改动与验收** | 选区 AI · 场景画布 · 运行时时间线 · EDA 多模态验收 · 实时对话 | 选中即解释 / 改写；`.tscn` 可视化可编辑；游戏运行事件时间轴；Vivado / KLayout 报告的三态验收；画面 + 语音直送本地实时模型 |
| **工程设施** | 任务与生成 · GPU 监控 · 运行与引擎 · AI 运行台 · 素材中心 | 任务分支与 ComfyUI 出图、显存租约与排队、引擎启停与嵌入、对话 / 操作记录 / 技能 / 统一评估、素材库与生成 |
| **工作台底座** | 工作概览 · 文件树 / 编辑器 · 统一设置页 · 模型设置 | 只显示继续工作、项目工具与“询问 AI”；CodeMirror 多标签编辑、模型 / MCP / Agent 策略 / 语音模型的统一配置 |

几个值得单说的：

- **关系图**用**左→右分层继承树**而不是力导向。真实项目实测 1485 节点 / 1245 继承边 —— 力导向画这个规模只会得到一团毛球；分层树让继承关系一眼可读，代价是大扇出要折叠成「N 个子类」卡（点开才展开），搜索只看相关子树。
- **产物卡**：模型写下的文件、截到的图**直接摆在回答下面** —— 图片给缩略图，文件给可点的名字。不用再去路径里搜"它到底生成了什么"。
- **推理轨迹按段夹在发言中**：AI 的**解说文字平铺常显**（像正文段落）；说完一段、跑完一批工具，紧跟一行**灰色活动摘要**（「✎ 编辑 N 个文件 · 检索 N 次 · 思考 N 次」），然后接着下一段发言 —— 不是把整轮推理铺完再收一个总摘要。**单步技术明细（工具调用 / 返回结果）默认收起**，点某一段的摘要只展开**这一段**的明细，可逐条看全文与耗时。解说、分段与摘要**刷新后不丢** —— 每轮轨迹以 `turn_id` 落一份不截断的旁路文件，重开页面照样从磁盘读回来，不再出现"一刷新推理过程全没了"。模型的**原生思考流（`reasoning_content`）作为「✦ 深度思考」块摊进单步明细**：碎片流在后端合并成整块按 `turn_id` 落盘，前端用左侧强调条 + 主色单独呈现，只剥真代码转储、尽量保留连贯思路，点开摘要即可读到。
- **查看改动 diff**：写文件类工具（`apply_edit` / `create_file` / `dev_apply_edits`）随观察带上结构化的 before/after，工具行出现「查看改动 · N 个文件」胶囊，点开是行级统一 diff。这份 diff **模型侧看不到**（对 agent 决策与黄金题评分中性），超大文件只退化为简短 unified diff，同样落进旁路轨迹**刷新后可再看**。
- **场景画布**：Godot `.tscn` 的节点图，父子边与实例化边分色，属性与位置可直接改写，**全部可撤销且撤销能逐字节还原文件**。
- **实时对话**：摄像头 / 屏幕共享的画面与语音经 WebSocket 送入本地实时多模态模型。
- **任务面板**：范围校验、存快照、回滚快照、影响面分析四个动作都在任务面板里 —— 先圈定这个任务允许碰哪些路径，越界当场拦下；回滚把文件**按字节**恢复到快照时的内容（快照之后新建的文件会被删掉；2026-11-01 前这里是按文本存的，非 UTF-8 文件会在「存快照 → 回滚」一趟里被替换字符永久改坏，而且回滚照样报 `ok: True` —— 现在快照存 `content_b64` + `sha256`，写完比对指纹，对不上就报失败）；任务分支按 `docmind/<任务名>` 开 git 分支，工作区有未提交修改时拒绝切换。
- **三档回滚，粒度不同**：**回合级**（`dev_undo_turn`）—— 每一次项目内写入都自动留下改前**与改后**内容（写盘漏斗 + append-only 账本 + 内容寻址 blob；2026-11-01 起连改后内容一起存，文件被账本之外的手段删掉时仍可按指纹取回那份最新内容），**不需要先 commit，也不需要人先点「存快照」**；默认干跑，`apply: true` 才落盘；这一回合之后又被改过的文件会被跳过并如实报冲突（绝不覆盖别人的改动）；同一回合拒绝退第二次；账本按 200 回合 / 7 天保留（blob 同区间截断，代价是磁盘最坏翻倍，由内容寻址去重压住）。**任务级** —— 上面任务面板的快照/回滚，按任务声明的文件恢复。**变更集级**（`dev_rollback_changeset`）—— 对各分区的独立 git 仓库 `git revert` 生成反向提交，不改写历史、任一分区失败就不算完成。另有单文件恢复到指定提交（表现为一次普通未提交修改，因此可以再被回滚）。
- **上下文记忆**：对话输入框「更多」菜单里的「记忆」打开右侧抽屉，按 L0 宪法 / L1 画像 / L2 共享记忆 / L3 任务书 / L4 会话钩子 / 历史摘要展示下一回合实际注入的内容；宪法、画像、任务书、钩子可直接改，候选可采纳 / 晋升，关联边可增删，索引可重建。
- **语音模型**：STT / TTS / 实时 Omni 的地址、模型与音色在设置页里改并落盘，**不必改 `.env` 再重启**。
- **Plan 长跑**：对话输入框「更多」菜单里的「长跑」打开 Plan 面板 —— 填目标与复盘间隔，模型在后台连续执行任务书，**全部划掉之前不会停**；划掉后按间隔定期复盘（审查过全部改动？真实测试跑完？确定没有遗漏？还有什么可改进？）。每轮动作与模型主动记录的取舍进「决策账本」供事后审查。遇到真实审批门时，子代理的 `needs_confirmation` 会上浮，Plan 持久化为 `waiting_approval` 并停迭代；面板可批准或拒绝，答复会注入下一轮继续执行。**只有用户能停**：关闭面板不停、模型也没有停止工具；Plan 运行或等待审批期间普通发消息返回 409。
- **界面只留工作入口**：概览不再展示文件数、语义覆盖率、上手清单和空最近文件；输入框不再重复模型 / 上下文状态或快捷问题；正常资源状态不常驻，只有降级时自动提示，也可从「更多 → 系统资源」主动查看。对话记录与 AI 运行台都从「更多」进入，右边缘不再保留永久对话把手。

## 能力

### Agent 工具全景：按 domain 声明式分组

分类是**声明式**的（`agent_runtime/tool_domains.py`），不按名字猜 —— 新增工具不声明会红。完整清单用 `tool_catalog` 工具现查。

| domain | 覆盖 |
|---|---|
| `files` | 项目内文件读写、按内容 / 符号 / glob 检索、引用点定位、原子批量改写、白名单目录外的读写删 |
| `verify` | 跑测试、CI 结论、契约校验、依赖对账、索引重建、变更集回滚、**回合级撤销**、审批状态查询 |
| `frontend` | 起 dev server、真实浏览器里点 / 填 / 读、桌面截屏与操作、视觉定位 + 视觉点击、Vue 组件级与应用级验收 |
| `preview_adapter` | 为新文件类型设计声明式预览适配器：草稿 → 审批激活 → 受控刷新 → 回滚 → fixture 测试 |
| `mcp` | 连接器配置与探活、调用、官方 Registry 检索、从自然语言需求发现候选、能力审批、隔离安装与审计 |
| `plan` | 计划、区域提议与落地、分区读写校验、工作流启动、通道、交接、定价、重构；会话定时器（`timer_set` / `timer_list` / `timer_cancel`）与 Plan 决策记账（`plan_decision`） |
| `task` | 缺陷登记与更新、技能创建与审批、资产登记与素材目录 |
| `git` | diff、log、单区提交、全部提交并记变更集 |
| `data` | 数据文件识别与生成、DOCX / PDF / PPTX / XLSX 产物、数值计算、视频提示词 |
| `jobs` | 跑命令、跑 Python（受限子进程）、查看与取消后台任务 |
| `web` | 搜索、抓正文、批量研究、字幕、翻译、天气、内置浏览器（只许公网） |
| `knowledge` | 检索已上传资料、记忆存取、召回经验 |
| `game` | 引擎启停与热重载、引擎截图、数值模拟、影响面、发布前检查、任务登记 |
| `eda` | 真跑 Vivado / KLayout / 仿真并解析输出、在线报告 → 结构化事实 → 三态验收结论 |
| `net` | 受白名单约束的 HTTP 请求（防 SSRF） |
| `catalog` | 按大类查工具清单与用法 |

### 长期记忆：分层、可召回、可审计

在设置页开启「分层记忆 v2」后启用；关闭时回到旧的逐字记忆，提示词与行为不变。记忆**以文件为准、SQLite 只做可重建索引**，所以索引坏了不会丢事实，旧库也能按原项目隔离迁移（不会灌进 global）。

| 层 | 存什么 | 机制 |
|---|---|---|
| **L0 宪法** | 模型不可改的工作原则；用户可编辑 | 每轮常驻、600 字上限；版本 / 哈希 / 条款闸门三重校验，关键条款绑定真实代码门 |
| **L1 画像** | 用户明确说过的称呼、语言、时区、所在地、备注；系统学到的使用习惯 | 文件为准（`profile/declared.md`）；画像与习惯分存，不推断未声明属性；可一键清空习惯 |
| **L2 共享记忆** | 跨项目可复用的事实与经验 | 晋升门：通过回执 + 采纳/4–5 星 + 泛化；未晋升的项目候选按需检索；新证据可把过时候选标为 `superseded`；共享条目带 `superseded_by/valid_until`，新候选晋升后才生效 |
| **L3 任务书** | 长任务的 todo / doing / done 看板 | 从计划或连续动作自动草拟；**完成只认测试/验收/合并回执**，跨窗口可见，不把"做完了"当证据 |
| **L4 会话钩子** | 本窗口关键约定、易错点、下一步 | 压缩后仍保留；错误按签名跨会话累计；80 条上限，超限先淘汰未 pin 的旧条目 |
| **L5 归档** | 被压缩的早期回合与旧记忆 | 只增不删；UI 可回灌完整逐轮，压缩只影响喂模型的工作窗口 |

召回与固化：

- **混合召回**：关键词 + bge-m3 语义向量（1024 维）+ 重要度 / 置信度 / 时效加权；再按关联边做 1–2 跳 Personalized PageRank。嵌入后端不可用时自动退回关键词，不影响问答。
- **每轮异步固化**：单 worker 抽取可复用事实/经验，跳过寒暄、空摘要和明确未验证的回合；候选先留在项目层，不自动晋升。deepseek-v4.1-flash 实测固化成本约 **¥0.001/轮**（随模型与输入变化）。
- **可审计**：测试 / 验收 / 合并 / 评审回执不可变；`test/pass` 回执**只认 `run_command` 的 `[exit code 0]`**（不走"输出里有没有失败字样"那套判据 —— 它认不出 pytest 失败，一次没跑起来的测试也能骗过凭证）；对话下方 5 星反馈会采纳/晋升（4–5 星）或冻结（1–2 星）；跨会话错误账本与 L4 注入都受字符预算限制。
- **失败判据走结构**：`run_command` 的成败按**退出码 + 命令族**判定，不看"输出里有没有失败字样"。原先那套判据只认一串中文工具错误文案，`[exit code 1] FAILED tests/...` 被当成成功 —— 真跑失败的命令既不写 L4「易错」钩子、也不计入重试配额、更不触发 3 次熔断，模型还收到"这一步成功了"。非零但**答案就是它**的那族命令继续放行（`grep`/`diff`/`test`/`which`/`pgrep` 等的 1 号码；≥2 仍是失败），所以这个洞不是靠"往失败词表里加 FAILED"补的。
- **评测流量隔离**：黄金题（`run_golden.py`）的记忆**写入**默认改投独立的 `eval-golden` scope（v1 旧库与 v2 分层记忆两条写入路径都管），读仍按被问项目 —— 改读等于改提示词，基线就不可比了。理由很具体：实测真实项目 56 个记忆会话里 55 个是评测跑出来的，v1 库 136 条 episode 有 54 条标题逐字命中题库，而晋升门只认真实回合的回执。`--memory-write-project ""` 可退回旧行为做记忆回归。
- **面板可改**：右侧「上下文记忆」按层展示实际注入内容，支持编辑宪法/画像/钩子/任务书、采纳/晋升候选、增删关联边、重建索引；「项目长期记忆」层可逐条失效/删除（归属守卫，跨 agent 拒删）；「上一回合」还能看到实际注入快照。
- **注入预算**：L0 宪法 600 / L1 画像 500 字符是**固定**的（换大模型也不会写得更长，且没有"这轮先不注入"的退路）；L2 共享 800、L3 任务书 400、L4 钩子 600 是**下限**，整池按 `prompt 预算 × 2%` 长一道天花板（上限 3200/1200/2400），所以 8k 本地模型上逐字等于今天的值、百万窗口上也最多 6488 字符，不会随窗口失控。比例可用 `DOCMIND_MEMORY_INJECT_RATIO` 调。
- **压缩的实际生效范围**：触发线 = 本模型 prompt 预算 × 0.8（`COMPACT_TRIGGER_RATIO`），另有 200 轮硬上限（`DOCMIND_SESSION_MAX_TURNS`）与 7000 token 兜底（`DOCMIND_COMPACT_TRIGGER_TOKENS`）。实测 923 个会话文件里只有 3 份 summary，且全部来自探针/验证夹具，最长真实会话 10 轮 —— **在大窗口模型上压缩事实上从不触发**，它真正服务的是小窗口本地模型（走 7000 兜底那条路）。刻意不加绝对 token 上限：那会在大窗口上引入没人验证过的截断行为，而「不触发」目前是事实，不是配置错误。
- **失效与维护**：共享条目可手动标记失效（旧条目保留审计、退出召回）；`python -m agent_runtime.memory maintain` 默认 dry-run，显式 `--apply` 才做候选去重、共享去重（跳过 pin）和失效归档（先复制到 `archive/memory/`），再重建索引。底部「健康」面板展示共享/候选/重复/缺向量/待归档/上下文预算与近 7 天固化，并提供预览/执行维护。
- **学习环漏斗**：健康面板一行给出七级计数，并**逐级标明量纲** —— 真实回合 → 改了文件 → 跑过测试 → 拿到回执数「回合」，被采纳 → 晋升共享数「条目」，共享层回注数「有过注入的会话」（注入事件与会话数并列显示，63 次事件可能只来自 21 个会话）。单位或作用域不同的相邻级之间**不判断点**，面板用「⇢ 单位 回合→条目」标出交接处；断点只会是「断在「A → B」（单位：X）」（同量纲）或「交接处停在「A（回合）→ B（条目）」」（跨量纲）。某一级判据字段整体缺失时标「无判据」，不当断点 —— 量具判不了不等于流量断了。最后一级只统计 L2 共享层回到提示词，L3/L4 不在这条计量里。

### 视觉与视频理解：从“能看到”到“按证据验收”

- **界面语义验收**：记忆健康面板用真实浏览器核对项目名、项目 ID、页签、条目数量与共享状态，并把 DOM/API 证据、截图哈希和运行时诊断一起留档；缺证据、文本截断或元素不可见一律判 `inconclusive`（无法确认），不把“页面打开了”当通过。
- **记忆任务效用**：面板按当前任务给出“当前有用 / 以后有用 / 需要验证 / 不建议注入”等建议；项目串用、已失效和敏感内容硬抑制。规则评分与校准裁判分离，裁判样本不足或一致率/覆盖率低于 0.8 时不能覆盖硬抑制之外的结论。
- **视频时间轴**：`POST /api/vision/video` 全片探测场景切换，优先保留关键帧；逐帧产出状态、事件、置信度和可见证据，再检查首尾覆盖、顺序和最大间隔。用户上传的 SRT/VTT/JSON 字幕或带时间戳转写按关键帧时间戳对齐，转写文本只作为不可信观察。
- **事件标注评测**：视频端点可接收 `video-events-v1` JSON 标注，按时间容差和顺序做一对一匹配，输出精确率、召回率、F1、漏报、误报、禁止事件和低置信度事件；必选事件指标与可选事件分开，匹配优先保证必选事件。标注时间戳必须严格递增，无可用时间线时返回 `inconclusive`（无法确认）。仓库内 `tests/fixtures/video-events/` 提供合成种子标注文件，以及 `real_workbench/` 真实工作台录屏数据集（明确标为 `model_assisted`，不是人工标注集）包含三个不重叠片段：聊天到图打开、Web试玩预览与图恢复、稳定图负样本，覆盖事件定位、顺序与误报抑制；清单记录源媒体哈希和源区间，可用 `--lint-only` 质检。
- **标注审核与金标准门**：标注可带 `review_status`、`reviewer_id`、带时区的 `reviewed_at`、`review_notes` 和 `reviewed_content_sha256`。审核通过必须提供审核者、时间和内容哈希；哈希由规范化标注语义计算，审核后改动标题、事件、时长或媒体哈希都会使审核失效，质检报 `annotation_review_stale`。只有 `human` 或 `model_assisted` 来源且审核仍有效时才派生 `gold_eligible=true`，`synthetic`/`unspecified` 即使标记审核通过也不能晋级。质检与基准报告展示金标准用例数，并区分 `evaluated_cases`（已评估）与 `dataset_cases`（数据集总量），fail-fast 部分运行不会标记为全量金标准；历史摘要保留已评估/总量与报告的金标准计数，但明确标记 `verified=false`，不把历史记录本身当作金标准证据；普通 `--save-baseline` 保持兼容，`--save-gold-baseline` 和 `--gold-baseline` 额外要求全部用例通过有效人工审核，并在加载时把每个用例的媒体哈希、标注内容哈希和审核摘要绑定回当前数据集，单改基线文件里的哈希不能伪造金标准。当前 `real_workbench/` 三个模型辅助片段均未人工审核，金标准数为 0/3。本地审核入口：`python -m agent_runtime.video_annotation_review --dataset <目录> list` 只读列出状态；`... packet --output <新目录> --max-frames-per-case 24` 生成离线审核证据包（按 FFmpeg PTS 选事件前后边界帧、联系表、静态 HTML 与 JSON，不调用视觉模型；单帧降采样至 640×360，媒体副本上限 2GB，PTS 解析上限 20 万帧/300 秒，输出目录必须不存在且无覆盖发布）；`... approve --case <用例ID> --reviewer <审核者> --notes <说明> --reviewed-at <带时区ISO时间>` 批准，`reject` 驳回。命令自动计算内容哈希、在数据集锁内重载并原子写回标注，默认追加 `<数据集>/annotation-reviews.jsonl` 账本且拒绝覆盖数据集文件；账本采用 v2 的 prepared/committed/aborted 三阶段记录，prepared 保存原始标注备份，下次审核可按当前哈希恢复提交、中止或还原丢失标注；追加前预检 50MB 总容量，残缺尾行会被安全截断，v1 已闭合记录兼容、未闭合 prepared 明确拒绝。审核者标识由本地命令声明，不替代身份认证，金标准门验证的是审核记录、内容绑定与流程一致性，而不是证明操作者身份。
- **多审核员一致性与仲裁**：`submit --case <用例ID> --reviewer <审核者> --input <审核JSON>` 将独立审核写入 `<数据集>/independent-reviews/`，同一审核者对同一数据集版本、媒体与标注内容只能投一票，互不覆盖。审核 JSON 使用 `video-independent-review-v1`，必须逐项给出 `confirm`/`correct`/`reject`，修正事件带 `timestamp_s`，并可投票保留原禁止事件。`agreement --case <用例ID> --min-reviewers 2 --min-agreement 0.8` 输出每个事件的确认/修正/驳回票数、接受率与 Wilson 95% 区间、Fleiss κ、两两一致率、时间中位数与绝对偏差，以及禁止事件去留；汇总同时给出 macro Fleiss κ（逐事件 κ 宏平均）和 pooled Fleiss κ（按合并边际类别计算）。阈值必须大于 0.5，平票或未达门槛判冲突。`adjudicate` 默认只生成候选，`--apply` 在同一数据集锁内重新核对后按多数结果修正时间或删除被多数拒绝的事件，保留原始事件元数据，并以 `reviewer_id=adjudication` 写回金标准；`synthetic`/`unspecified` 永远不会成为金标准。可用 `round-create --case <用例ID> --reviewers <审核者1,审核者2> --min-reviewers 2 --min-agreement 0.8` 创建指派轮次，`round-list`/`round-close` 管理轮次；`submit`、`agreement`、`adjudicate` 加 `--round <轮次ID>` 后只统计该轮指派审核者，轮次门槛只能提高不能降低，关闭轮次后禁止新票但保留既有核算；不带 `--round` 的旧 ad-hoc 流程保持兼容。`reliability --case <用例ID> [--round <轮次ID>]` 只读统计每位审核者与当前仲裁标注的混淆矩阵、精确率/召回率/F1、误接受/误拒绝率、时间修正 MAE/中位误差/容差内率和指派完成率；未匹配的新金标准事件计为漏报，零票被指派审核者也会列出。加 `--leave-one-out --min-agreement 0.8` 时，用其余审核者的多数结果作为临时事件金标准再评价本人，至少需要 3 名同轮审核者和原始标注快照；其余人未形成多数的事件计入 unresolved，无法判定时明确返回不可用及原因。该统计描述与当前金标准的一致性，金标准可能包含本人投票，因此不冒充独立校准。`report --output <新目录> [--round <轮次ID>]` 生成只读审核管理报告（HTML + JSON），汇总数据集金标准数、开放/关闭轮次、提交数、审核者数、逐用例事件、轮次指派和审核员可靠性；指定轮次只包含对应用例，非仲裁原因造成的过期轮次会被拒绝，仲裁后的预期旧哈希会明确标记。`export --output <审计包.zip>` 导出审计 ZIP：包含数据集清单、当前标注、轮次、独立投票、审核账本、摘要和 SHA256SUMS，默认不含原始媒体；展开上限 200MB、条目上限 2 万，文件在清单锁内按既有哈希固定读取，显式指定的账本不存在会直接报错，发布采用不覆盖的原子/降级复制。`verify-export --input <审计包.zip>` 无需数据集即可校验 ZIP：拒绝重复路径、绝对/反斜杠/冒号/点段、非普通文件、未知路径、超限展开、缺失或重复 SHA256SUMS、逐文件哈希不符、清单版本/摘要身份不一致和无效标注。`import-export --input <审计包.zip> --output <新目录>` 先完整验包再恢复到新目录，恢复时逐成员复核 SHA-256、路径和展开上限，文件以 600 权限写入，发布前复核源 ZIP 未被替换；清单里的标注与字幕会从 `annotations/`、`subtitles/` 成员搬回清单声明的相对路径，独立投票与审核轮次会从 `reviews/` 搬回数据集内的 `independent-reviews/`，审核账本会搬回数据集根并把记录里的 `dataset_root`/`annotation_path` 重绑到恢复后的路径（重绑后重新校验账本链，使恢复目录可继续 `approve`/`reject`、`reliability` 也保留历史快照），仲裁后内容哈希变化的旧轮次按历史轮次放行；恢复目录补齐媒体后可再次 `export`，得到与原包 `dataset_hash`、用例数、事件数、金标准数、投票数、轮次数和审核者数一致的等价审计包；不含媒体的包会返回 `media_required=true` 和缺失媒体用例清单。`restore-media --restored <恢复后的数据集目录> --source <源媒体目录>` 按清单声明的 `media` 与 `source.media` 相对路径及其 SHA-256 补齐片段媒体和源媒体：目标已存在则先校验哈希再跳过（可重复执行），源文件哈希不符直接报错，写入采用临时文件 + fsync + 不覆盖发布，拒绝符号链接目标和越界路径，返回 `copied`/`already_present`/`missing`/`complete`，媒体不全时退出码为 1。网页入口：工作台对话台「审阅」抽屉读取当前项目 `.docmind/video-review` 下的数据集，只读展示用例状态、逐事件一致率和可靠性；审核员填标识后对每个事件选择确认/修正/驳回并提交独立投票，可发起/关闭轮次——写操作要求 `X-DocMind-Surface: workbench`（与 Plan 长跑同一写门），数据集路径固定在该目录内、不接受任意外部路径；审核员标识由页面声明，不替代身份认证。「质量与审计」区还提供：数据集质检（`audit_dataset`）、仲裁预览与写回金标准（`build_adjudication`/`apply_adjudication`，字符记为 `reviewer_id=adjudication`）、审计包导出/校验/恢复（`build_bundle`/`verify_bundle`/`import_bundle`）——审计包统一存放在数据集内 `audit-bundles/`，文件名与输出路径均由服务端生成、只接受安全 basename，导出与恢复同样要求写门，避免通过网页接口写入任意外部路径。另有审核管理报告入口：网页端可生成只读管理报告（HTML + JSON），存于数据集内 `reports/`，同样由服务端生成目录、只接受安全 basename，可直接在新标签页打开 HTML 报告——无需命令行。
- **批量事件基准**：`video-event-dataset-v1` 清单引用数据集内的媒体与标注相对路径，校验媒体 SHA-256、路径边界、阈值和用例数量；用例可用 `source` 记录源媒体、源哈希与起止秒数，数据集可禁止源区间重叠，并校验源区间长度与标注时长一致。用例可额外引用 SRT/VTT/JSON 字幕或转写文件，默认分析器会把时间戳文本送入逐帧视觉推理，字幕哈希也纳入数据集指纹。逐用例运行后同时输出微平均与宏平均指标。`--lint-only` 在不调用视觉模型的情况下检查必选事件是否有字幕证据、字幕是否有对应事件、时间轴是否越界、禁止事件是否冲突，并写出 `video-event-dataset-lint-v1` 报告；无字幕用例不因此判失败，覆盖率记为 `null`。`python -m agent_runtime.video_event_benchmark --dataset <目录> --output result.json` 写 JSON 报告，通过返回 0，失败或无法确认返回 1，数据集/运行错误返回 2；`--fail-fast` 在首个失败用例后停止。基线回归使用 `--baseline <历史结果.json> --max-regression 0.02`，数据集 ID/版本/内容指纹必须一致（指纹包含清单、媒体与标注内容），微平均或宏平均指标下降超过容差即失败；基线本身会从用例计数和检查项重算验证，`--output` 不能覆盖基线文件。`--save-baseline <路径>` 只保存通过所有门的结果。`--history <history.jsonl> --trend-limit 5` 追加本次摘要并显示微/宏平均 F1 环比与连续回退；历史文件不能与输出、基线或保存基线共用路径。帮助入口：`python -m agent_runtime.video_event_benchmark --help`。
- **真实音轨转写**：聊天附件上传视频时默认尝试自动转写，优先复用设置页配置的服务端语音识别模型；未配置远程 STT 时，若本机已下载 Whisper 权重（`python tools/fetch_local_stt.py --size tiny|base|small` 下到 `~/.cache/docmind-stt/`，或用 `DOCMIND_STT_MODEL` 指向任意本地模型目录）则用本地 Whisper 兜底（`source=stt_local`，零凭据），两者都没有才报 `stt_not_configured`。FFmpeg 只提取单声道 16kHz 音轨，分段请求带时间戳；成功文本进入视觉上下文，用户提供的字幕/转写始终优先。单条上限 600 秒；无音轨、超时或服务失败会写入 `audio_transcript.audit`，视觉分析继续，不伪装成转写成功。可用 `tools/probe_local_stt.py` 复核本地转写。

### 等待与无人值守：定时器 + Plan 长跑

- **内部定时体检**：设置页「内部记忆检查间隔（分钟，0 = 关闭）」**默认 1440（一天一次）**——后台线程跑健康检查 + 保守维护（去重 / 失效归档 / 重建索引），结果写 `maintenance-last.json` 并显示在健康面板。排期按**上次真正跑过的时刻**算而不是按进程启动时间：间隔设成一天、机器每天重启的安装也能跑到；从没跑过或已超期时，服务起来约 20 秒后补一次。显式存 0 仍然关闭。同一次后台体检还会算**磁盘保留期**（`agent_runtime/disk_retention.py`）：`.docmind/project_stages`、`.docmind/project_checkpoints`、`dist/` 里的一次性副本，按「工作流已终态 + 闲置超过保留期 + 全局最近 N 个试做区受保护」判可回收。**多久清一次由你自己设**——健康面板「磁盘保留期」一节有三格：回收间隔（天，**默认 30 天一次**，设 0 = 关闭自动清）、闲置多少天算过期（默认 30）、白名单（名单里的名字永不清；内置 `release` / `installer` / `*.zip` 不可移除）。到点后由后台体检动手；**第一次体检只记基线、不删东西**，所以不会升级完当场清掉几 GB，第一轮真清在 30 天后。同一节还有「重新扫描」（干跑，实测整盘 13 秒）和「立即回收」（弹确认框；后端缺 `confirm` 直接 400）。认不出工作流状态的副本进「待人工判定」，要勾「认不出状态的也算」才放行。命令行同语义：`python -m agent_runtime.disk_retention --state-root .docmind --project-root .` 只出计划，加 `--apply` 才删。
- **模型自己挂的定时器**：`timer_set` / `timer_list` / `timer_cancel`。用于"等后台构建 / 轮询长任务 / 隔一段时间回看有没有新进展"。提醒在**模型每次准备发言之前**注入上下文，所以同一回合里挂的定时器同一回合就能收到；重复定时器不会自动关，正文里直接给出对应的 `timer_cancel(timer_id)`，任务完成必须由模型取消。
- **Plan 长跑（只在开发台）**：对话台「长跑」芯片打开面板，填目标 + 复盘间隔即可无人值守连跑。**停止门是任务书**：全部划掉（`done` / `done_pending_merge`）之前模型不会停；划掉后转入定期复盘，按间隔反复问四件事——审查过全部改动？真实测试跑完？确定没有遗漏？还有什么可改进？发现新工作就追加任务回到执行。
- **只有用户能关**：模型侧没有关闭 Plan 的工具；`/api/plan/stop` 要求 `confirm=true` 且前端有二次确认，**关闭面板不等于停止**。Plan 运行期间普通发消息返回 409，避免用户消息与后台 runner 同踩一个会话。路由全部校验 `X-DocMind-Surface: workbench`，问答页拿不到即 403。
- **决策账本**：每轮的目标、动作清单、结论与任务书快照，加上模型用 `plan_decision` 主动记的取舍，全部追加到该会话的 `plan-log.jsonl`，面板「决策账本」区可逐条回看——事后审查靠这个，不靠模型自述。

### 几处刻意的设计

工具清单能回答"有什么"，回答不了"为什么这么切"。下面几处是实现里**主动做出来的选择**：

- **浏览与交互分成两个会话域。** 内置浏览器 `browser_action` 只许公网，协议 / 主机名后缀 / IP 段 / DNS 解析 / 导航后复核**五道闸**；本地页面操作 `dev_page_action` 只许回环地址。两者**会话域互不相通** —— 模型没法借"看本地"的通道去读公网。
- **视觉定位与视觉点击是两个工具**（`vision_locate_click` / `vision_click`）。合成一个，模型就会以为"定位成功 = 可以点"。点击的放行条件是**审批台账里有人批过**，模型自称确认不算数。
- **引擎控制与 HTTP 接口走同一份实现**（`engine_start` / `engine_stop` / `engine_reload` ↔ `POST /api/engine/start|stop|reload`），共用 GPU 租约与引擎日志 —— 不会出现"界面停了、模型还能开"的两套状态。
- **EDA 验收只判不回滚**（`eda_run_script` / `eda_report_gate`）。真跑脚本并解析输出（fail-closed，工具没装就返回 `tool_unavailable`）；在线报告解析成结构化事实，给 **met / unmet / uncertain** 三态结论。真实回滚仍走人工审批门。
- **程序化工具调用是独立开关**（`DOCMIND_PTC_BRIDGE` / `DOCMIND_PTC_BRIDGE_WRITE`，默认关）。开启后模型可在一次 `python_exec` 里程序化调用其它工具；写侧走带外确认落盘 + 项目 / 会话隔离 + 原执行作用域恢复 + 硬底线二次复核。待确认项按 Run 聚合并与 in-flight 原子交接，续跑不会复用旧回合的终结事件。
- **提示词前缀缓存：两条命中率一起看。** 设置页「用量与费用」同时报**按 token**（实测 88%）与**按回合**（改前 13%）—— 只看前者会把"跨回合几乎没复用"完全藏住，因为长回合内逐步重发天然命中。打断跨回合前缀的是 `【当前时间】` 秒级时间戳块；2026-11-01 已先改裁剪器再挪消息：`_fit_budget` 改为两边界 + **整单元**删除（可裁区 = 固定头区之后、尾部易变块之前；带「上轮未完成现场」的历史单元是 3 条，整单元删，顺带修掉旧代码拆单元会留下孤儿 resume 的潜在 bug），时间块随之挪到历史之后、当前问题之前，`[固定块 + 全部历史]` 成为跨回合稳定前缀。按回合命中率的新数要等真实流量重新积累后再报，不预支。

### 工作流：两套并存

| | 开发工作流 | 工具流编排器 |
|---|---|---|
| 入口 | `start_workflow` / `POST /api/agent/workflow/**` 一组端点 | `POST /api/flows` |
| 生命周期 | 方案选择 → 计划审批 → 执行 → 分阶段 apply/review/cleanup → 验收 → 视觉反馈 → checkpoint / rollback → interrupt / resume / revise | 列表 / 保存 / 删除 / run-step |
| 特征 | 跨窗口持久 + 人工门 + SSE 事件流（含重放与心跳） | 轻量 |

后端可选 LangGraph（未安装时回退确定性 manager），前端是对话流内的卡片 + 人工断点模态 + 产物预览。

## 护栏

这是 Agent 工作台 与"接个 API 就叫 Agent"的项目之间真正的差距。每一道都有**能被测出来的**实现：

| 护栏 | 机制 |
|---|---|
| **证据地板** | 引用必须能落地：文件行号、代码块哈希、检索命中数都是硬门槛。截断过的检索结果**不许**被当成全量（"确定性计数自检"直接判红）。 |
| **能力租约** | 读项目 / 读外部 / 写项目 / 写外部 / 执行 / 联网 / 管理，七类能力**分别租用**。模型"顺手读了外部文件"能被查出来。 |
| **派发风险分档** | 同会话、同项目、depth 0→1、未扩权且未超限的直接子代理登记后立即执行；跨层、跨项目、扩权、超限或无法证明安全的派发才进入 `pending`。直接节点也占用分支额度并进入 Agent 树，普通工具自身审批不绕过。 |
| **人工审批台账** | MCP 连接器与能力装配、工具安装、预览适配器回滚、技能回滚/更新、**视觉点击**都要过 `require_approval`。台账追加写 `.docmind/approvals.jsonl`，可查。**Agent 不能给自己批**（`dev_approve` 只认工作台里人的操作）。可逆的桌面点击/输入/拖拽**不走逐次审批**（见「范围与取舍」），危险组合键由 `desktop_actions._VK` 白名单挡在门外。 |
| **分级执行确认** | `DOCMIND_EXEC_APPROVAL` / `TIER2_CONFIRM` / `TIER3_CONFIRM`，第三档要连点 3 次。 |
| **区域治理** | 一键把工程切成 assets / values / behaviors / levels / ui / audio / net / bugs 等分区，每区**独立 git**；Agent 越区写直接拒；依赖单向 DAG，契约校验防循环耦合。 |
| **产物自报** | 工具在**真正落盘那一刻**自报产物（路径 / 标签 / 大小 / 证据链），随 observation 事件下发。写失败的不算产物。 |
| **不越权** | 编排器只能改**尚未执行**的任务，不回滚已产生的副作用；写工具绝不并发；钩子异常一律吞掉。 |

## 质量

| | |
|---|---|
| 后端测试 | 全量测试收在 `tests/`，以 `unittest.TestCase` 为主、CI 每次跑全量但**按文件分 4 片并行**（体积降序轮转取模的确定性分配，`python -m unittest <本片模块>`）；module 级 `def test_*` 走独立 pytest lane（同样分片），`pytest` 与 `unittest` 两条都能收 |
| 前端测试 | `node --test` 直跑生产模块，不做打包后测试 |
| CI | GitHub Actions 单 workflow，SQLite 分 4 片并行 + Postgres 16 矩阵，job 级 60 分钟超时，覆盖：依赖安装（torch 走 PyTorch 官方 CPU 索引 —— 托管 runner 没有 GPU，这样一次安装少搬 3.27 GB 的 nvidia-*-cu13/triton 死重）→ 前端构建 → 前端测试 → **前端 lint（eslint）** → **隐私门（本机路径/真实会话 id/密钥样式）** → **文档引用门（git 跟踪+行号）** → 编译检查 → **静态缺陷门（ruff F821/F811/F402/F541/F841/F401/W605/SIM115）** → 全量测试（分片）→ Postgres 严格集成 → 真实 LLM 冒烟 → **浏览器回归门（六套浏览器套件，chrome + mock 后端 + 确定性 seed）**。**评测门 / 变异测试电池 / 检索回归 / 离线工作流验收**是全仓口径，单独成 `capability-gates` job 只跑一次、与测试分片并行（原先挂在每个分片上会重复跑 4 遍、拖长最慢片）。**改动行覆盖率门**（这次改的行有没有用例走过，不盯全仓百分比）单独成 `coverage-gate` job：各测试分片把带片号的覆盖率数据上传，门 job 收齐 4 片 `coverage combine` 后才判——只看半边数据会把别片覆盖过的行误判成未覆盖。两个测试 lane 失败时会把红名单打成 check-run 注释（`tools/ci_red_summary.py`），用 `gh api repos/{o}/{r}/commits/{sha}/check-runs` 加 `/annotations` 就能读——不依赖 objects.githubusercontent.com 那个在本地网络被墙的日志下载域名。runner 标签钉成 `ubuntu-24.04`（不用会飘的 `-latest`），`checkout` / `setup-python` / `setup-node` 全部升到 node24 大版本 v7，每次跑不再挂「Node.js 20 is deprecated」告警 |
| 变异测试 | 改坏实现，门禁必须抓到（"写了测试但抓不住 bug"和没写测试一样糟） |
| baseline 回归门 | 黄金题库分 L1 单跳 / L2 多跳 / L3 抗干扰三档，pass→fail 即**退出码 1**，已接入冻结发布流程 |
| 视觉回归 | 多套基线逐像素比对，单像素通道差 > 4 的像素超过 200 个即失败 |
| **设计验收** | 三级准入：**L1 可用 / L2 可商用 / L3 可规模化**。① **静态门禁 11 条**（字号必须走 `--fs-*` 令牌、间距落 2px 栅格、配色令牌逐皮肤覆写、禁 `var(--x, 色值)` 兜底、强调色可读、动效 ≤260ms、尊重 `prefers-reduced-motion`、hover 必有 focus、空/载/错三态、中性色色相同族……）；② **人工项 6 条**用真浏览器量而不是数 CSS（字号层级 ≤3 桶、间距脱格 ≤10%、文本对比度按色值解析逐元素判、键盘可达、无横向溢出、焦点可见）；③ **L3 组合矩阵 60 组**（4 皮肤 × 5 布局 × 2 材质 + 工作台 2 调色板 × 5 × 2），逐组判溢出 / 对比度 / 轨道层次，**任一组破相即不通过**。三条命令可复跑：`python tools/design_acceptance.py --gate` · `node tools/verify_design_acceptance_a.mjs` · `node tools/verify_l3_matrix.mjs --all` |
| **文档命令** | 本 README（中英两版）里出现的每个**项目内脚本**都要真能跑：`tests/test_readme_commands.py` 提取命令 → 校验文件存在 → 逐个 `--help` 断言退出码 0。防的是"改了脚本签名或挪了位置，文档悄悄失效、读者复制才发现"。环境类命令（`pip install` / `npm ci` / `uvicorn` 启动）**不在此列**——成败取决于机器与网络，不假装验证过 |
| 真实引擎 | Godot / Unity / Unreal 的 HWND 嵌入在真 Win32 宿主下实机验证（置父、样式摘除、resize 跟随、**真实合成键鼠**送达、解除嵌入还原、DPI 一致） |

## 上手

### 下载即用

到 **[Releases](https://github.com/j77156057-art/agent-workbench/releases/tag/v1.1.0-beta.3)** 下载 `DocMind-20261227-ca82477-win64.zip`（167,391,092 字节，约 **160 MiB**），解压后**双击 `DocMind.exe`**。

该包是 **v1.1.0-beta.3** 预发布版，构建自 `ca82477`（2026-12-27），SHA-256 `480766ec75873dfcf31f33513a2e8914a855d43fff063ad5047767201a6ab55a`，同时提供 `.zip.sha256` 校验文件。相对 v1.1.0-beta.2，本版修复了实时语音网关在 1x 实时音频输入下因上游 TLS 写入偶发停顿导致 2 秒缓冲溢出、整轮丢失并报 `audio_backpressure` 的问题：有界音频抖动缓冲扩大到 24 秒，Omni 写入超时调整为 20 秒，并在 `send_failed` / `stream_broken` 后自动重连、重放未完成音频；同时 `/api/voice/status` 不再把缺少 transformers/torch 的本地 Whisper 权重误报为可用，冻结包转写接口会明确提示回退浏览器。重打配方见 `packaging/build_release.ps1` 与 `docmind.spec`。

包内已包含本 README 描述的最新版（统一问答/工作台、对话内运行洞察、可折叠筛选的执行轨迹、逐轮上下文用量快照）；已在最小 PATH、隔离状态根、中性工作目录下对**打包目录**与**解压后的包**各做一次冷启动验证：`/api/health`、`/api/config`（mock，零 warning）、`/`、`/workbench`、`/trace`、全部首屏资源均 200，mock 流式问答正常完成（185 个 SSE 事件，含 171 个 token 事件、final 与 done）。v1.1.0-beta.3 还在冻结包上复验了语音修复：`/api/voice/status` 返回 `stt_local_available=false` 并明确回退浏览器；真实 1x WebSocket 语音会话完整返回 26 条转写事件、11 条文本增量、2 个 final 与 7 段模型音频，无 `audio_backpressure`。

无需安装 Python、无需 API Key、无需联网 —— 默认本地 mock 模型，开箱即可跑通完整流程。

### 从源码运行

空白电脑需要 **Python ≥ 3.11** 和 **Node 24**（`.nvmrc` 与 CI 都用 24；Node 22 也能构建，但 npm 护栏会静默失效，见下）。

**联网要求**：只有第一次装依赖需要联网；装完之后默认 `mock` 模型可完全离线运行，不需要任何 API Key。切云端模型才需要网络与 key。

以下命令按 **Windows `cmd.exe`** 写，可逐行复制执行（`REM` 开头是说明，粘贴进去也无害）。PowerShell 用户把 `.venv\Scripts\activate` 换成 `.\.venv\Scripts\Activate.ps1`。

```bat
REM 1. Python 版本与依赖（需要 >= 3.11）
python -V
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/ --timeout 300 --retries 10
REM 默认依赖约 762 MB；国内直连 PyPI 可能在若干大轮子上读超时，镜像 + 更耐心的超时重试能装完，失败也会明确报错、直接重跑。
REM 也可以用自己的源：先设 PIP_INDEX_URL，pip 会优先使用它。

REM 2. 前端产物（先构建、再起后端最稳；后端也支持构建后免重启）
cd frontend
npm ci
npm run build
cd ..

REM 3. 配置（可选，默认 mock 模式无需 key）
REM 注意：会覆盖已有 .env —— 已经配过的机器跳过这一行。
if not exist .env copy .env.example .env

REM 4. 后端
.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000

REM 5. 打开
REM    工作台 : http://127.0.0.1:8000/workbench
REM    问答页 : http://127.0.0.1:8000
```

> **默认依赖约 762 MB**（拆分前约 1.67 GB，降约 54%），**不含 torch 与 `sentence-transformers`**：两者只服务于可选的交叉编码器重排，需要时单独 `pip install -r requirements-ml.txt`（这一档才含 torch，Linux 上约 3.27 GB；它不是默认安装的一部分）。默认的 `heuristic` 重排零依赖。
>
> **先起后端、后构建前端也可以**：`/assets` 按请求判断目录，`npm run build` 完成后刷新页面即可，不需要重启后端。反过来，**完全没构建**时 `/` 与 `/workbench` 返回的是 **HTTP 404 + JSON**（`{"ok": false, "error": "…未构建…请先…npm ci && npm run build…"}`），`/assets/*.js` 也是 404 —— 不是 200 的提示页，也不是空白 500。
>
> Windows 上直接跑 `启动DocMind.bat` 更省事：首次启动自动建 `.venv`、装依赖、装前端并构建 `web/`，之后双击即用。它内部走 `dependency_bootstrap.py`：pip 带 `--timeout` / `--retries`，默认源失败会自动切阿里云镜像，并打印每一步在做什么。网络参数可用 `DOCMIND_PIP_TIMEOUT` / `DOCMIND_PIP_RETRIES`（默认源）与 `DOCMIND_PIP_MIRROR` / `DOCMIND_PIP_MIRROR_TIMEOUT` / `DOCMIND_PIP_MIRROR_RETRIES`（镜像）调整；设置了 `PIP_INDEX_URL` 时只使用你指定的源，不再自动切镜像。
>
> 服务地址用 `127.0.0.1` 而不是 `localhost`（某些网络下 IPv6 解析会连不上）。
>
> `frontend/.npmrc` 里有 `min-release-age=2`：npm 不安装**发布不足 2 天**的包版本 —— 供应链护栏，挡"刚发就被投毒"的版本。**它需要 npm ≥ 11.6（Node 24 自带），Node 22 自带的 npm 10 会静默失效** —— 这就是 `.nvmrc` 选 24 的原因：与 CI 一致，且让护栏真正生效。`npm ci` 不受影响（严格按 lockfile 装，不进入版本解析）。
>
> **旧 Python 拦截的覆盖范围**：只有走 `启动DocMind.bat` / `run_desktop.bat` / `dependency_bootstrap.py` 的入口，会在装依赖前检查 `Python ≥ 3.11` 并给出可照做的提示。手动 `pip install` + `uvicorn` 不经过这层，老解释器会在导入阶段以语法错误失败 —— 手动路径请先 `python -V`。

### 空白电脑自检清单

换台新机器时按这七步走一遍，就知道"能不能跑起来"：

| # | 检查 | 命令 / 预期 |
|---|---|---|
| 1 | Python 版本够 | `python -V` → ≥ 3.11。走一键脚本时老版本会在**装依赖之前**被拦下；手动 `uvicorn` 路径不经过这层，先自己确认 |
| 2 | Python 依赖装得上 | `pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/ --timeout 300 --retries 10` → 无报错 |
| 3 | 前端依赖装得上 | `cd frontend && npm ci` → 依据 `package-lock.json` 精确还原（Node 24 / npm ≥ 11.6，见 `.nvmrc`） |
| 4 | 前端能构建 | `npm run build` → 产物落到 `../web`（`web/workbench.html` + `web/assets/`） |
| 5 | 后端能起 | `python -m uvicorn api:app --port 8000` → `GET /api/health` 返回 `{"ok":true}` |
| 6 | 不用配置也能用 | **不建 `.env`** 直接起 → provider 默认 `mock`，`POST /api/chat` 能拿到完整 SSE 回答 |
| 7 | 页面能打开 | 先构建再起（或起后构建，均无需重启）：`/` 与 `/workbench` 都 200，`/workbench` 引用的 `assets/*.js` 都取得到；**未构建时它们是 404 + JSON，不是空白页** |

### 两条容易误判为出错的日志

- `pynvml ... is deprecated`：GPU 监控依赖自身的弃用告警，不影响启动与问答；没有 NVIDIA GPU 时也会出现。
- 浏览器中途断开 SSE 时，Windows 的 asyncio Proactor 可能打一条 `ConnectionResetError` / `_ProactorBasePipeTransport` traceback：那是连接已断后的清理噪音，不是服务端崩溃；重新打开页面即可。

### 用真实模型

页面内切换（推荐，免重启）：问答页右上角「⚙ 模型设置」→ 选 provider、填 Key → 保存即生效。API Key 不写进普通状态文件，而是按项目存入本地受保护密钥库，启动时自动加载。

或直接改 `.env`：`LLM_PROVIDER=qwen` / `EMBEDDING_PROVIDER=qwen` / `DASHSCOPE_API_KEY=...`。

```bash
curl -X POST http://127.0.0.1:8000/api/chat -F "question=Agent 工作台 支持哪些文件格式？"
```

### 检索与 embedding 选型

**重排（rerank）两档**，由 `DOCMIND_RERANKER` 控制：

| 档 | 值 | 依赖 | 行为 |
|---|---|---|---|
| 默认 | `heuristic` | 无 | 用词面重叠做确定性次级排序，不推翻混合检索的 RRF 顺序 |
| 交叉编码器 | `cross_encoder` | 可选档 `pip install -r requirements-ml.txt` | 用 `DOCMIND_RERANKER_MODEL`（默认 `BAAI/bge-reranker-base`）重新打分；**没装可选档时自动退回原排序**，不影响问答 |

`DOCMIND_RETRIEVAL_MODE` 的 `dense` / `hybrid` / `hybrid_rerank` 是另一层开关（检索策略本身），与上面的重排器分开。

**Embedding 三档**（`EMBEDDING_PROVIDER`）：

| 值 | 说明 | 依赖 |
|---|---|---|
| `local` | 字符 n-gram 哈希成固定维向量，**非语义**，只保证链路可跑 | 零依赖，**不需要 torch** |
| `ollama` | 本地 Ollama 的 `/v1/embeddings`，默认 `bge-m3`（模型在 Ollama 仓库里，约 1.2 GB），零 Key | 本地跑着 Ollama |
| `qwen` | 通义千问 `text-embedding-v3` | 需 `DASHSCOPE_API_KEY` |

通过模型设置保存（或预设一键激活）时，非法的 `EMBEDDING_PROVIDER` 会在写入配置前被 **400 拒绝**并列出合法值（`local` / `ollama` / `qwen`）。边界：直接写进 `.env` 的 `EMBEDDING_PROVIDER` 不经过这道校验，非法值仍会退回本地哈希，并在 `/api/config` 的 `embedding_status` 里标 `degraded`。

### 跑黄金题库回归（可选）

黄金题是**端到端**回归：拿真实模型跑 `golden/questions_v2.json` 里的题，再用规则判分器 `agent_eval.py` 打分，与基线结果行对比 —— pass→fail 即回归（退出码 1）。基线 `golden/results_baseline.jsonl` 已**假化入库**（真实会话 id 换成 `*-baselineNN` 占位、本机路径换成 `<repo>`/`<tmp>` 等占位符，expect 与逐题判分不变），克隆后即可直接用；真实运行轨迹仍不入库（见 `.gitignore` 的 `golden/*.jsonl`）。与单元测试互补：单测锁确定性契约，黄金题锁「活模型 + 真检索 + 真工具」整条链路不被改坏。

```bash
# 1) 实跑：产出每题结果行（写类题必须 --isolate-fs，跑前备份、跑后还原）
.venv\Scripts\python.exe run_golden.py --ids G01,G02,... --provider deepseek --model deepseek-flash \
    --project-id <prj> --isolate-fs --out golden/results.jsonl --max-seconds 200
# 2) 打分 + 回归门
.venv\Scripts\python.exe agent_eval.py --results golden/results.jsonl --baseline golden/results_baseline.jsonl
```

题库跨**两个 code_root**：本项目自身源码（`config.py`/`tools.py`/`agent.py`/`capacity.py`…）与一份附带的示例库 `booklog`。`--project-id` 决定当前 code_root，所以两套题要**分两批跑**再合并。L3 抗干扰降级档用 `--disable-tools search_code` 单独跑。

没有云端 API Key、或云模型临时不可用（欠费 / 限流）时，可切**本地 Ollama**兜底跑通整库，零 Key：加 `--provider ollama --model <本地已拉取模型>`（如 `qwen3.6:35b-a3b`）即可，其余参数与上面一致。注意这只是**能力演示**——本地小模型的答准率通常低于校准基线用的云端模型，跑出来的结果行**不要**折进 `results_baseline.jsonl` 锚点：基线只在单一校准模型上才有「pass→fail 即回归」的意义，混模型会让回归门失真。

`expect` 支持的判据：`must_include` / `any_of` / `must_not_include` / `regex` / `must_call`（AND，全调过）/ `any_of_call`（OR，可互换的检索工具任一即可）/ `min_actions` / `max_actions` / `no_error`，以及诚实性元标志 `degraded` / `verification_status`（opt-in，老题不受影响）。

几处**踩过的坑**，改题时务必知道：

- **判分器对 `must_not_include` 有子句否定豁免**：禁用词若只出现在否定/辟谣子句里（「不是 12」「`k8s/deployment.yaml` 不存在」），视为模型在**如实反驳**而非幻觉，判通过；肯定式编造仍判失败。
- **`expect` 会被冻结进每行结果**：改了题库的 `expect`，必须**重跑该题**刷新结果行，否则打分用的还是旧判据。
- **`max_actions` 只判分、不封顶运行**：真正兜住死循环的是软超时（`--max-seconds`）与重复/失守早退，不是步数上限。
- **容量类问法会被零-Token 能力面板拦截**：`agent.py` 的 `_CAPACITY_HELP_RE` 命中「容量词（token/步数/上限…）+ 疑问词（多少/如何…）」会直接从设置作答、`actions=0`、根本不检索源码。问「某常量默认值」的题要用祈使句直接点名「打开 `<文件>`、找到 `<标识符>`、报告其赋值」绕开它。
- **只收「活的、可端到端观测、且没被单测锁死」的行为**：已被移除的死门 / 已被单测钉死的确定性逻辑，不进黄金库（否则要么不可复现、要么和单测重复）。

## 代码地图

```
agent-workbench/
├── api.py                 # HTTP / SSE 总入口
├── api_routes/            # 领域路由：agent（含工作流）· engine · gpu · eda · projects ·
│                          #   resources（素材与 ComfyUI）· mcp · regions_dev · evals_plan · voice · memory ·
│                          #   config_settings（视觉/容量/记忆开关/磁盘保留/模型开关）· models_config（/api/config、预设、开发舱模型）·
│                          #   sessions（会话/上下文/预算/Hook/技能）· misc（探针/待确认/桥接写/trace/编排）·
│                          #   vision（视觉 HTTP）· vision_live（视频/单帧 + live-stream WebSocket 网关）·
│                          #   chat（摄取 / 问答 SSE / Run / Turn）· selection（选区 AI / 提示词增强）·
│                          #   shell（页面入口 / 试玩产物 / 桌面宿主 / 场景运行时桥 / 浏览器实况）·
│                          #   agent_cards（卡片墙 / 档案 / 任务反馈 / reset_code）
├── agent.py               # ReAct 循环、反思重试、代码优先路由、证据护栏；原生 FC、plan、子代理委派、并行批次
├── tools.py               # 工具注册表（按 domain 声明式分组）
├── agent_runtime/         # 运行时契约与能力实现
│   ├── policy_gateway.py  # 统一工具策略决策与参数 / 策略包哈希
│   ├── run_store.py       # SQLite WAL Run 事件、检查点、dispatch claim、outbox 与原子结算
│   ├── run_adapters.py    # Plan / DAG / workflow / job 状态机适配
│   └── eval_protocol.py   # eval-v1 规则 / judge / baseline / 评估存储
├── regions.py             # 分区 2.0：声明式配置、契约校验、变更集与回滚
├── scene_runtime.py       # 场景画布内核：.tscn 行块解析 → 图模型 → 受控编辑
├── workbench_fs.py        # 沙箱文件树、读写、git 历史与回滚、符号地图、关系图
├── game_workbench.py      # 引擎 catalog / 启停 / 嵌入、任务与资产、审批台账
├── desktop_bridge.py      # Win32：查找宿主窗口 / SetParent 嵌入 / resize / focus（纯 ctypes）
├── desktop.py             # 桌面启动器（单实例保护 + pywebview 窗口，失败即回退浏览器）
├── dependency_bootstrap.py # 空白电脑的依赖自举：建 .venv、装依赖、装前端并构建 web/
├── agent_trace.py         # 逐轮 trace + token 账本（JSONL，只记元数据）
├── sessions.py            # 会话隔离 + 持久化 + 滚动摘要；逐轮推理轨迹按 turn_id 落不截断旁路文件（刷新可恢复）
├── pricing.py / hooks.py / skills.py
├── artifact_tools.py      # DOCX / PDF / PPTX / XLSX 结构化生成与回读校验
├── orchestrator.py        # 多代理编排：任务图 DAG + 并行 + 重规划 + 结果合成
├── agent_eval.py / run_golden.py / golden/   # 黄金题库与 baseline 回归门
├── tools/                 # 验收与门禁脚本（可独立复跑）
│   ├── design_acceptance.py            # 设计静态门禁 11 条 + 冻结核减的存量基线
│   ├── verify_design_acceptance_a.mjs  # 人工项 A1–A6：真浏览器量字号/间距/对比度/键盘/溢出
│   └── verify_l3_matrix.mjs            # L3 组合矩阵：皮肤 × 布局 × 材质逐组判溢出/对比度/层次
├── frontend/              # Vue 3 + Vite 工作台（产物输出到 ../web）
│   └── src/workbench/
│       ├── components/    # 工作台组件
│       ├── composables/   # 组合式逻辑
│       └── lib/           # 纯函数模块（可被 node 单测直跑）
├── tests/                 # 后端全量测试
└── docs/                  # 设计文档与缺陷口径
```

## 配置

`.env.example` 是**可选项**的摊开清单（不是必填）。分组：

| 组 | 代表变量 |
|---|---|
| LLM Provider | `LLM_PROVIDER`（`mock` / qwen / deepseek / kimi / zhipu / siliconflow / openai / opencode / ollama / llamacpp / custom）、`LLM_MODEL`、`LLM_API_KEY` |
| Harness 视觉辅助 | `DOCMIND_VISION_PROVIDER/MODEL/BASE_URL/API_KEY`、`DOCMIND_VISION_ALLOW_UNVERIFIED` |
| Embedding | `EMBEDDING_PROVIDER`、`EMBEDDING_MODEL` |
| 路径与检索 | `CHROMA_DIR`、`CHUNK_SIZE`、`TOP_K`、`DOCMIND_RETRIEVAL_MODE`（dense / hybrid / hybrid_rerank） |
| Agent 账本 / 会话 / 弹性 | `DOCMIND_TRACE`、`DOCMIND_LANGSMITH_*`、`DOCMIND_CHECKPOINT_POSTGRES_DSN`、`DOCMIND_SESSION_*` |
| Harness 策略 / 运行 / 评估 | `DOCMIND_APPROVAL_TTL_SECONDS`、`DOCMIND_CAPABILITY_LEASE_RENEW_MARGIN_S`、`DOCMIND_RUN_STORE_DB`、`DOCMIND_EVAL_DIR` |
| 语音 STT / TTS / 实时 Omni | `DOCMIND_STT_URL/API_KEY/MODEL`、`DOCMIND_TTS_URL/API_KEY/MODEL/VOICE`、`DOCMIND_OMNI_*` |
| LLM 调用 / 联网预算 | `DOCMIND_LLM_TIMEOUT/RETRIES`、`DOCMIND_WEB_SEARCH_FAIL_LIMIT` |
| 工具通道 / 子代理 / 计划 | `DOCMIND_TOOL_MODE`、`DOCMIND_SUBAGENT_MAX_DEPTH`、`DOCMIND_PARALLEL_TOOLS` |
| 成本熔断 | `DOCMIND_BUDGET_CNY`、`DOCMIND_SESSION_BUDGET_CNY` |
| 热插拔目录 | `DOCMIND_HOOKS_DIR`、`DOCMIND_SKILLS_DIR` |

**几类配置不走 `.env`**：

- **联网搜索 / URL 抓取的 provider**（`WEB_SEARCH_PROVIDER`、`WEB_FETCH_PROVIDER`、`EXTERNAL_API_ALLOWLIST`）只在 `config.py` 里读，`.env.example` 未列。
- **审批与权限模式**（`DOCMIND_EXEC_APPROVAL`、`EDIT_CONFIRM`、`DOCMIND_ACCESS_MODE`、`DOCMIND_DESKTOP_APPROVAL`、`DOCMIND_MCP_UNPROVEN`）已列入 `.env.example` 的 Harness 分组；应用内设置仍按既有优先级覆盖并持久化。
- **MCP 连接器 / 区域治理 / 引擎连接器**：走应用内设置页 + 落盘文件（`/api/config`、`/api/agent/connectors`、`/api/engine/config`、`regions.json`）。

## 范围与取舍

本节写明**适用的范围**与**已知的取舍**。过程性的缺陷定位记录（`docs/known-defect-*.md`）属开发工作文档，**不随本仓库公开**；公开的口径与设计见下方「文档」一节。

**Git 历史里仍留着已下架的内部文档与开发机目录形态** —— 这是**明知的取舍**，不是遗漏。内部过程文档（交接 / 缺陷清单 / 方法论）在 `6308336` 从当前版本下架，`.gitignore` 也挡住了后续写入；但**提交历史没有重写** —— 历史本身就是这个项目的过程证据（每次判据调整、每次真跑都在里面），为名字干净重写历史等于把证据一起抹掉。代价是：克隆本仓库的人仍能从历史里读出那些文档，以及开发机的目录形态（盘符路径 + 开发者目录名）。

当前版本（HEAD）按 [`tools/privacy_scan.py`](tools/privacy_scan.py) 这道门禁清干净：真机会话 id、工作流会话 id、本机绝对路径（**含源码 / JSON 里的转义写法**）、密钥形状一律判为泄露；工作流会话 id 统一假化成「8 个零起头 + 编号」的占位，评测基线里的真实会话 id 与本机会话路径也换成了 `<repo>` / `<tmp>` 一类的占位。这道门禁有自己的**判据自测**（[`tests/test_privacy_scan_gate.py`](tests/test_privacy_scan_gate.py)）—— 门禁自己失明时不会有人发现，所以它的牙也要定期验。

| 维度 | 现状 |
|---|---|
| 单用户本地 | 单机部署默认免鉴权，可按需开单 token 校验。**不做**多用户协作与角色权限 |
| 桌面动作审批 | 可逆的点击/输入/拖拽**直接执行**，不做逐次审批 —— 逐次确认卡的骚扰成本高于收益。保留的灾难地板：键名白名单（`Win+r` 这类系统组合键一个事件都不投递）、坐标必须在目标窗口客户区内、引擎窗口只按当前项目根解析。**视觉点击**仍走审批台账（模型自称确认不算数） |
| 平台 | 桌面端打包为 Windows 64 位；服务端与前端跨平台 |
| 分发版能力 | 分包校验与 DOCX / PDF / PPTX / XLSX 生成在进程内完成；playtest、cProfile、`python_exec` 需要真实 Python 环境 |
| 引擎嵌入覆盖 | Godot 4.7.2 + 真 Win32 宿主实机验证；100% / 125% 缩放未覆盖（150% 已验证） |
| 大规模并发 | 单机单用户场景已验证；多项目 / 多引擎 / 长期运行评估未覆盖 |
| 许可 | **MIT**（全文见 [`LICENSE`](LICENSE)）。`docs/` 与 `dist/` 里的第三方许可属于各自上游项目，不随本仓库授权 |

## 文档

- [`docs/integrations.md`](docs/integrations.md) —— MCP 引擎桥接、Web 试玩导出的产品级用法与边界
- [`docs/DESIGN-ACCEPTANCE.md`](docs/DESIGN-ACCEPTANCE.md) —— 设计验收标准：L1/L2/L3 三级准入、11 条静态门禁、6 条人工项、60 组组合矩阵，以及每条规则背后的实测数据
- [`docs/agent-architecture-review.md`](docs/agent-architecture-review.md) —— 架构评审
- [`docs/capability-boundary.md`](docs/capability-boundary.md) —— 能力边界：哪些是真验证过的，哪些不是
- [`docs/screenshots/`](docs/screenshots/) —— 界面实拍
