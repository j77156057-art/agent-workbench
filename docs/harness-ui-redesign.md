# 前端重构：DocMind「知源白」设计语言

> 2026-12 · 九轮迭代后的结果
>
> 第一轮把工作台 / 问答页重构成了清透、留白充足、层级克制的浅色 AI 工作台（结构借鉴了 DeepSeek Harness 一类的现代桌面客户端）。
> 第二轮按「不要完全一样，要有自己的特色，把自己的功能摆出来」继续调整：
> **青瓷白 + 松石绿 + 琥珀证据色**成为 DocMind 自己的视觉身份；
> **项目知识库、可溯源回答、执行轨迹、工作台联动**四件事被做成界面主角，而不是藏在菜单里。
> 第三轮把 AI 问答与代码工作台融合为一个统一页的两种模式（第七节）。
> 第四轮按「还是有点像，ui位置可以调一下，不能完全一样，另外看看还有没有什么前端没接上，遗落的」再走一步：
> **顶部全局主导航 + 右侧会话与知识库栏 + 首页内嵌提问台 + 胶囊子页签**，并完成一轮前端接线清账（第八节）。
> 第五轮按「右侧边栏感觉有点格格不入」继续精修：主区与右栏收成同一块画布上的两张白色圆角卡片，知识库收为浅底入口（第九节）。
> 第六轮按「要有类似的东西」补齐**运行洞察**：在顶部主导航新增一级区，内含**上下文统计**与**多 Agent 编队**两张只读看板；
> 数据全部来自本机 trace 账本、持久化花名册/委派树与当前会话，不用演示数据填空（第十节）。
> 第七轮按「位置有点不对，放在最上面了，那么这个运行洞察还有知识库是基于哪个对话的」归位：
> 顶栏只留产品级模式 **AI 问答 / 代码工作台**；知识库、上下文、编队进入当前对话主区页签，上下文与编队默认**只统计当前对话**，跨对话历史改为显式「历史账本」范围；同时修复切换会话后标题不跟随的响应式缺陷（第十一节）。
> 第八轮按逐页评审收尾：修复 `/trace` 表头遮挡与移动端硬挤表格、收紧单人编队的空网络卡、把「回到最新回答」移出正文浮层，并整理设置侧栏分组（第十二节）。
> 第九轮做三件高优优化：手机设置导航改为完整可见的换行 pill、`/trace` 默认真实来源并提供筛选/搜索/分页与范围说明、对话洞察/知识库/共用顶栏字号下限（第十三节）。

## 一、皮肤：知源白 · DocMind（内部键 harness）

- **唯一真源**：`frontend/src/workbench/skins.ts` 的 `docmind.skin`。新增并默认 `harness`（内部键保留兼容）；展示名为 **知源白 · DocMind**。
- 未主动锁定皮肤的旧默认（`zinc` / `paper` / `moyu`）启动时迁移到 `harness`；已锁定历史皮肤不动。
- `index.html` / `workbench.html` 首帧脚本同步默认皮肤、白名单与底色（`#f4f8f7`）；第三轮起两份 HTML 都加载同一统一 App。
- 令牌：`frontend/src/shared/harness.css`
  | 角色 | 色值 | 说明 |
  | --- | --- | --- |
  | 侧栏 / 画布外沿 `--bg` | `#f4f8f7` | 雾青白，取自 DocMind 原有青绿基因 |
  | 主区 / 卡片 `--surface` | `#ffffff` | 纯白画布 |
  | 悬停 / 选中 | `#edf4f2` / `#e2efec` | 轻青灰态 |
  | 墨色 | `#0e1b19` | 深墨绿黑；muted `#566665`（白底 6.0:1） |
  | 主强调 `--accent` | `#0e8478` | 松石绿；白字 4.57:1；hover `#0b6e64`；链接字 `#0a6e66`（白底 6.1:1） |
  | 证据色 `--amber` | `#8a5a00` | 「出处 / 可核验 / 产物」专用琥珀标记，与主操作色区分 |
- 历史皮肤（zinc / graphite / paper / seed / moyu / moyu-night / observatory）令牌整块未改，可自由切回。默认浅色档在 `palette.ts` / 设置 → 外观中显示为「知源白 · DocMind」。
- `harness` 下禁用玻璃材质（`glassPointer.ts` / `skins.ts`）：保持纯白实体表面。

## 二、DocMind 自有功能被摆到明面

### 1. 侧栏「项目知识库」卡片（`AskSidebar.vue`）
- 独立于「工作区」会话列表的 **知识库名片**：松石绿知识库图标 + 「项目知识库」+ 资料数徽标 + 状态副标题「检索增强 · 回答可溯源」。
- 点击展开前 5 份入库资料；「在知识库中查看全部 N 份」直达主区「知识库」页签；右上角按钮直接上传 PDF / Markdown / 文本。
- 这是参考截图里没有的 DocMind 专属模块，让 RAG 能力一眼可见。

### 2. 首页主视觉（`AskApp.vue`）
- 品牌徽标：`DocMind [知识问答]`。
- 标语改为 **「把问题，变成可核验的答案。」**，副文说明「结论标注出处，思考、工具调用与产物全程可见」。
- 新增 **四枚可点击的特色支柱**：
  - **知识库增强** — 资料 + 代码混合检索 → 打开「知识库」
  - **回答有出处**（琥珀）— 文件 : 行号可点击核对 → 打开「出处」
  - **轨迹可回放** — 思考与工具调用全程可见 → 打开「轨迹」
  - **工作台联动** — 代码地图 · 分区开发 → 页内切到代码工作台模式
- 下方保留 3 个常见任务（读懂项目 / 梳理资料 / 解决问题）作为起步建议。
- 右栏「当前工作区 / 项目知识库」改为知识库视角，带上传与「在知识库中查看全部」入口。

### 3. 主区四页签：对话 / 出处 / 轨迹 / 知识库
- **对话**：圆角输入框（+ 图片附件、深度思考 / 联网搜索 / 增强提问、模型切换、圆形发送键）、用户浅青气泡、干净的文章阅读面、推理过程折叠、相关追问、状态栏。
- **出处**（新增，DocMind 特色）：
  - 复用 `extractFileRefs` 从每轮最终回答提取「文件路径:行号」，并按提问分组；产物来自 `msg.artifacts`。
  - **只列出核验存在的文件**：复用 `fsApi.exists`（与 AskMessage 相同判据）；模型臆造/过期的路径不会进入「出处」。核验中显示「正在核验出处…」。
  - 出处行用琥珀色标记，点击 `核对原文 ↗` 打开只读源码查看器 `FileViewer` 并定位到对应行；产物可点击打开。
  - 顶部徽标 / 底部说明明确书写「出处由回答正文中的文件路径:行号提取」，不夸大。
- **轨迹**：按提问轮次聚合 `msg.trace` 与 `msg.reasoning`，展示工具调用 / 观察 / 思考 / 复核、耗时、时刻与全文；空态给出说明。
- **知识库**：工作区、**模型与检索**（对话模型 / 检索方式：本地向量检索、Ollama 向量检索等）、上下文用量进度；**入库资料**清单 + 类型分布（如 `PY 31`）+ 上传；明确说明「回答引用的文件会在出处页签列出」。
- **回答上的「可溯源」印章**（`AskMessage.vue`）：成稿且正文引用的文件真实存在（`refs.length > 0`）时，出现琥珀色 `可溯源 · N 处出处`；点击直接切片到「出处」页签。历史皮肤下隐藏，保持旧版式。

## 三、工作台（`frontend/src/workbench/workbench-harness.css`）

仅在 `html[data-skin='harness']` 下生效，不改变原 IDE 能力与历史皮肤：
- 顶栏：纯白 + 细底边；品牌 / 项目 / 视图胶囊按钮；幽灵图标按钮；大白话定位框。
- 左侧资源管理器：雾青底、无重分隔、圆角文件行、浅色选中。
- 概览：纯白画布、圆角轻阴影卡片、松石绿主按钮与序号；原有了解项目结构 / 流程 / 风险与代码地图 / 查看改动 / 分区管理直接可见。
- 底部 AI 助手：圆角白色面板 + 圆角输入框 + 圆形松石绿发送键 + 幽灵工具条（图片 / 视频 / 语音 / 模型 / 联网搜索 / 深度思考 / 更多），保留运行态停止胶囊、上下文占用、会话 / 工作流 / 后台 / 审阅入口。
- 设置弹窗、更多菜单、对话框使用同一套令牌，已实测截图。

## 四、关键文件

| 文件 | 作用 |
| --- | --- |
| `frontend/src/shared/harness.css` | 知源白令牌（雾青 / 松石绿 / 琥珀证据）、全局字体滚动条底座、`--dsh-*` 别名 |
| `frontend/src/ask/ask-harness.css` | 问答页新外壳、侧栏知识库卡片、首页支柱、四个页签（含出处 / 知识库）、输入区、状态栏、可溯源印章 |
| `frontend/src/ask/components/AskSidebar.vue` | 新侧栏 + 项目知识库卡片（展开 / 上传 / 搜索会话） |
| `frontend/src/ask/AskApp.vue` | 新主区模板 + 出处核验、知识库统计、轨迹聚合、状态栏；第七轮起承载对话内六页签、知识库归属与响应式会话键 |
| `frontend/src/ask/InsightsPane.vue` / `components/ConversationContext.vue` / `components/ConversationFleet.vue` | 当前对话默认范围的上下文与编队看板；`ContextInsights.vue` / `FleetInsights.vue` 保留为显式「历史账本」范围 |
| `frontend/public/session.js` / `components/GlobalTopNav.vue` | 会话保存派发 `docmind:sessionchange` 供 Vue 响应；顶栏只保留 AI 问答 / 代码工作台两模式，右栏工具改称「上下文记忆」 |
| `frontend/src/ask/components/AskMessage.vue` | 新增「可溯源 · N 处出处」印章与 `openEvidence` 事件 |
| `frontend/src/workbench/workbench-harness.css` | 工作台知源白主题（仅 harness 皮肤） |
| `frontend/src/workbench/skins.ts` / `palette.ts` | 新皮肤元数据、默认值、旧默认迁移、配色档映射 |
| `frontend/src/workbench/components/SettingsView.vue` | 外观配色新增「知源白 · DocMind」及说明 |
| `frontend/src/workbench/glassPointer.ts` | harness 下禁用玻璃材质 |
| `frontend/index.html` / `frontend/workbench.html` | 首帧脚本默认 harness、白名单、底色 `#f4f8f7` |
| `frontend/src/ask/main.ts` / `frontend/src/workbench/main.ts` | 最后引入 `shared/harness.css` 与页面层（第三轮后统一入口为 `ask/main.ts`；`workbench/main.ts` 仅留作独立调试） |
| `frontend/tests/product-ui.browser.mjs` | 测试矩阵新增 `harness` 皮肤 |

## 五、验证

- `npm run typecheck`（vue-tsc + tsc）通过；变更文件 ESLint 通过。
- `npm run test:node`：199 / 199 通过。
- `npm run build` 通过（产物写入 `web/`，`web/build-manifest.json` 与源码一致）。
- `ask-conversation.browser.mjs`：退出码 0（含 answer、引用、工作流、输入框可见性、窄屏等回归）。
- Playwright 生产构建验收：
  - 问答页 1600×1000 / 1366×768 / 1024×768 / 390×844：无横向溢出、无对比度失败（首页最低 5.39:1，移动端 6.03:1）；输入框在首屏内。
  - 新功能面板：侧栏知识库展开（最低 5.39:1）、出处页签空态/实际数据（最低 5.13:1，未核验路径不显示、有效路径可打开源码查看器）、知识库页签（最低 5.4:1）、移动端 390×844 无溢出。
  - 四枚支柱点击验证：知识库增强 → 知识库、回答有出处 → 出处、轨迹可回放 → 轨迹、工作台联动 → 页内代码工作台（第三轮）。
  - 工作台概览 / 展开文件树 / 打开 README 代码视图 / 设置弹窗 / 更多菜单 / 移动端：无横向溢出、对比度抽样通过。
  - 历史皮肤（zinc / graphite 等）在问答页仍通过对比度与溢出审计；`product-ui` 测试矩阵中 harness 3 个宽度用例通过。
  - 第三轮已完成两页融合并清掉上述历史遗留：`product-ui` 整套 28 case 全过（旧资源管理器按钮名已对齐、旧 zinc 浅色工作台对比度已补到达标），统一页验证见第七节。
- 验收截图：第二轮 `artifacts/harness-redesign/`（01–10）；第三轮统一页 `artifacts/unified-page/`（01–09）。

## 六、切回旧观感

设置 → 外观 → 配色选择其它档（如「暖白 · 砖橙」「深色 · 深蓝」或历史皮肤），或写 `localStorage['docmind.skin']` 并 `docmind.skinLocked = '1'`。历史皮肤保留各自的皮肤令牌与工作台旧主题文件；问答页外壳/侧栏为统一后的结构、颜色跟随所选皮肤令牌。

## 七、第三轮：两页融合为一页（2026-12 晚）

> **历史记录**：本节保留第三轮融合时的实现与验收事实；其中「左侧导航常驻」「工作台悬浮按钮」「≤920 / 921–1240 分档」等布局已在第四轮被顶部主导航 + 右侧栏 + 统一抽屉（≤1240）取代。当前版式与接线以第八节为准。
>
> 「把两个不同的页面融合成一页」——AI 问答与代码工作台不再是两个页面，而是同一个 DocMind 应用的两种工作模式。

### 1. 一个外壳、两种模式
- **入口统一**：`frontend/index.html` 与 `frontend/workbench.html` 构建为同一份统一 App（`/src/ask/main.ts`）；FastAPI 的 `/` 与 `/workbench` 都加载它。`/workbench.html` 仍 307 到 `/workbench` 兼容旧链接。
- **共用左侧导航**：品牌、新对话、主导航、项目知识库卡片、工作区会话、模型设置始终在左侧；切到工作台时「代码工作台」高亮，切回时「AI 问答」高亮。工作台顶栏重复的 DocMind 品牌与「问答页」链接在嵌入态隐藏（由全局侧栏承担），工作台其余顶栏（项目 / 视图 / 搜索 / 更多）、文件树、主区、AI 助手抽屉、设置与弹层全部保留。
- **页内切换**：侧栏「AI 问答 / 代码工作台」、首页「工作台联动」、知识库入口、工作台内回到问答的链接均为页内切换，不刷新整页，不丢失问答草稿、滚动位置与已加载内容。问答切到工作台时保留挂载（隐藏）；工作台按需加载，切回问答时卸载（清理全局快捷键与轮询），再进时从同一 `web-*` 会话恢复。
- **URL / 历史**：
  - `/` = 问答模式；`/?view=workbench` = 工作台模式；`/workbench` 保留为工作台深链。刷新、复制链接、前进后退都会落在正确模式（监听 `popstate`）。
  - 标题随模式：问答页 `DocMind · AI 问答与代码工作台`、工作台 `DocMind · 代码工作台`。
- **按需加载**：新增 `frontend/src/ask/WorkbenchPane.vue`，把工作台脚本、全局样式、组件与重依赖（CodeMirror 等）留在独立异步 chunk；问答模式首次打开不下载工作台大包。异步加载间隙显示轻量占位。

### 2. 会话域隔离（关键改造）
原先 `public/session.js` 按 URL 路径决定只有一个会话域；同一页里两套界面共存，因此改为**一个文档内两个独立会话域**：
- `window.DocMindSession` = 问答域（`ask-*`，`docmind_session_id:ask` / `docmind-session:ask:`），页面启动即领取。
- `window.DocMindWbSession` = 工作台域（`web-*`，沿用旧键 `docmind_session_id` / `docmind-session:`），首次进入工作台模式时才 `start()` 领取 Web Lock，避免只开问答页就占用工作台会话锁。
- 共享 API（`workbench/api/session.ts`）的默认会话解析归工作台域；问答侧一律显式传 `sid()`（`askGrounded sessionId`、`contextApi.get(sid())`、`stopTurn(..., sid())`），切换/新建会话改用 `window.DocMindSession`。工作台 ChatDock 继续走默认解析 → `web-*`。
- 修复往期 `fresh()` 里 `crypto.randomUUID?.replaceAll` 的调用缺陷（之前无会话缓存时可能异常），改为 `randomUUID().replace(/-/g,'') + 随机兜底` 并补齐 24 位十六进制。
- 验证：问答发送的表单 `session_id` = `ask-…`；工作台发送 = `web-…` 且问答 ID 不变；两个域的会话历史互不串。

### 3. 项目上下文同步
- 工作台 `App.vue` 初始化项目后派发 `docmind:workspace-synced`；切换项目沿用 `docmind:project-changed`；AskApp 监听并同步共享侧栏的工作区名、知识库卡片与配置。
- **首次绑定（未绑定 → demo-project）**：保留用户当前正在看的问答会话（不再清空/轮换），只补项目与资料上下文、刷新会话列表；**项目 A → 项目 B**：停止旧流、换新 `ask-*` 会话并恢复新项目上下文，避免旧项目对话带进新项目。

### 4. 响应式与旧皮肤兼容
- **≤920px**：全局侧栏是覆盖式抽屉；问答模式沿用顶栏汉堡按钮；工作台模式新增悬浮「打开导航」按钮（顶栏左侧留位 54px）。抽屉内点击模式导航会收起抽屉并把焦点交给新视图的导航按钮。
- **921–1240px**：只在工作台模式把全局侧栏自动收为抽屉（`is-wb-drawer`），把完整宽度还给工作台；此区间仍可按「打开导航」使用会话/知识库/切换回问答。>1240px 常驻侧栏，并保留原可拖宽手柄。
- **1024px 工作台概览**：在 641–1100px 提前启用窄版概览（主卡在上、三枚项目工具横排），修复此前「查看符号与调用关系」被挤成竖排的问题。
- **旧皮肤兼容**：历史 `shared/ui-v2.css` 的深墨轨道变量会给 `.ft-panel` 留亮白字，嵌入后浅底文件树变白字不可读；在 `ask-harness.css` 为 harness 以外皮肤复位 `.ft-panel` 的常规/轨道令牌（文件树随皮肤明暗），并加深旧 zinc 浅色档的概览眉题/副标题（4.35 → 达标），保持旧皮肤可读、工作台配色测试通过。
- harness 皮肤下 921–1240px 工作台抽屉与 ≤920px 移动端抽屉分别处理；旧皮肤保持自己的皮肤令牌。

### 5. 新增/调整文件
| 文件 | 变更 |
| --- | --- |
| `frontend/public/session.js` | 双会话域（ask-* / web-*）、按需 `start()`、ID 生成修复 |
| `frontend/src/workbench/api/session.ts` | 默认解析走 `DocMindWbSession`；类型声明 |
| `frontend/src/ask/WorkbenchPane.vue`（新） | 工作台异步挂载、会话就绪、全局样式按需加载、站内问答链接捕获 |
| `frontend/src/ask/AskApp.vue` | `viewMode` / `setView` / URL+popstate / 工作台 pane / 侧栏接线 / 项目同步 / 显式 ask 会话 |
| `frontend/src/ask/components/AskSidebar.vue` | 导航改为页内 mode 切换（`view` prop / `switchView`），`aria-current` 随模式 |
| `frontend/src/ask/ask-harness.css` | 统一 pane、嵌入宿主、加载/错误占位、悬浮导航钮、工作台抽屉、去重顶栏、窄版概览、旧皮肤兼容 |
| `frontend/index.html` / `frontend/workbench.html` | 两份入口统一为同一 title、同一模块入口、同一 boot 脚本 |
| `frontend/src/workbench/App.vue` | `initProjects` 完成派发 `docmind:workspace-synced` |
| `frontend/src/workbench/main.ts` | 保留为独立调试入口，改用 `DocMindWbSession.start()` |
| `frontend/tests/product-ui.browser.mjs` | 对齐资源管理器打开按钮的现无障碍名（打开资源管理器）；补统一页回归可由后续维护 |

### 6. 第三轮验证（生产构建 `web/`，`http://127.0.0.1:8000`）
- `npm run typecheck`、变更文件 ESLint、`npm run test:node` 199/199、`npm run build` 通过。
- **`product-ui.browser.mjs` 整套退出码 0**：28 个采样 case、14 项交互，0 errors、0 failures、0 writes。
  - 问答 7 皮肤 × 3 宽度全部通过（harness 最低 5.39，390 宽 6.03）。
  - 工作台各档最低对比度：light 1440 5.15；observatory 5.38；moyu 4.91；moyu-night 5.35；1024/390 无溢出；1440×600、移动文件树抽屉、Escape、主区 inert、短/长会话回底等交互通过。
- **`ask-conversation.browser.mjs` 退出码 0**（生产页面 + 夹具）。
- **统一页生产 E2E（Playwright）**：
  - 从 `/` 切「代码工作台」→ URL `/?view=workbench`、工作台可见、侧栏高亮「代码工作台」、侧栏项目自动同步为 `demo-project`；切回「AI 问答」→ URL `/`、工作台已卸载、问答内容保留、标题恢复。
  - 截图 `artifacts/unified-page/01…09`：1600 问答 / 工作台 / 返回问答、1024 工作台（自动抽屉收起+展开）、390 问答 / 抽屉 / 工作台 / 工作台抽屉；无控制台错误、无横向溢出。
  - 1024 工作台顶栏搜索不裁剪；390 工作台主区宽度 354 ≥ 390−48；抽屉打开时 `.ask-main` inert、焦点在侧栏内，Escape/关闭后焦点回到触发按钮。
  - 跨模式侧栏动作：工作台模式下点「平台助手」→ 切回问答并聚焦输入区；点知识库卡片「在知识库中查看全部 31 份」→ 切回问答并打开「知识库」页签。
  - 生产会话路由（路由桩截获 `/api/chat`）：问答发送 `session_id=ask-…`（等于当时 `DocMindSession.get()`）；工作台发送 `session_id=web-…`（等于 `DocMindWbSession.get()`），与问答会话不同；框架回答在两处分别渲染成功。
  - 刷新/直链：`/?view=workbench` reload 保持工作台模式；直接 `/workbench` 打开统一页的工作台模式并同步侧栏；其后切「AI 问答」URL 回 `/`、标题与输入区正常。
- 验收截图：`artifacts/unified-page/`（01–09）；上一轮特色功能截图仍在 `artifacts/harness-redesign/`。


## 八、第四轮：版式自主化 + 前端接线清账（2026-12-26）

> 用户反馈：「还是有点像，ui位置可以调一下，不能完全一样啊，另外看看还有没有什么前端没接上，遗落的」。

### 1. 与参考图拉开骨架差异：顶部主导航 + 右侧会话与知识库栏 + 首页内嵌提问台

上一轮虽然换了青瓷白配色并增加了知识库/出处/轨迹，但**位置关系**仍和参考客户端高度相似：左侧竖栏放品牌/新对话/历史，主区左上方标题 + 横贯整行的下划线页签，首页欢迎文案 + 右栏 + 底部居中 composer。第四轮调整的正是这些「位置」：

| 元素 | 第三轮（仍接近参考图） | 第四轮（DocMind 自己的构图） |
| --- | --- | --- |
| 品牌 / 新对话 / 一级导航 | 左侧 280px 竖栏顶部与中部 | **全宽顶部主导航**（固定 58px）：DocMind 徽标 + 知识问答徽章；中间三段胶囊「AI 问答 / 项目知识库 / 代码工作台」；右侧能力入口（平台助手 / 子 Agent / 上下文）+ 新对话 + 会话栏开关 + 设置 |
| 会话历史 / 知识库 | 左侧栏下半部；同时有左栏宽度拖拽与 ≤920 抽屉 | **右侧「会话与知识」栏**（DOCMIND DESK）：知识库卡片 + 会话记录 + 模型设置页脚。问答模式 >1240px 常驻；≤1240px 与工作台模式为**右侧滑入抽屉**，由顶部开关按钮控制；旧左栏拖拽代码已移除 |
| 首页标题 / 输入台 | 标题中上、输入台永远停靠屏幕底部 | **居中大标题 + 提问台内嵌标题下方**（AskComposer 同组件复用；发送首轮后切为主栏底部停靠条 + 状态栏）；任务卡/支柱跟随在输入台下方，进入对话后不占地方 |
| 子页签 | 左对齐、整行下划线标签条 | 与上下文标题同一行，**右侧胶囊分段控件**（对话 / 出处 / 轨迹，带图标）；「项目知识库」升级为一级区，因此不再塞在会话页签里；停在知识库时上下文条隐藏 |
| 手机 / 窄屏（≤920px） | 左侧抽屉 + 顶栏汉堡；工作台模式另挂悬浮按钮 | 顶栏折成两行（第一行品牌 + 图标、第二行三段主导航）；右侧栏从右滑入；工作台共用同一个顶栏，不再有独立悬浮按钮；≤360px 进一步收紧图标/标题避免溢出 |
| 工作台嵌入 | 顶栏保留自身抽屉/侧栏逻辑 | 顶部全局导航始终存在；工作台自己的项目 / 视图 / 搜索 / 更多顶栏紧贴在下方；移动端去掉旧的左侧 54px 占位与项目名 112px 硬截断，demo-project 可完整显示 |

交互与可访问性：打开右侧抽屉时 main 与 header.tnav 同步 inert，遮罩覆盖全页，焦点移入侧栏；Escape 关闭并把焦点还给顶部开关；tnav-rail 在问答桌面常驻态隐藏。顶栏能力入口：**平台助手**聚焦提问台；**子 Agent** 打开卡片墙；**上下文** 打开上下文记忆面板。

### 2. 前端接线清账（「没接上 / 遗落的」）

| 发现 | 根因 / 影响 | 处理 |
| --- | --- | --- |
| 问答模式无法打开完整设置（外观 / 皮肤切换只在工作台可达） | 旧左栏底部「更多」只开 ModelSettingsDialog（仅模型参数）；合并页面后完整 SettingsView 只在工作台 App 内部有挂载 | 新增 frontend/src/ask/SettingsHost.vue，在问答模式按需加载同一份 SettingsView（按需引入工作台样式）；顶部齿轮在问答模式打开完整设置并默认落在**外观**；在工作台模式改为向 App 派发 docmind:open-settings（tab=appearance），同时扩展 App.vue 的 openSettings / settingsSection 类型，支持 appearance、memory 等全部页签 |
| 设置页「记忆」里的旧链接「去问答页管理记忆 ↗」指向 /，会整页刷新且只到问答首页，那里也不再有旧文案说的左侧「记忆与上下文」 | 第三轮把平台助手迁到顶部/侧栏后，文案与锚点成为遗落入口 | 文案改为顶部导航「上下文」；锚点改为页内动作 docmind:go-ask-memory：收起设置 → 切回问答模式 → 打开右侧上下文记忆面板（工作台设置里点它同样生效） |
| 卡片墙在非 askHost 场景的「平台助手在问答页 ↗」旧链接直接 href=/ | 统一页内会刷新/reload（或在 Teleport 里绕过 WorkbenchPane 捕获） | 改为页内 docmind:go-assistant-chat，切回问答并聚焦输入台；同时 WorkbenchPane.onPaneClickCapture 在捕获并 stopPropagation 后按 data-docmind-intent 补发动作，解决设置页记忆链接被捕获吞掉的问题 |
| frontend/landing.html 是坏入口：引用不存在的 src/landing/main.ts，不在构建 input 中却仍被 projectIdentity 测试当第三入口 | 历史遗留死文件，容易被误认为可用页面 | 删除 frontend/landing.html；frontend/tests/projectIdentity.test.mjs 改为两入口（index / workbench）；frontend/vite.config.ts 注释与 package.json 描述同步为「统一 App，两入口别名」 |
| /trace 独立轨迹总览仍是旧「Agent 工作台 · AI 操作记录」蓝白页面、旧链接 | 从运行台点「打开完整轨迹页」会跳出知源白体系，像另一个产品 | 重写 web/trace.html 样式与头部：DocMind 徽标 +「运行轨迹总览」+ 青瓷白令牌 + 两枚返回入口（代码工作台 / AI 问答）+ 移动端可横向滚动表格；运行台链接文案改「打开完整轨迹总览 ↗」 |
| 多处用户可见文案仍写旧品牌「Agent 工作台」/旧位置「问答页左侧」 | 合并与改版后的口径不统一 | 统一推进：演示提示 / 离线态 / 连接中文案 → DocMind 本地服务；卡片墙标题 / aria → 子 Agent 卡片墙；设置提示、场景运行时提示、运行台演示提示、API 未启动错误消息等改为 DocMind；只保留代码注释里的历史称呼 |
| 工作台嵌入移动端顶部左侧留 54px、项目名被截为 demo-… | 悬浮「打开导航」按钮被移除后遗留的 padding；旧布局把项目按钮限制在 112px | ask-harness.css 末尾覆盖移动端 .wb-topbar 左内边距为 12px，并放宽 harness 下项目名的 max-width（min(176px,44vw)） |
| 测试契约 / 采样缺口 | product-ui 的对比度 roots 没有新顶栏；ask-conversation 仍断言旧 home-rail；桌面入口测试仍要求静态 HTML 里有 href=/workbench（统一 SPA 已不是这个形态） | 见下节测试改动 |

### 3. 测试改动与验证（2026-12-26，产物 web/ 已重建）

- 类型 / Lint / 单元：npm run typecheck 通过；变更文件 ESLint 0 error；npm run test:node **199 / 199** 通过（含更新后的 projectIdentity 两入口断言）。
- frontend/tests/product-ui.browser.mjs：
  - 对比度 roots 增加 .tnav，顶栏也纳入 7 皮肤 × 3 宽度采样。
  - 修正移动端搜索裁切断言的坐标基准（.wb-topbar 现在位于全局顶栏下方，y=58 而非 0）。
  - 新增两条长交互：顶部主导航切知识库/问答、完整设置外观、记忆链接直达上下文、能力入口；工作台右栏抽屉焦点/Escape、顶部齿轮外观设置、设置页记忆链接跨模式回问答。
  - **生产构建 http://127.0.0.1:8000 实测：28 个采样 case、16 项交互、0 errors、0 failures、0 writes。** 关键最低对比度：harness 问答 1440/1024 均 4.57（白字/松石绿徽章、新对话按钮，4.57 ≥ 4.5）、390 5.10；zinc 问答 5.15；工作台 light 5.15 / observatory 5.38 / moyu 4.91 / moyu-night 5.35；1024×768、390×844 工作台无溢出/无顶栏裁切。
- frontend/tests/ask-conversation.browser.mjs：
  - 首屏布局断言改为：内嵌 .home-layout .home-composer 存在、首页不渲染底部 composer 停靠条、顶部三段主导航存在；>1240px 右栏常驻且含知识库卡片/上传，≤1240px 右栏收为抽屉且顶部有 tnav-rail 开关；1024×768、1440×900、390×844 输入框均留在首屏。
  - **生产页面 + 夹具实测退出码 0**：18 项交互、13 个对比度 case、errors [] / writes []，最低 5.09，无横向溢出。
- tests/test_desktop_entry.py：把「首页静态链接到 /workbench」守卫改为统一页契约：两入口 HTML 都挂载同一份 assets/main-*.js 统一包；顶部主导航含「代码工作台」入口；AskApp.onTopNavNavigate 处理 target === 'workbench' → setView('workbench')，并能 setView('ask') 返回；/workbench 路由仍可打开。**8 / 8 通过。**
- tests/test_frontend_node_tests.py：项目指纹测试测的是 frontend 根级生产模块 projectIdentity.ts（不在 src/ 下），旧导入守卫把 projectIdentity.test.mjs 误判成「没 import 生产模块」；已允许该根级模块并仍校验文件真实存在。**tests/test_desktop_entry.py + tests/test_frontend_node_tests.py 共 14 passed。**
- 生产统一页 E2E（Playwright，仅桩 /api/chat）：**21 / 21 检查通过**：
  - / → 内嵌提问台发送 → session_id=ask-…；首答后切为底部停靠条；工作台模式 URL /?view=workbench、标题「DocMind · 代码工作台」；工作台对话台发送 session_id=web-… 且问答会话保持不变；切回问答保留答案、滚动位置与草稿；右栏恢复吸附；刷新 /?view=workbench 保持工作台；直链 /workbench 进入工作台并被项目 demo-project 同步；切回问答 URL 归 /、标题与首页正常；无 console/page 错误。
- 真实数据截图（artifacts/docmind-own-ui/，1600×1000 / 1024×768 / 390×844，默认知源白）：
  - 01-home-1600.png、02-home-1024.png、03-home-390.png、04-rail-drawer-390.png
  - 05-knowledge-1600.png、06-workbench-1600.png、07-workbench-rail-drawer-1600.png、12-workbench-390.png
  - 08-settings-appearance-1600.png（问答模式完整设置-外观）
  - 10-chat-answer-1600.png、11-evidence-1600.png（打开真实历史会话「只回答一句话…」的 5 轮回答与「出处」：src/models.py、src/storage.py 两处出处经真实存在性核验后列出）
  - 09-trace-overview-1600.png（重品牌后的独立运行轨迹总览，真实 665 轮统计）
  - 说明：截图脚本只做 GET 与只读核验（/api/fs/exists）；清理了探测过程中后端自动生成的 4 条空 ask-* 会话，最终会话列表恢复为原有 22 条；所有回归测试均为路由桩、writes: []。
- 已知边界：.tmp 下探针/临时脚本不纳入产品；web/trace.html 仍是非 Vite 构建的独立静态页面（后端 /trace 保留），本次已完成品牌与配色统一，但以后若修改 web/trace.html 需记得它不在 Vite 输入中；旧历史皮肤保留各自的皮肤令牌与工作台旧主题，均通过对比度与溢出回归。
- 验收截图：本轮 artifacts/docmind-own-ui/（12 张）；上一轮融合 artifacts/unified-page/、更早特色功能 artifacts/harness-redesign/ 保留作历史对照。


## 九、第五轮：把右侧栏融入工作区（2026-12-26 精修）

> 反馈：「右侧边栏感觉有点格格不入」。

### 1. 问题不在功能，而在「两种界面语言」

对照第四轮生产截图可以看到，右栏虽然搬到了右侧，视觉上仍像贴在页面旁的一块独立面板：

| 违和点 | 具体表现 |
| --- | --- |
| 表面割裂 | 主区是纯白满铺画布，右栏却是一整条雾青灰底 + 从上到下的硬竖线，像另一个应用被塞在右边 |
| 两套标题体系 | 右栏自带 DOCMIND DESK 等宽大写眉题 + 更大的 17px 标题，与主区 16px 标题 / 顶部胶囊不是一套；且右栏标题基线比主区上下文条低约 8px |
| 卡片叠卡片 | 右栏内部又放了一张带渐变、阴影、亮绿图标的「项目知识库」圆角卡，外加一个浅底胶囊项目行、一个底部模型栏——框线密度远高于留白克制的主区 |
| 重复与失重 | 知识库在顶部导航、右栏卡片、主区支柱/知识库页三处同时出现；首页右栏没有会话时只剩孤零零的名片，进一步显得是硬贴上去的模块 |

### 2. 处理：同一块画布上的两张白色圆角卡片

1. **问答模式改成双卡片工作区**
   - 顶部导航保持通栏白底；其下画布改为雾青底（var(--bg)），主区与右栏是两张**同边框、同圆角（20px）、同阴影**的纯白卡片，间距 12px、距画布边 16px。
   - 主卡保留白色阅读/问答画布；右栏不再有整条灰底与硬切边，宽度 304 → **292px**，由左右同款卡片边距自然形成分隔。
   - 工作台模式不套卡片外框，保留全宽 IDE 画布；右侧栏抽屉在两个模式下都改为**悬浮圆角卡片**（距屏幕右/上/下内缩 8–10px），不再是顶天立地的侧板。
   - 响应式：≤1240px 主卡圆角 18px、边距 12px；≤920px 圆角 16px、边距 8px；≤480px 圆角 15px、边距 6px。390×844 下主卡为 x=6..384、输入框底 y≈528，仍完整留在首屏。
2. **右栏标题改为主区同级语言**
   - 删掉 DOCMIND DESK 眉题；标题「会话与知识」降为 15px / 600，与主区上下文条共用 56px 行高（padding 14/8）和同一垂直中心，不再出现两条错位标题。
   - 抽屉关闭按钮沿用顶部图标语言；桌面常驻时隐藏。
3. **知识库从「渐变大卡片」收成浅底入口条**
   - 去掉渐变、阴影、彩色渐变图标与强调边框；改为 var(--bg) 的 13px 圆角浅底条，白色图标块 + 13px 标题 + 浅底计数胶囊 + 幽灵上传/折叠按钮。
   - 展开态列表、空态、上传进度与「查看全部 N 份」仍完整保留，只是改用 1px 细线与 28px 文件行，跟随整体留白节奏（见 13-rail-knowledge-expanded-1600.png）。
4. **会话区去掉多余的框与胶囊**
   - 「会话记录」变为主区小标题级（13px/600）并带浅底计数徽标；项目行由带底胶囊改为安静的文件夹 + 项目名一行。
   - 会话行 42 → 38px，13px 常规字重，当前会话 600 字重 + 浅青选中底（与主区选中态一致）；搜索按钮/搜索框使用浅底圆形与浅底输入框。
5. **页脚减轻**
   - 「模型设置」改为 12px muted 标签 + 11.5px 模型名，38px 行高、无多余阴影/边框；顶部保留一条细线，与卡片整体收口。

### 3. 验证（2026-12-26，生产构建 web/ 已重建）

- npm run typecheck 通过；AskSidebar / AskApp ESLint 通过；npm run build 通过。
- **product-ui.browser.mjs（生产页面实时后端）**：28 个采样 case、16 项交互、0 errors / 0 failures / 0 writes；顶栏与两张卡片均纳入对比度采样（问答 harness 1440 共 87 对，较上轮 83 对增加），最低 4.57（≥4.5）；390 宽 5.10；其余皮肤 4.69–6.36；1024、390 无横向溢出。
- **ask-conversation.browser.mjs**：退出码 0；18 项交互、13 个对比度 case，最低 5.09，errors [] / writes []。
- **生产统一页 E2E**：21/21 检查通过（Ask/工作台会话域、草稿/滚动保留、URL/刷新/直链、工作台抽屉焦点与 Escape、设置页记忆链接跨模式回问答）；无 page/console 错误。
- 真实数据截图（artifacts/docmind-own-ui/，共 13 张；本轮新增 13-rail-knowledge-expanded-1600）：01-home-1600、02-home-1024、03-home-390、04-rail-drawer-390、05-knowledge-1600、06-workbench-1600、07-workbench-rail-drawer-1600、08-settings-appearance-1600、09-trace-overview-1600、10-chat-answer-1600、11-evidence-1600、12-workbench-390、13-rail-knowledge-expanded-1600。截图前后清理了本次预览期间生成的空 ask-* 会话，会话列表保持原有 22 条；无页面错误，除只读核验 /api/fs/exists 外无写请求。
- 说明：本轮纯视觉/样式改动，不涉及路由、会话、API 或工作台逻辑；第四轮的接线修复与守卫测试继续通过。
- 验收截图：artifacts/docmind-own-ui/（13 张，见 summary.json）。


## 十、第六轮：运行洞察 —— 上下文统计与多 Agent 编队（2026-12-26）

> **第七轮变更提示（见第十一节）**：本节实现的顶部一级模式「运行洞察」与 `/?view=insights` 已在第七轮撤下；洞察与知识库一起回到当前对话主区页签，默认范围改为当前对话，跨对话历史需显式切「历史账本」。以下保留第六轮当时的设计、实现与验证记录，不再代表当前入口。

> 反馈：附上两张深色遥测面板截图（上下文统计 / 多 Agent 编队）——「要有类似的东西」。

### 1. 判断：需要的不是一块更花的侧栏，而是一张可核验的运行账本

参考图的信息密度（KPI、分层注入、Token/耗时环形图、节奏条、Agent 网络、协作时间线）不是侧栏能承载的；
上一轮刚把右栏收进白色圆角卡片，不能再塞一块视觉语言不同的深色仪表盘进去。因此：
- **独立成一级区**：顶部主导航新增第三项「运行洞察」（AI 问答 / 项目知识库 / 运行洞察 / 代码工作台），
  URL 为 `/?view=insights`，可刷新、可直链；桌面端仍与右侧「会话与知识库」白卡并排，移动端右栏照旧是抽屉。
- **做 DocMind 自己的看板**：沿用知源白（雾青画布、白卡片、松石绿主强调、琥珀提示、细虚线、胶囊页签）；
  结构上借鉴参考图的「KPI → 构成图 → 时间线 → 当前上下文 / 编队网络」，但每个数字都必须能回到本机账本。
- **先补数据出口**：原 `/api/trace?limit=1000` 响应约 2.6MB 且逐轮注入原文很长；新增只读聚合接口
  `GET /api/insights/overview?limit=1000&session_id=...`，把统计在服务端做完，只返回聚合值、最近 120 轮趋势、
  459 条紧凑子 Agent 运行记录与最近一次注入的截断预览（约 135KB、0.36s）。
- **不用假数据兜底**：真实账本没有记录的指标保持 0 或空态，并写明口径；请求失败显示错误面板与重试。

### 2. 数据与口径（页面必须说清楚的事）

| 页面卡片 | 本机真实数据来源 | 边界与如实标注 |
| --- | --- | --- |
| 回答轮次 / 工具步骤 / 上下文注入 / 模型回复 / 平均耗时 | trace 账本逐轮记录：n_steps、steps、injection、completion_tokens、outcome、llm_ms、elapsed_ms | `limit` 默认 1000；若账本超过一次取样上限，scope 标 `is_complete=false`，标题写「最近 N / 总数」；当前本机 665 轮完整纳统 |
| 上下文注入分层 + 最近一次注入快照 | 每轮 `injection` 的 layer_key / chars / text；按字符降序展示层构成 | 层标签为常驻守则 / 共享记忆 / 项目长期记忆 / 晋升候选 / 会话钩子；最近快照保留每层前 420 字，非全文 |
| 输入 / 输出规模（字符）、工具调用构成 | question_chars、final_chars、injection chars、工具 steps 的 arg_chars / obs_chars / latency_ms / action | 口径是**字符数**，不拿字符去反推 token；工具调用按读取检索 / 文件改动 / 执行计算 / 委派 / 其他归类 |
| Token 统计 | prompt_tokens、completion_tokens、cache_read_tokens、cache_creation_tokens 原始上报值 | 当前账本缓存命中为 0 → 就显示 0.0%，不编 98.71%；未上报 token 的模拟/失败回合不补估算数；按模型来源展示并保留原始 provider |
| 耗时统计 | llm_ms、elapsed_ms、工具 steps.latency_ms | 「模型调用」= 上报 llm_ms；「工具执行」= 步骤自身耗时；「编排与等待」= 两者之外的剩余时长；三段合计等于 elapsed_ms |
| 运行节奏 | 最近 120 轮 timeline，高度只表示当轮 elapsed_ms，颜色按 outcome | 等宽按时间顺序；tooltip 给当轮时间、模型、耗时、Token、结果与错误摘要；结果分布图例只统计这 120 轮 |
| 当前上下文 | 优先当前会话实时 SSE `ContextUsage`；刷新后只用**当前会话自己**账本里最近一条含用量的 prompt 规模 | 卡片标明「实时快照 / 账本最近回合 / 等待实时快照 / 等待首个回合」；没有当前会话的 token 记录就显示 0 与等待态，不借用其它历史会话；模型窗口来自 config capability（131,072 tokens）；80% 预警线；当前会话 5 轮 / 正文规模来自 sessions 详情 |
| 编队指标 / Agent 网络 | `/api/agents` 持久化花名册（当前会话/项目）+ `/api/agent/delegations` 委派树与心跳配置 | 当前 8 个节点 = 主控 1 + 子 Agent 7；7 个子 Agent 状态为「结果未知」且来源为已归档 sessions → 不写成「运行中」；当前委派树只有 main，不伪造进行中任务 |
| Fleet 时间线 / 最活跃子 Agent 实例 | trace 账本里 session_id 以 `sub-*` 开头的历史子 Agent 运行 | 当前 459 次 / 459 个实例 / 136,392 tokens / 36 分 7 秒；这是**历史运行口径**，与当前花名册分开标注，不拼成同一条假曲线；可切「耗时 / Tokens」 |
| 角色编成 / 委派上限 / 心跳 | 花名册 role 聚合；delegation.limits、heartbeat_config | 角色分布 4 检索 / 1 评审 / 1 验证 / 1 实现 / 1 主控；上限深度 4、分支 12、每层 4；心跳 15s × 3；委派树或花名册读取失败时返回错误字段，界面局部提示，不 500 |

**Token 构成为什么不按参考图拆成「系统提示词 / 工具定义 / 思考 / 工具结果」**：本机 trace 只记 prompt/completion 总量与注入/工具字符，不记录这些 token 桶。硬拆就是编造，因此用**真实 token 口径的环形图**（输入/输出/缓存）+**真实字符口径的输入输出规模与工具构成**替代；
参考图里的「技能加载 0 / 上下文事件 注入·压缩·剪枝」同理：本机没有记录压缩/剪枝事件，就不摆三个零假装统计过。

当前账本的来源构成同样如实暴露：仿真账本 520 轮 / 136.4k tokens、本地模拟 90 轮、未标注 51 轮、存根 2 轮、OpenCode 2 轮；来源列表中直接写「仿真账本 / 本地模拟 / 存根 / 未标注来源」，这解释了为什么总 Token 是 136.4k 且缓存命中为 0。

### 3. 界面实现

- **页头与舞台**：`InsightsPane.vue` 负责标题、账本口径胶囊、刷新按钮、错误/加载骨架和「上下文统计 / 多 Agent 编队」胶囊舞台；切页只在本地状态切换，不写后端。
- **上下文统计（`ContextInsights.vue`）**：5 张 KPI 卡 → 左侧上下文注入分层 + 最近快照预览、右侧输入/输出规模 + 工具调用构成 → Token 环图 + 耗时环图 → 运行节奏柱图 + 当前上下文进度条。
- **多 Agent 编队（`FleetInsights.vue`）**：5 张编队 KPI → Fleet 时间线（SVG 面积 + 折线，可切耗时/Tokens，峰值竖线可核对）→ Agent 网络（径向 SVG：中心平台助手，7 个子 Agent 按角色着色，支持鼠标/键盘选中并联动档案）与角色编成/当前委派 → 最活跃子 Agent 实例排行。
- **自绘图表，不引入图表依赖**：`InsightDonut.vue` 用 SVG 圆环绘制 Token/耗时分布；Fleet 时间线、径向网络、运行节奏均为 SVG/CSS 自绘；全部配色集中在 `insightsFormat.ts`，不引第三方库。
- **移动端**：≤920 顶栏保持两行并隐藏模式图标，四个一级模式可同排；页面卡片单列/双列自适应；370 宽度下网络画布最小 640px 横向滚动并自动居中到主控节点，同时显示「左右滑动查看完整编队网络」提示。
- **入口细节**：洞察模式在 ≥1241 保留右侧会话与知识库白卡；≤1240 收起为抽屉；与代码工作台互切会先对齐项目范围；在洞察页点右栏会话会回到问答并打开该会话。

### 4. 主要新增 / 修改文件

| 层 | 文件 | 说明 |
| --- | --- | --- |
| 后端 | `api_routes/misc.py` | 新增 `insights_overview_ep` 与 `/_ROUTES` 注册：只读聚合 trace、花名册、委派、会话与模型窗口；截断注入预览；对花名册/委派/读取会话失败降级为 `error` 字段 |
| 前端 API | `frontend/src/workbench/api/insights.ts`、`api.ts` | 类型契约与 `insightsApi.overview()`；从 barrel 导出 |
| 前端面板 | `frontend/src/ask/InsightsPane.vue`、`components/ContextInsights.vue`、`components/FleetInsights.vue`、`components/InsightDonut.vue`、`insights.css`、`insightsFormat.ts` | 两级看板、图表、加载/错误/空态与格式化/配色 |
| 接入 | `frontend/src/ask/components/GlobalTopNav.vue`、`AskApp.vue`、`ask-harness.css` 第 12 节 | 第四主模式、`AskView` 增加 `insights`、URL/标题/回退/项目同步、响应式顶栏与洞察面板壳 |
| 测试 | `frontend/tests/product-ui.browser.mjs`、`ask-conversation.browser.mjs`、`insightsFormat.test.mjs`、`tests/test_insights_overview.py` | 四模式断言；洞察 fixture 覆盖 3 皮肤 × 3 宽度、滚动下半屏、编队选中/指标切换/刷新/工作台往返/URL 重载/错误重试；新增 5 个格式单测与 4 个聚合契约单测 |

### 5. 验证（2026-12-26，生产构建 web/ 已重建，后端 8000 在线）

- `npm run typecheck` 通过；新/改 Vue/TS 文件 ESLint 通过；`npm run build` 通过。
- **Node 单测**：204/204 通过（原 199 + `insightsFormat.test.mjs` 5 个）。
- **后端 pytest**：`tests/test_insights_overview.py`（4 个）与 `test_api_routes.py`、`test_desktop_entry.py`、`test_frontend_node_tests.py` 合计 **28 passed**；覆盖聚合口径、部分取样标记、截断预览、花名册/委派/配置异常降级、路由完整性。
- **product-ui.browser.mjs（生产页面，隔离 fixture）**：**46 cases / 18 interactions / 0 errors / 0 failures / 0 writes**；其中洞察 18 cases（harness / moyu-night / zinc × 1440/1024/390 及桌面下半屏与编队舞台）。洞察采样最低 4.41（moyu-night 大字号/加粗，3:1 门槛），普通文本均 ≥4.5；harness 1440 为 4.57、390 为 5.10；1024/390 无横向溢出。新增交互覆盖：入口与Nav高亮、刷新、舞台切换、节点选中、指标切换、工作台往返、URL 重载、回问答清除 view 参数、接口失败重试。
- **ask-conversation.browser.mjs**：退出码 0；18 项交互、13 个对比度 case，最低 5.09，0 errors / 0 writes；顶部导航三处断言更新为四模式。
- **生产洞察 E2E（真实账本 + 真实会话）**：`round6_final_shots.py` 全流程通过，0 page errors / 0 console errors / 0 页面写入；会话数 22 → 22，未新建/删除会话（除只读 `/api/fs/exists` 探测外无写请求）。验证了：从真实会话「只回答一句话…」进入洞察并显示 5 轮 / 5 个会话轮次；刷新 `/?view=insights` 仍停在该模式并保留当前会话；洞察 → 工作台（右栏收起）→ 洞察（右栏恢复）→ AI 问答（URL 清掉 view=insights）；390 宽度网络画布居中 scrollLeft=162、滑动提示可见、抽屉打开时主区 inert。
- **截图**：`artifacts/docmind-insights/` 共 **16 张**（见 `summary.json`）：
  - 桌面 1600×1000：01 上下文首屏 / 02 Token+耗时 / 03 节奏+当前上下文（等待实时快照的如实状态）/ 04 编队首屏+Fleet 时间线 / 05 Agent 网络+委派 / 06 选中节点+Tokens 切换 / 07 活跃实例与口径 / 08 刷新恢复；
  - 平板 1024×768：09 上下文首屏 / 10 Token+耗时 / 11 编队首屏；
  - 移动 390×844：12 上下文首屏 / 13 上下文中段 / 14 编队首屏 / 15 居中网络 / 16 洞察模式右栏抽屉。
- **数据说明**：截图与核查均来自本机当前真实账本；账本里含历史测试/模拟账（fake/mock/stub），已在「模型来源」和页面口径脚注中保留真实 provider，未用演示数据替换。当前会话实时上下文快照仅在作答/SSE 期间存在；刷新后若当前会话自己在账本里有带 token 的回合才显示该回合，否则显示 0 / 131,072 tokens、0.0% 与「等待实时快照」。本机真实会话「只回答一句话…」没有该会话的 token 账本记录，因此截图如实显示等待态，没有拿别的会话（或历史测试账）的 1,002 tokens 回合冒充当前上下文。


## 十一、第七轮：运行洞察 / 知识库归位到当前对话（2026-12-26）

> 反馈：「感觉位置有点不对，放在最上面了，那么这个运行洞察还有知识库是基于哪个对话的」

### 1. 判断与改动

- 上一轮把「项目知识库 / 运行洞察」放进全站顶栏，但用户正停留在一篇具体对话里时，这两个入口既不在当前对话的标题之下，数据又聚合了全机账本（665 轮 / 459 次子 Agent 历史运行 / 8 个项目档案节点），容易被误读成「当前这篇对话的运行情况」。
- **入口归位**：`GlobalTopNav.vue` 只保留产品级两模式 **AI 问答 / 代码工作台**。`AskApp.vue` 的主区页签扩为六枚：**对话 / 出处 / 轨迹 / 知识库 / 上下文 / 编队**；知识库、上下文、编队与对话同处一张白色画布、共享顶部「当前对话标题 + 模式」上下文条，右栏仍是当前会话与知识库卡片（项目级共享资料）。右上角工具由「上下文」改称「上下文记忆」（`aria-label="上下文记忆"`），只指当前会话的存储记忆侧栏，不再与「上下文统计」看板重名。
- **知识库口径**：知识库是**当前项目的共享检索资料**，不随对话切换；它作为当前对话的「知识库」页签出现，页内明确写「知识库归属 = 当前项目 demo-project，项目内对话共享，不随对话切换」，并把「当前对话上下文用量」单独标出（只属于这篇对话）。右栏项目知识库副标题收紧为「项目内共享 · 回答可溯源」。
- **看板口径**：上下文与编队默认只看**当前选中的对话**；跨对话历史不删除、不混算，改为页内显式「当前对话 ⇄ 历史账本」范围切换。历史账本保留第六轮的全部账本能力，并在页头、范围条、空态与脚注持续标注「跨对话历史范围，不代表当前对话」。切换右栏会话后先回到该对话的「对话」聊天页，再点「上下文 / 编队」会按新会话重新读取；`sessionStorage` 记住当前页签，刷新仍停在该会话的该页签。
- 移除上一轮的全局 `insights` 视图分支、`/?view=insights` URL 与 `DocMind · 运行洞察` 页面标题；不再存在「顶部第三模式」的旧入口。

### 2. 数据口径（后端 `GET /api/insights/overview`）

`api_routes/misc.py` 的只读聚合在原有历史 `trace` / `fleet.trace` / `fleet.roster` 之外新增两块，不发起任何写操作：

| 字段 | 来源与算法 | 边界 |
| --- | --- | --- |
| `conversation` | 仅用本次请求 `session_id` 的 `session_store.load` 轮次 + 该会话已保存的 `turn.trace`；聚合轮次、提问/回答正文字符、action/observation/thought/reflection 事件数、失败观察数、委派调用数、按 action 文本解析的工具分布、`by_turn` 与首末时间 | 会话加载失败时为空对象/0，不拿别的会话兜底；不是历史账本 |
| `conversation.tool_counts` | 从 action 文本开头解析工具名（如 `read_file(...)` / `delegate(...)`），未知工具保留原始工具名；类别归入读取检索 / 文件改动 / 执行计算 / 委派 / 其他 | 是**事件次数**，不是耗时，也不是 token |
| `fleet.current_roster` | `agent_workbench.roster(..., include_restored=False)`：只列当前会话的花名册与在线主控 | 不含项目归档子 Agent；与历史 `fleet.roster`（`include_restored=True`）分开返回 |
| `fleet.roster` / `fleet.delegation` | 项目花名册（当前主控 + 其它会话归档子 Agent）与当前会话委派树、上限、心跳配置 | 历史归档状态「结果未知」不写成「运行中」；委派树仍只读当前会话 |
| `trace` / `fleet.trace` | 全机本机 trace 账本（历史范围） | 只在显式「历史账本」范围展示；第六轮已声明的模拟/测试数据构成不变 |

真实会话只读对比（两篇真实会话：标题「你好」与「只回答一句话…」；会话编号已匿名化）：

| 当前会话 | 轮次 | 提问 / 回答字符 | action | observation / thought / reflection | trace 事件 | 工具分布 | 当前 Token 快照 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 只回答一句话… | 5 | 3,347 / 3,089 | 57 | 77 / 37 / 3 | 174 | create_file 32、run_command 8、apply_edit 6、list_dir 5、read_file 3、dev_glob 2、python_exec 1 | 当前会话无已保存 token 回合 → 显示等待实时快照，0 / 131,072 tokens、0.0% |
| 你好 | 3 | 20 / 1,288 | 0 | 0 / 0 / 0 | 0 | 空态：当前对话没有工具调用记录 | 同样无当前会话快照 → 等待实时快照 |
| 历史账本（项目级） | 665 | — | 68 个工具步骤（历史口径） | — | — | 历史注入 666 块 / 2.36M 字符；Token 136.4k（prompt 68,204、completion 68,204、缓存命中 0） | 不冒充当前对话；仅在历史范围显示 |
| 历史编队档案 | 8 个 Agent 节点 | 24 条档案消息 | — | — | — | 当前主控 1 + 其它会话归档子 Agent 7；历史子 Agent 运行 459 次 / 136.4k tokens / 36 分 7 秒 | 仅在历史编队范围显示 |

- 当前对话卡片只认两件事：作答期间 SSE 的实时 `ContextUsage`；或**当前会话自己**已保存的最近含 token 回合。两者都没有时显示 0 / 模型窗口（131,072）与「等待实时快照」，不借历史账本或其它会话的 token；逐轮轨迹图只比较**事件条数**，不换算耗时/token。
- `action_labels` 增补 `create_file → 创建文件`、`dev_glob → 遍历文件` 及 `dev_* / web_* / todo_write` 等常用工具，未登记名称保留原名；因此真实界面显示「创建文件」而不是裸 `create_file`。

### 3. 前端实现

- **`GlobalTopNav.vue`**：两枚 `.tnav-mode`（AI 问答 / 代码工作台）+ 品牌 + 能力入口（平台助手 / 子 Agent / 记忆 / 新对话 / 外观 / 抽屉）；移除知识库与洞察模式按钮和 `docCount` prop。
- **`AskApp.vue`**：六页签与图标；`.ask-ctxbar` 覆盖知识库/上下文/编队页签（标题仍为当前对话，长标题单行截断）；主区 `ins-tab-host` 内嵌 `InsightsPane :stage="activeTab" :session-id="sid()" :session-title="headerTitle" :live-context="usage"`；`activeTab` 仅允许六键并持久化 `sessionStorage['docmind.askTab']`；切入上下文/编队在途状态在 `InsightsPane` 内按 `sessionId` 重新读取；`onTopNavNavigate('chat')` 回对话页签，工作台返回不污染会话归属。知识库页签保留 `知识库与当前对话` 标题、项目共享/当前对话归属卡、当前对话上下文用量卡（无 SSE 时明确等待态）与入库资料列表。
- **`InsightsPane.vue`**：重写为嵌入舞台，无 `/?view=insights` 分支；`stage = context | fleet`、`scope = conversation | history`；顶部范围切换两枚按钮带当前轮数/历史账本轮数；默认 `conversation`，切 tab 保留当前 scope，错误/骨架/刷新沿用原重试流程；`scope` 切换不写存储、不刷新页面。
- **`ConversationContext.vue`（新）**：5 张当前对话 KPI（问答轮次、提问正文、回答正文、工具调用、轨迹步骤）→ 当前上下文（SSE/本会话账本/等待实时快照）→ 当前对话轨迹构成（动作/观察/思考/反思四色条，按真实事件条数与字符展示，不代表耗时/token）→ 逐轮轨迹柱（最多最近 24 轮，失败观察标红；柱高为事件条数）→「这页算的是哪段对话」边界卡（属于当前对话 / 不属于当前对话 / 本对话没有入账的项）→ 按工具调用分布（2 列，带次数/百分比/类别）。
- **`ConversationFleet.vue`（新）**：5 张当前对话编队 KPI（当前对话 Agent / 对话消息 / 子 Agent / 委派节点 / 委派调用）→ 当前对话 Agent 网络（只画 `current_roster`；当前真实会话只有主控 1 个节点，不画 7 个归档 Agent）→ 成员与委派（成员数量、委派树状态、上限与心跳）→「当前对话之外的历史，不在本页指标里」提示卡与跳转历史账本的按钮。移动端网络画布自动滚到居中主控（390 宽度 scrollLeft 居中）。
- **历史范围**：沿用并强化 `ContextInsights.vue` / `FleetInsights.vue`，只从「历史账本」进入；历史范围条、标题、脚注与「项目档案」措辞均与当前对话区分；历史 Fleet 保留时间线（耗时/Tokens）、径向网络与节点档案联动、角色编成/当前委派、最活跃子 Agent 实例。
- **切换会话标题修复（本轮发现并修复）**：`window.DocMindSession` 是命令式客户端，切会话后 `sid()` 不是响应式，导致「当前对话」标题/上下文卡还停在上一会话而 KPI 已是新会话。`public/session.js` 的 `save()` 在 id 改变时派发 `docmind:sessionchange`；`AskApp.vue` 用 `activeSessionId` ref 同步，`sid()`、`currentSessionItem`、`headerTitle`、`InsightsPane :session-id` 与 `watch` 一并更新。真实切换「只回答一句话…」→「你好」验证：聊天页标题、上下文条标题、上下文卡片标题、范围条与 KPI 全部同步为「你好」的 3 轮；切回后恢复 5 轮。
- **响应式与视觉**：`insights.css` 第 13 节与 `ask-harness.css` 第 13 节补充嵌入舞台、范围切换/范围条、知识库范围说明、当前对话上下文/编队、移动端布局。390 宽度六页签完整同排（实测 `.ask-subtabs` 宽约 305px，容器可用约 350px），上下文条高 81px；1024/1600 无横向溢出；所有范围按钮/卡片仍走原对比度测试门槛。

### 4. 主要新增 / 修改文件

| 层 | 文件 | 说明 |
| --- | --- | --- |
| 后端 | `api_routes/misc.py` | `insights_overview_ep` 新增 `conversation`、`fleet.current_roster`；当前/历史花名册分开取；扩展工具名映射；`tests/test_insights_overview.py` 增补当前会话/当前花名册断言与降级断言 |
| 前端数据 | `frontend/src/workbench/api/insights.ts`、`api.ts` | `InsightConversation` / `InsightConversationTurn` / `InsightToolCount` / `InsightRoster`；`conversation`、`fleet.current_roster` 类型 |
| 看板 | `frontend/src/ask/InsightsPane.vue`、`components/ConversationContext.vue`（新）、`components/ConversationFleet.vue`（新）、`components/ContextInsights.vue`、`components/FleetInsights.vue` | 嵌入舞台 + 当前/历史双 scope；当前对话新看板；历史看板保留并改口径文案 |
| 入口与响应式 | `frontend/src/ask/AskApp.vue`、`components/GlobalTopNav.vue`、`components/AskSidebar.vue`、`frontend/public/session.js` | 六页签 / 两模式顶栏 / 知识库归属 / 上下文记忆标签 / `activeSessionId` 响应式修复；移除旧 insights 全局模式 |
| 样式 | `frontend/src/ask/insights.css`、`frontend/src/ask/ask-harness.css` | 当前对话看板、范围切换、知识库页签与移动端规则（第 13 节） |
| 测试 | `tests/test_insights_overview.py`、`frontend/tests/product-ui.browser.mjs`、`frontend/tests/ask-conversation.browser.mjs` | 后端契约断言；product-ui 洞察块重写为 3 皮肤 × 3 宽度的当前上下文/当前编队/历史账本/知识库对比与切换会话/刷新/工作台往返；顶栏与右栏入口断言更新为两模式 + 六页签 |
| 产物 | `artifacts/docmind-conversation-tabs/`（20 张 + `summary.json`） | 第七轮真实会话 E2E 截图；第六轮 `artifacts/docmind-insights/` 保留为历史版本 |

### 5. 验证（2026-12-26 晚，生产构建 `web/` 已重建，后端 8000 在线）

- `npm run typecheck` 通过；修改/新增 Vue·TS 文件 ESLint 通过；`npm run build` 通过（最后构建在响应式会话修复之后）。`api_routes/misc.py` `py_compile` 通过；后端已重启加载新契约。
- **Node 单测**：`npm run test:node` **204/204 通过**（与上一轮持平）。
- **pytest**：`tests/test_insights_overview.py tests/test_api_routes.py tests/test_desktop_entry.py tests/test_frontend_node_tests.py -q` **28 passed**（包含 conversation 聚合、current_roster 不含归档、失败降级与路由检查）。
- **product-ui.browser.mjs（生产页面 + 隔离 fixture）**：**64 cases / 18 interactions / 0 errors / 0 failures / 0 writes**，退出码 0。覆盖 3 皮肤（harness / moyu-night / zinc）× 3 宽度（1440 / 1024 / 390）的当前上下文、当前编队、历史上下文、历史编队、知识库页签；洞察/知识库类最低对比度 **4.41**（moyu-night 大字加粗门槛 3:1；正文均 ≥4.5），1440/1024/390 均无横向溢出。交互新增：两模式顶栏、六页签、当前默认只显示当前会话（无 Token 环图/无历史实例/网络 0 个归档节点）、显式历史账本才出现 665 轮+2 个环图+4 层注入+12 节奏+3 个归档网络节点、节点选中/Tokens 切换、切到另一会话先回对话再重读上下文、刷新保留页签、工作台往返、接口失败重试。
- **ask-conversation.browser.mjs**：退出码 0；**18 项交互 / 13 个对比度 case**，最低 **5.09**，0 errors / 0 writes；顶栏断言更新为两模式。
- **真实会话 E2E（`round7_final_shots.py`）**：`summary.json` `ok=true`，**20 张截图**，0 page errors / 0 console errors；会话数 **22 → 22**，`session_writes=[]`、无新建/删除会话；除只读 `/api/fs/exists` 探测外无业务写请求。核查：
  - 顶栏仅 `[AI 问答, 代码工作台]`；六页签 `[对话, 出处, 轨迹, 知识库 31, 上下文, 编队]`；右栏仍可见；
  - 选中真实会话「只回答一句话…」→ 上下文：标题/范围条/KPI 全是本会话：5 轮、3.3k 提问字符、3.1k 回答字符、57 次工具调用、174 条轨迹步骤；0 个历史环图，网络 0 个归档节点，作用域里没有 665 轮或 459 次历史运行；
  - 切真实会话「你好」→ 先回对话页签；顶部标题、范围条、KPI、空态全部切到「你好」的 3 轮 / 20 字 / 1.3k 字 / 0 工具 / 0 轨迹；切回「只回答一句话…」恢复 5 轮；
  - 显式「历史账本」：上下文 665 轮 / 68 工具步 / 660 注入轮 / 2.36M 注入字符 / 2 个环图；编队 8 个档案节点（当前主控 + 7 归档子 Agent）、459 次历史运行 / 136.4k tokens / 36 分 7 秒；点选归档的检索专员出现其档案明细（2 条消息、已归档至 `sub-ag-…`），Tokens 切换成功；
  - 刷新：当前仍为「只回答一句话…」对话的「上下文」页签（标题同前、范围仍为当前对话、顶栏仍 AI 问答）；
  - 工作台往返：代码工作台激活时右栏收起，回 AI 问答回对话页签并恢复右栏；
  - 1024/390 无横向溢出；390 上下文条 81px、六页签完整同排；移动端抽屉打开时主区 `inert=true`。
- **截图（`artifacts/docmind-conversation-tabs/`，均 2026-12-26 晚真实会话）**：
  - 桌面 1600×1000：`01` 当前对话上下文首屏 / `02` 当前对话下半屏（逐轮、边界说明、工具分布）/ `03` 切到「你好」的上下文 / `04` 历史账本上下文首屏 / `05` 历史 Token+耗时与注入分布 / `06` 当前对话编队 / `07` 历史编队时间线与档案网络 / `08` 历史编队选中归档节点档案与 Tokens / `09` 当前对话知识库页签与归属说明 / `10` 刷新后恢复当前对话上下文；
  - 平板 1024×768：`11`–`12` 当前上下文首屏/中段、`13` 当前编队、`14` 当前知识库；
  - 移动 390×844：`15`–`16` 当前上下文首屏/中段、`17`–`18` 当前编队首屏/中段、`19` 当前知识库、`20` 移动端会话/知识库抽屉。
- **数据说明**：本轮未改账本、未造数据。当前真实会话「只回答一句话…」没有该会话自己的 token 账本记录，因此当前上下文继续如实显示 0 / 131,072 tokens、0.0% 与等待实时快照；历史账本里的 665 轮 / 136.4k tokens 仍包含前几轮遗留的 fake / mock / stub 账本（来源在历史看板的模型来源里照旧披露），只在显式历史范围出现，不当作当前对话。


## 十二、第八轮：逐页评审后的收尾修复（2026-12-27）

> 评审结论：主线页面已统一、可用；明显短板集中在 `/trace` 的旧表格和当前对话单人编队的大空卡，另有聊天页滚动浮层压正文、设置导航分组难辨两处收尾项。

### 1. `/trace` 运行轨迹总览：表头遮挡 + 窄屏可读性

- **根因**：表格被包进 `overflow:auto` 的 `.table-scroll` 后，它成为 sticky 的滚动容器；`th{top:70px}` 把表头向下推 70px，首行（top 212）被表头（247–282）压住；页面滚动后表头又钻到顶部栏（0–60）后面。
- **桌面/平板**：
  - `.table-scroll` 改为独立纵向＋横向滚动卡片（`max-height:calc(100vh - 214px)`、`min-height:320px`、`overscroll-behavior:contain`），表头 `position:sticky; top:0` 相对自己的滚动容器吸附；表格 `min-width:1220px`，窄于表格时在卡片内横向滚动，页面本身不产生横向溢出。
  - 列宽与内容整理：`c-time / c-session / c-model / c-actions / c-token / c-total / c-result`；次级信息用 `.cell-sub`，错误用 `.err-line`；会话与错误文本可换行；token 缺失值按 0 显示；不再出现旧的 inline 颜色写法。
  - 761–1240px 显示「表格可左右滑动，查看完整列（含「结果」）」提示（`.table-hint`，仅在存在记录时显示）；空态/请求失败自动隐藏；≤760px 隐藏提示与 `thead`。
- **手机 ≤760px**：
  - 每行 `.table-scroll table` 转为带字段标签的卡片：`tbody tr{display:grid}`、字段 `td::before{content:attr(data-label)}`；时间/结果占首行，动作/会话/Token 占满行，模型/总耗时并排；含错误（`tr.has-error`）时「结果」占满整行，长错误不再挤在窄列；页头在手机改为静态（滚走），不再长期占视口；页面与卡片均无横向溢出。
  - 不伪造/改动账本数据：错误、0 token、`fake/x` 来源等仍按真实返回渲染；仅改进结构、样式与滚动方式。

### 2. 当前对话编队：单人主控态收紧

- **根因**：当前真实会话的花名册只有平台助手 1 个主控；原设计仍预留 250px 网络画布（实际只有中心节点），并在网络、右下详情、成员列表重复展示同一个平台助手，页面一半留白。
- **改法**（`ConversationFleet.vue`）：
  - 新增 `isSolo = 主控存在 && subs.length === 0`。单人态不再渲染 `.ins-conv-net-wrap` / SVG，改为 `.ins-solo-panel`：主控头像环 + 在线状态 + 唯一成员/消息数/最近活动 + 「0 子 Agent · 独立完成」徽标；下方四格摘要（对话轮次、对话消息、子 Agent 0、委派调用）与一段「独立完成 N 轮 / M 条消息、无协作分支；项目档案里的归档子 Agent 不画在这里」说明（带归档数）。
  - 单人态右侧卡标题改为「当前对话委派与协作」，不再渲染成员列表和 `.ins-agent-detail`，只保留当前会话委派树（节点/待处理/告警、限制、心跳）；平台助手不再出现三次。
  - 多子 Agent 时仍沿用原网络 SVG、成员列表、节点选中联动与详情卡；新增 `watch(subs.length)` 在数据刷新后重新居中网络。
  - 无成员记录、多成员、历史归档编队的口径不变；底部「当前对话之外的历史」提示条保留。

### 3. 聊天页「回到最新回答」不再压正文

- 原 `.jump-latest` 为 `.chat-stage` 内 `position:absolute; left:50%; bottom:14px`，滚动阅读时会盖在正文/代码块上。
- 改为独立占位条 `.jump-dock`（位于 `.chat-scroll` 与 `.composer-wrap` 之间、in-flow），按钮改为静态 pill；显示时把滚动区缩短，因此不再与正文相交。
- 收起时滚动区变高；新增 `watch(showJumpToLatest)`：若 `stick` 为真则在 `nextTick` 后补滚到真正的底部，避免收起后停在离底部 46px 处。点击后实测 `distance=0`、dock 节点数为 0；桌面/390 均验证按钮在滚动区下方、输入台之上。

### 4. 设置页侧栏分组

- **根因**：分组标题与条目同色同字号，且名为「模型与检索 / 运行时」的分组紧邻「模型」「运行与引擎」条目，整列看起来像 13 个并列入口。
- 重新分组（条目顺序随分组调整，功能不变）：**概览** → 用量与费用；**模型与智能体** → 模型 / 智能体 / 记忆；**连接与工具** → 网络搜索 / MCP；**运行环境** → 运行与引擎；**个性化** → 外观。
- 分组标题改为 10px 等宽加粗字 + 0.1em 字距 + 顶部细分隔线（首组除外），不可点击、不可选中；标签对浅底的对比度 5.11–5.63；1600×1000 下设置弹层高 720px、侧栏 643px 完整容纳，无滚动截断。

### 5. 主要修改文件

| 文件 | 说明 |
| --- | --- |
| `web/trace.html` | 静态轨迹总览：表头/独立滚动容器、列样式、平板提示、移动端卡片行与错误整行 |
| `frontend/src/ask/components/ConversationFleet.vue`、`frontend/src/ask/insights.css` | `isSolo` 单主控摘要卡、右侧委派卡去重、窄屏适配 |
| `frontend/src/ask/AskApp.vue`、`frontend/src/ask/ask-harness.css` | `.jump-dock` 占位条、静态按钮样式、收起时补滚到底 |
| `frontend/src/workbench/components/SettingsView.vue` | 设置侧栏分组重命名/重排与分组标题样式 |
| `frontend/tests/product-ui.browser.mjs` | 单主控摘要/去重断言、设置分组断言；新增 fixture 驱动的 `/trace` 桌面/平板/手机几何与卡片回归 |
| `frontend/tests/ask-conversation.browser.mjs` | 滚动按钮非遮挡几何、点击后精确回底与占位条收起断言 |
| `artifacts/page-fixes-20261227/` | 11 张修复后真实截图 + `summary.json`（仅本地验收、未入库） |

### 6. 验证（2026-12-27，生产构建 `web/` 已重建，后端 8000 在线）

- `npm run typecheck`、改动 Vue 文件 ESLint、`npm run build` 通过；`web/trace.html` 为静态文件，直接由后端读取。
- **Node 单测**：204/204 通过。**pytest**：`tests/test_insights_overview.py tests/test_api_routes.py tests/test_desktop_entry.py tests/test_frontend_node_tests.py` 28 passed。
- **product-ui.browser.mjs**：**64 cases / 19 interactions / 0 errors / 0 failures / 0 writes**；洞察/知识库类最低对比度仍 **4.41**。新增：
  - 单人编队：`.ins-solo-panel` 1、`.ins-solo-fact` 4、`.ins-net-main` 0、`.ins-member-row` 0、`.ins-agent-detail` 0；右卡为「当前对话委派与协作」且三项委派统计可读；
  - 设置：分组文本恰为 概览/模型与智能体/连接与工具/运行环境/个性化，8 个条目顺序与归属正确，分组不是按钮；
  - `/trace`：桌面表头与容器顶差 ≤2px、表头底 ≤ 首行顶；内部滚动 160px 后表头仍钉在 177–216；平板提示可见、`scrollWidth 1220 > clientWidth 982` 且无页面溢出；390 `thead` 隐藏、行 `display:grid`、结果宽 338 / 行宽 366、7 个字段标签齐全、长错误占满行、header static、无横向溢出。
- **ask-conversation.browser.mjs**：18 项交互 / 13 个对比度 case，最低 5.09，0 errors / 0 writes；新增滚动按钮几何断言（按钮顶 ≥ 滚动区底、按钮底 ≤ 输入台顶），点击后 `distance=0`、dock 消失。
- **真实页面 E2E（`round8_final_shots.py`）**：`summary.json` `ok=true`，**11 张截图**，0 page/console 错误，会话数 **22 → 22**，`session_writes=[]`；除只读探测 `POST /api/fs/exists` 外无写入。关键实测：
  - 1600 单人编队：网络卡/右卡均高 290px（优化前网络卡约 391px、内部大面积空画布），solo 摘要 211px；内容滚动高度 852px 与可视 852px 吻合（无内滚），下方历史提示正常；无横向溢出。
  - 聊天 dock：桌面按钮 740–772，滚动区底 734、输入台顶 780；移动按钮 565–597，滚动区底 559、输入台顶 605；点击后 `distance=0`、`dock=0`。
  - `/trace` 真实账本（200 行，58 条含错误）：桌面容器 176–962，表头 177–216，首行 216 起；内滚 320px 后表头仍 177–216；平板提示可见、`1220 > 982`、无页面溢出；390 表格卡片无横向溢出，行 12–378px、结果宽 338 / 行宽 366，header static；首屏错误行自 401px 起，长错误完整换行可读。
  - 设置：弹层 720px 高，侧栏 643px 无滚动；分组/条目/当前「外观」与测试一致；分组色 `#566665` 在主题浅底上对比度 5.11–5.63。
- **截图（`artifacts/page-fixes-20261227/`，全部为当前已构建版本 + 真实会话/账本）**：
  - 桌面 1600×1000：`01-fleet-solo-1600` 单人编队、`02-chat-jump-dock-1600` 滚动占位条、`03-chat-after-jump-1600` 回底收起、`04-settings-nav-1600` 设置分组、`07-trace-overview-desktop-1600` 首屏、`08-trace-overview-scrolled-1600` 表头吸附；
  - 手机 390×844：`05-fleet-solo-390` 单人编队、`06-chat-jump-dock-390` 滚动占位条、`10-trace-overview-mobile-390` 移动首屏、`11-trace-cards-mobile-390` 错行卡片；
  - 平板 1024×768：`09-trace-overview-tablet-1024` 横滑提示与表头。
- 本轮未改账本、未改 API 契约、未造数据；`/trace` 仍展示真实 200 行（含 `fake/x`、0 token 与 58 条错误），移动端首屏为真实统计。

## 十三、第九轮：手机设置、可信轨迹筛选与字号下限

> 评审结论：前两轮解决的层级与遮挡问题保持有效；本轮处理「手机设置导航实际破相」「/trace 把测试账本当真实概览」「小字过多」三项。工作台其他旧字号、账本数据清理不在本轮范围。

### 1. 手机设置：横向滚动竖排改为换行 pill

- **实测缺陷**：390×844 打开设置，旧 ≤600px 规则只把 `.sv-nav` 改为横向滚动，未处理换行与分组标题；8 个入口中文逐字竖排，激活的「外观」在 x=658–707，完全在视口外。
- **改法**（`workbench-redesign.css`）：≤600px 隐藏 `.sv-nav-group`，`.sv-nav` 改为 `flex-wrap:wrap` + `overflow:visible`；入口改为自动宽度的胶囊（`white-space:nowrap`、圆角 999px、min-height 36px、字号 11.5px）；≤360px 高度 34px、字号 11px、gap 5px；激活态用 accent-soft 底 + accent 文字 + 强调边框，不沿用桌面左侧竖线。桌面 ≥601px 分组布局不变。
- **键盘**：`SettingsView.vue` 增加 Escape 关闭（窗口 keydown，组件卸载移除）；关闭按钮、遮罩行为不变。问答顶栏齿轮与工作台齿轮共用同一组件。
- **实测**：390 弹层 366×720，8 项全在弹层内、两行（行高 36px）、外观默认高亮可见；320×720 八项两行全部可见、无横向溢出；390/320 切换模型/记忆/外观后激活项与面板标题同步；导航文字对比度采样 0 失败；桌面 1600 分组仍为概览/模型与智能体/连接与工具/运行环境/个性化。

### 2. /trace：默认可信来源 + 筛选/搜索 + 每页 50 条

- **数据事实（2026-12-27 真实账本）**：665 轮中真实模型仅 opencode 2 轮（均 401 失败、0 token）；测试/模拟 fake 520 + mock 90 + stub 2 = 612 轮（136,408 tokens、121 条错误）；未标注 51 轮。旧视图默认把它们合计成 665 轮/136,408 tokens。
- **后端**（`agent_trace.py`、`api_routes/misc.py`）：
  - `trace_source` 按 provider 分类：fake/mock/stub/test → test；空白 → unknown；其他 → real。只用于查询展示，不改账本。
  - 抽出 `_aggregate(rows)`，`summary()` 保持原契约；新增 `query_trace(source,result,q,page,page_size)`：source=all/real/unknown/test；result=all/ok(completed、verbatim)/issue(其余)；q 最长 80 字、大小写不敏感的字面子串，匹配 session_id、turn_id、provider、model；最新在前；每页默认 50（1–100），页码越界落末页，空结果 total_pages=0；source_counts 永远是全账本分布，summary 聚合筛选后的全部记录而非当前页。
  - `/api/trace` **只传 limit 时保持旧行为**（正序最近 N 条 + 全账本 summary，旧聊天/工作台/FlowCanvas 调用不受影响）；请求出现 page / page_size / source / result / q 任意一个新参数才进入查询模式。非法枚举回退 all，数值钳制。
- **/trace 页面**（`web/trace.html`）：
  - 顶部固定工具条：来源 tabs（真实模型 / 未标注 / 测试·模拟 / 全部账本，带全账本计数与 aria-pressed）；结果下拉（全部结果 / 正常完成 / 异常或未完成）；搜索框（300ms 防抖、Enter 立即、Esc 清空）；非默认筛选出现「重置筛选」。
  - **默认来源=真实模型**。范围说明常显：真实来源注明测试/模拟与未标注条数未计入；测试或全部来源用琥珀警示「上方指标包含测试数据，请勿当作真实用量」；补充结果/搜索命中条数。KPI、列表、分页全部取当前筛选响应。
  - 行内模型单元格加来源标签（真实模型 / 未标注 / 测试·模拟）；错误行仍由长错误展开。
  - 每页 50 条；底部「上一页 / 第 x / y 页 · 共 N 条 / 下一页」，≤760px 多页时在范围条下方额外显示顶部 pager，翻页后回到工具条顶部，不必先滚过 50 张卡片。
  - 空态区分「账本确实为空」与「当前筛选无匹配」；后者展示「查看全部账本」并重置 source/result/q。错误响应保留工具条、清空旧数据并可刷新重试；网络异常离线回退 3 条演示数据时禁用筛选/分页并保留示例标记。请求序号防止旧响应覆盖新筛选；自动刷新保留 source/result/q/page/page_size。
  - **令牌**：访问令牌由 localStorage 改为 sessionStorage（docmind.token）；首次读取旧 localStorage 令牌迁移到 sessionStorage 并移除旧键；不再写 localStorage。清空确认改为「将清空全部来源的账本（不受当前筛选限制），不可恢复。确定清空吗？」。
  - 版式：`.table-scroll` max-height 改为 calc(100vh - 432px)；工具条/来源标签/范围条/错误文字/分页字号 ≥11px；桌面表头 sticky、独立内滚不变，手机仍为卡片且错误整行。

### 3. 可读性字号下限

- **范围**：`insights.css`、`ask-harness.css`（六页签、知识库、顶栏、右栏共用组件），以及设置分组标签；不重排工作台其他旧字号、不改配色。
- `insights.css` 150 条 font-size 声明中 93 条 <11px（最小 8.5px）：全部提升到至少 11px（原 10.5→11.5 的标签保留稍大），删除 ≤700px 回缩到 11px 以下的覆盖。说明性正文（卡片说明、空态、范围条、上下文说明、边界列表、单控/协作说明、历史说明、错误提示等）统一 12px；KPI 辅助说明 11.5px、模型行 11.5px、更新时间 11.5px。
- 控件随字号调整：chip 26px、pill 22px、mini-stat 30px、toggle 30px、solo badge 26px、行内重试按钮 32px；角色分布列 18→24px（≤390 为 22px）；移动端会话统计改 2×2，避免四个 11px 标签挤在一行。
- **SVG 网络/图表**：节点标签 11.5→12.5px、副文 9.5→11px、节点字 16/19→17/20px；时间轴纵轴 9→11px、宽 44→52px（手机 50px）。历史账本网络用容器查询：卡片内容宽 <680px 时画布保持 760px 并显示「左右滑动可查看完整编队网络」，较宽卡片内自适应缩小；实测 390/1024/1600 节点文字两两重叠 0。
- `ask-harness.css` 的 13 条 <11px 声明全部提升：顶栏徽标/页签计数/侧栏徽标/rail 标题/知识库范围说明等；对应高度 17→20、20→22、16→19px 等。`.kn-scope-note > div` 基准与 ≤920px 均 12px。设置分组标题 10→11px，分组对比度仍通过。
- 字号守卫并入 `frontend/tests/insightsFormat.test.mjs`（该文件已引用生产模块，符合前端生产引用守卫）：静态断言两份 CSS 无 <11px 声明、正文规则/知识库说明 ≥12px、分组标签 ≥11px、网络标签与 760px 画布存在；/trace 不再 localStorage.setItem、令牌只写 sessionStorage。

### 4. 修改文件

| 文件 | 说明 |
| --- | --- |
| `frontend/src/workbench/workbench-redesign.css`、`SettingsView.vue` | 手机换行胶囊导航、分组隐藏与激活态；Escape 关闭；分组标签 11px |
| `agent_trace.py`、`api_routes/misc.py` | 来源分类、共享聚合、筛选/搜索/分页查询；旧 limit 契约不变 |
| `web/trace.html` | 默认真实来源、工具条、范围说明、来源标签、分页/手机顶部 pager、空态/错误/离线、sessionStorage 令牌 |
| `frontend/src/ask/insights.css`、`ask-harness.css` | 字号下限、正文 12px、控件/网格自适应、网络 760px 容器查询 |
| `tests/test_trace_query.py` | 新增：分类/筛选/搜索/分页/非法参数/空态/API 双模式/清空/旧契约 9 项 |
| `frontend/tests/product-ui.browser.mjs` | 手机设置 390/320、真实性/搜索/分页/自动刷新保持筛选/空态/错误/离线、平板 1024、手机顶部翻页与字号审计 |
| `frontend/tests/insightsFormat.test.mjs` | 并入字号/令牌静态守卫 3 项（原 5 项 → 8 项） |
| `artifacts/page-fixes-r9-20261227/` | 21 张真实构建截图 + summary.json（仅本地验收） |

### 5. 验证（2026-12-27，生产构建已重建，后端 8000 在线）

- **静态/单测**：`npm run typecheck`、`npx eslint src/workbench/components/SettingsView.vue`、`npm run build`、`py_compile` 通过；**Node 207/207**（原 204 + 并入 3 条守卫）；**pytest 103 passed**（trace_query、agent_trace、cache_display、pricing_state、insights_overview、api_routes、desktop_entry、frontend_node_tests；1 条 pynvml FutureWarning，无失败）。
- **product-ui.browser.mjs**：**64 cases / 21 interactions / 0 errors / 0 failures / 0 writes**，最低对比度 **4.41**（设计大字阈值）。新增结果：
  - 手机设置：390/320 均 8 项在弹层内、nowrap、高 36/34px、字号 ≥11px、无裁切；外观默认激活且可见；分组全部 display:none；切模型/记忆/外观后面板标题同步；Escape 关闭；问答与工作台入口均通过；新增导航对比度采样 0 失败。
  - /trace（夹具 61 条 = 真实 1 + 未标注 2 + 测试 58，测试含最新错误）：默认真实 1 条/0 token/1 错误，真实范围说明与计数正确；切测试 50 条/2 页、token 435、错误 1，第二页 8 条；来源/结果（异常 3 条）/搜索/空态 CTA/重置均按接口返回；自动刷新请求保留 source=test&page=2；401/长错误卡片、空态与离线演示恢复通过；确认文案包含「全部来源」「不受当前筛选限制」；旧令牌迁移到 sessionStorage 后 localStorage 为 null。
  - 桌面：50 行时表格容器内滚，表头贴顶（差 ≤2px）且不压首行，滚动 160px 后表头仍钉住；平板 scrollW 1220 > clientW 982 且有提示；手机真实错误卡结果占满整行、7 字段标签齐全，测试来源顶部 pager display:flex、来源/结果/搜索/上下页触控高度 ≥36px，下一页后回到列表顶部。
  - 字号审计：7 个问答皮肤 ×3 宽度（ask 21 cases）与 3 皮肤洞察/知识库 cases **typeMin=11、bodyMin=12、0 违规**。工作台旧概览区仍有 9–10px 小字（既有遗留，不属本轮三个范围，报告保留原始采样）。
- **ask-conversation.browser.mjs**：18 项交互 / 13 个对比度 case、最低 **5.09**、0 errors / 0 writes；字号/徽章高度调整未影响消息、引用、停止与断流交互。
- **真实页面 E2E（`r9_final_e2e.py`，`artifacts/page-fixes-r9-20261227/summary.json`）**：**ok=true、21 张截图、0 page/console errors、会话 22→22、writes=[]**（只读 POST /api/fs/exists 已排除，不产生会话语义写入）。关键数据：
  - /trace 真实账本：默认真实模型 2 条、0 token、2 错误；计数真实 2 / 未标注 51 / 测试·模拟 612 / 全部 665；切测试后第一页 50 条，分页 1/13、共 612 条；桌面容器 top 317→bottom 885、clientH 566 < scrollH 4296、无页面横向溢出；平板 clientW 982 / scrollW 1220 且提示可见；手机顶部 pager display:flex、第 1/13 页；点下一页后回到工具条 top 12、范围条 top 143、仍 50 条/页、无横向溢出。
  - 手机设置 390：弹层 12–378，8 项两行全部在范围内，外观默认激活；320：8 项全部在范围内，外观激活，无横向溢出。
  - 真实洞察/知识库页面可见文字最小字号 **11px**、说明正文最小 **12px**；390 历史编队网络 16 个文字框重叠 **0**、画布 764 / 视口 320 / 横滑提示为 flex。
- **截图索引**：桌面 1600：01 当前上下文、02 历史上下文、03 历史编队网络、04 单控编队、05 知识库、06 设置、07 /trace 真实来源、08 测试来源、09 空筛选、09b 上下文下半屏；手机 390：10 当前上下文、11 单控编队、12 历史编队网络、13 知识库、14 设置默认、15 设置切模型、16 /trace 真实来源、17 测试来源、18 测试第 2 页；平板 1024：19 /trace 测试来源；320：20 设置默认。
- **遗留说明**：本轮未删除/改写账本数据；测试/模拟记录仍可经来源筛选查看。自动刷新测试用 route 夹具记录查询参数验证，不调用真实模型。工作台其他旧字号、轨迹内页（对话「轨迹」页签）不在本轮范围。

## 十四、第十轮：工作台概览字号、手机顶栏与可折叠执行轨迹等收尾

> 这一轮处理第九轮遗留清单：工作台概览旧 9–10px 字号、手机双顶栏过高、对话内「轨迹」全部展开、上下文中已结束轮次的 Token 快照与生成中自动刷新、主控 + 3 子 Agent 夹具、出处空态、右栏零轮空会话、键盘/触控与 CSS/性能预算。旧会话没有被补造历史用量，也没有删除或改写账本/历史正文。

### 1. 工作台概览字号与手机顶栏压缩

- **概览字号**（`OverviewView.vue` scoped 回退值 + `workbench-redesign.css` 基线 + `workbench-harness.css` harness 覆盖）：
  - 旧回退 9–10px 的标签提升到 11px；主标题说明/区块标题/主导 CTA/任务行 12px，首步编号 11px、首步标签 12px/11px；工具说明 11px。删掉 `workbench-redesign.css` 早先那组已被「Project overview」完整覆盖的 compact 标签规则，避免两份基线互相打架。
  - 实测四档配色（浅色/观测舱/墨屿纸感/墨屿夜航）1440、墨屿 1024/390、以及 1440×600 短屏共 7 个工作台 cases：**可见文字最小 11px、typeViolations=0、bodyViolations=0、无横向溢出、对比度失败 0**。
- **手机双顶栏**（全局 `.tnav` + 工作台 `.wb-topbar`）：
  - 统一壳在工作台模式 ≤920px：全局导航从「品牌/工具一行 + 模式一行」压成单行：只留品牌图标（≤520px 隐藏 DocMind 字标与知识问答徽标，链接仍保留 `aria-label="DocMind：回到 AI 问答"`）、AI 问答/代码工作台双模式、导航抽屉与设置。Ask 专用的平台助手/子 Agent/记忆/新对话/分隔符隐藏（切回 AI 问答恢复）。保持 3 组同高居中、无裁剪。
  - 工作台顶栏 ≤900px（harness 与其余配色同几何）：项目/视图/更多一行 + 搜索一行，行高 32px；padding 8→5、gap 8→5。390×844 实测全局导航 **51px**（原 96px）、工作台顶栏 **82px**（原 95px），合计 **133px**（原 191px，减少 **58px / 30.4%**）；320 与 768 同步测量无溢出。
  - 390 测试断言：导航/顶栏高度 ≤54/84、合计 ≤136；可见的 brand/modes/right 三组顶部差 ≤4px；模式按钮高 ≥32px；工作台覆盖主区宽度下限仍通过。

### 2. 对话内「执行轨迹」：按轮折叠、失败/工具筛选

- **默认折叠**：最近一轮默认展开，其余轮折叠；轮头由静态 header 改为整行 `button.trace-turn-toggle`，带 `aria-expanded` 与 `aria-controls`。折叠轮只渲染标题摘要、**不渲染步骤 DOM**；折叠态问题限两行（完整问题在 `title` 与展开后可见），长提示词不再把历史卡片撑成多屏。实测真实历史会话 5 轮 / 174 步骤：初始只渲染最近一轮 **7** 个步骤、4 轮折叠（第九轮前为 174 个全部展开）。
- **筛选**：工具条含「全部 / 仅失败 / 仅工具」三段（`aria-pressed` 同步）与「全部展开 / 全部收起」；当前匹配数与涉及轮数由 live 状态行说明。切筛选自动展开匹配轮并清空手动展开集合，切回全部恢复「仅最近一轮」。
- **失败判定与消息渲染同口径**：observation 优先结构化的 `ok`，缺省才看行首失败签名；其余步骤先剔除「失败请求 +N / console 错误 +N」计数短语再扫描。只有 error 级算失败；重复调用拦截、反思的「重试/换思路」等警告不混入「仅失败」。日志正文中段出现「失败」不会误标。
- **空态与切换**：筛选无匹配显示说明 +「查看全部步骤」按钮；切换会话重置筛选与折叠集合；新增轮次回到默认折叠策略。
- **无障碍/触控**：手机工具筛选高 38px、展开/收起高 36px、轮头整行可点；筛选空态、错误标记、未展开轮无冗余 DOM。页签导航补 WAI-ARIA 方向键/Home/End 支持（原已有 roving tabindex）：`ArrowRight/Down` 下一项、`ArrowLeft/Up` 上一项、`Home/End` 首尾，并激活页签。
- **测试夹具**：3 轮 16 步骤、工具 8 条、结构化失败 1 条（含一个成功读取日志里出现「失败」的反例和计数短语）。1440/390 验证默认 DOM 4 步、展开 11/16 步、仅失败 1 步/1 轮、仅工具 8 步/3 轮、全部展开 16、全部收起 0、切回全部回到最近轮；切换会话重置；无失败会话空态与重置；桌面与手机无横向溢出。

### 3. 逐轮上下文用量快照与生成中自动刷新

- **落盘（`sessions.py`、`agent.py`）**：
  - 新增 `_clean_usage_snapshot` 白名单：`used_tokens, context_window, prompt_budget, percent, level, history_tokens, compact_trigger_tokens, compact_percent`。只接受整数/百分比并按范围钳制，**绝不保存 user/assistant 正文、工具参数、错误文本或提示词**；used 与 window 都为 0 时视为无快照。
  - `_save_unlocked._ser` 写入 `turn["usage"]`；后续 Agent 重写历史不再携带旧轮 usage 时，按 `turn_id` / 内容签名从盘上继承，归档轮次同样保留。旧文件没有 `usage` 时原样省略，不补造。
  - 正常成功收尾 `_shell_compact_after`：先按与最终 context 事件同一口径算出收尾后的 `last_context`（含压缩后的回落），写入最新轮 `_stamp_turn_usage`，再统一 `sessions.save`。失败/中断/无 session 不写用量；不改变 SSE context 事件次数与顺序契约（既有 2 次事件测试通过）。
- **读取（`api_routes/misc.py`、`insights.ts`）**：
  - 概览的 `session.latest_token_turn` 优先取**当前会话自己**最近一轮带快照的回合：`usage_source="turn_snapshot"`，并返回 `context_window, prompt_budget, percent, history_tokens, compact_trigger_tokens, compact_percent, level`。旧会话无逐轮快照时，才回落到本会话自己的 trace 账本 token 回合（`usage_source="ledger"`）；没有则 null。绝不借用其它会话账本或估算。
  - `conversation.by_turn[]` 对带快照的轮次附加 `context_used_tokens / context_window / context_percent / compact_percent`；无快照轮次省略字段。
- **展示（`ConversationContext.vue`、`ContextInsights.vue`）**：
  - 收尾保存的快照显示「已保存用量」徽标与时间、`已用 N / 窗口 M tokens`、预算占用、压缩线；生成中实时快照仍优先。旧账本回落仍标「账本最近回合」；既无快照也无本会话账本时显示「等待实时快照」并明确「历史轮次没有保存用量快照……不估算、不补造旧轮数字」。
  - 已存在旧历史会话（例如现有问答记录）没有逐轮快照，保持诚实等待态；下一轮成功作答完成即开始保存。示例夹具验证从 4%→9% 的新快照自动出现。
- **自动刷新（`InsightsPane.vue`、`AskApp.vue`）**：
  - 新增可选 `generating`（来自 `sending`）。生成中每 4 秒静默重读概览；实时 `liveContext` 到达时 450ms 防抖补读；收尾后 600ms 再补读一次，保证刚保存的用量快照已落盘。范围条显示「生成中自动更新」。
  - 静默刷新不置「刷新中…」、不禁用刷新按钮、不抢滚动焦点；请求序号仍保持「后发胜出」。组件卸载清理 interval/timeout；页面隐藏时跳过并把刷新标记挂起，`visibilitychange` 回到可见立即补读（避免后台完成时漏掉终态快照）。
  - 浏览器夹具用 6.2 秒慢响应验证：生成中概览调用在终态前已增加、按钮未禁用、仍显示旧快照 4%；响应结束后无需手点自动变成 9%。旧会话无快照夹具验证「等待实时快照」文案且不出现「已保存用量」。

### 4. 主控 + 3 子 Agent 当前对话编队夹具

- 现有真实历史窗口大多只有单主控；本轮在既有隔离 `insightsFixture` 上派生 `makeMulti`：当前花名册 = 平台助手 + 检索/评审/实现 3 个子 Agent；委派树 4 节点（含 1 待处理）；成员数、消息数、委派次数与节点数互相一致。
- 1440 / 1024 / 390 三宽度验证：
  - 不出现单控摘要；网络为 1 主控 + 3 子节点，成员列表 4 行；KPI 为 Agent 4（主控 1·子 Agent 3）、子 Agent 3、委派节点 4、委派调用 3。
  - 4 个网络标签都在 760×380 SVG 内且两两不重叠（`getBBox` 实测）；页面无横向溢出。
  - 点第一个子节点：仅 1 个节点选中、主控取消选中，详情显示「检索专员 · 本会话A / 当前对话子 Agent / 2 条消息」，成员行同步；点成员「实现专员 · 本会话C」详情显示 3 条消息。
  - 390：网络卡片内部横滑且初始居中于主控；**新增可见提示「左右滑动查看完整编队网络（中央主控，两侧子 Agent）」**（原先只有历史账本网络有提示，当前多 Agent 网络横滑时无提示，本轮补齐）；实测范围按钮高 ≥34、刷新 ≥36、成员行 ≥44px。原有单人夹具仍保持紧凑单控卡，不画单人网络。

### 5. 其余小项与性能预算

- **右栏隐藏零轮空会话**：`refreshSessionList` 只保留 `turns > 0` 的 `ask-* / web-*`；新开未提问的空白会话不再占会话记录与计数（数据库/磁盘记录不删除）。夹具 18 条有内容 + 2 条零轮占位（ask/web）；右栏显示 18、零轮标题不出现。
- **出处空态**：说明已检查轮数、无文件引用/无产物的轮数，或明确未通过 `/api/fs/exists` 核验的路径数；提供「回到对话继续追问（或去发起提问）」与「查看上下文统计」两个入口，并说明「工具读过但没写进回答的文件不计入出处，可在轨迹回放」——引用只取回答正文的路径:行号与产物，不把工具访问记录冒充引用。移动端按钮高 40px。
- **触控与 ARIA**：手机问答顶栏图标 32→36px（≤360 为 32；工作台紧凑模式为 34px 两键），Ask 模式切换 34px、会话子页签 29–30→34px；洞察范围按钮 ≥34px、刷新 ≥36px、成员行 ≥44px、洞察 toggle ≥36px。触控目标未强推全部 44px 是因为 390 宽下六个页签与整排图标会挤成多行；优先保证可点高度与不溢出，并保留原有 aria-label / aria-pressed / aria-expanded。
- **CSS 去重**：移除 `workbench-redesign.css` 已被后续项目概览段完整覆盖的旧 compact 概览规则；移除 `insights.css` 在 ≤880/≤700 重复的 `.ins-net-inner / .ins-net-swipe` 定义，由基础规则 + 容器查询统一接管；概览 scoped 回退值与两个全局层对齐为同一套 11/12px 基线。
- **性能预算**：新增 `frontend/scripts/perf-budget.mjs`，`npm run build` 最后一步与 `npm run perf:budget` 都执行。
  - 当前实测（gzip level 9）：首屏 JS **271,973 B raw / 99,127 B gzip**，首屏 CSS **529,110 B raw / 156,973 B gzip**，合计 **256,100 B gzip**；最大 JS 单块 vendor-model-viewer 1,072,428 B，最大 CSS 单块 vendor-misc 303,930 B。
  - 预算：首屏 JS raw/gzip ≤300,000/108,000 B；CSS ≤580,000/170,000 B；合计 gzip ≤278,000 B；单 JS 块 raw ≤1,200,000 B；单 CSS 块 raw ≤400,000 B。超限构建失败并列出项；脚本只读构建产物、不触网。模型查看器/CodeMirror/右侧栏等懒块不计入首屏总量，只受单块上限约束。

### 6. 修改文件

| 文件 | 说明 |
| --- | --- |
| `frontend/src/ask/AskApp.vue`（右栏沿用现有 AskSidebar 渲染） | 轨迹折叠/筛选/失败判定、页签键盘导航、证据空态、右栏零轮过滤、InsightsPane generating |
| `frontend/src/ask/InsightsPane.vue`、`ConversationContext.vue`、`ContextInsights.vue`、`ConversationFleet.vue` | 生成中静默刷新与可见性补读、逐轮快照/等待态文案、多 Agent 手机横滑提示 |
| `frontend/src/ask/ask-harness.css`、`insights.css` | 轨迹工具条/折叠/失败样式、证据空态、触控目标、去重 |
| `frontend/src/workbench/components/OverviewView.vue`、`workbench-redesign.css`、`workbench-harness.css` | 概览 11/12px 基线、手机单行导航与紧凑顶栏、去重 |
| `frontend/src/workbench/api/insights.ts` | `InsightTokenTurn` / 逐轮 context 可选字段类型 |
| `sessions.py`、`agent.py`、`api_routes/misc.py` | 白名单 usage 快照、继承与收尾落盘、概览优先读取与账本回落 |
| `frontend/scripts/perf-budget.mjs`、`frontend/package.json` | 首屏/单块体积预算并接入 build |
| `tests/test_context_usage.py`、`tests/test_insights_overview.py` | 新增白名单/继承/Agent 收尾落盘、快照优先/账本回落/无正文泄漏测试 |
| `frontend/tests/product-ui.browser.mjs` | 慢响应自动刷新、快照/等待态、多 Agent 3 宽度、证据空态/零轮隐藏、轨迹折叠筛选与键盘、触控/字号/小字断言；夹具支持 extra/慢响应 |
| `docs/harness-ui-redesign.md` | 本节 |

### 7. 验证（2026-12-27，生产构建已重建；后端 8000 在线）

- **前端静态**：`npm run build`（vue-tsc + tsc + Vite + 性能预算）通过；`npx eslint` 对本轮改动的六个 Vue 组件通过；Node 单测 **207/207**；性能预算通过（见上）。
- **后端**：`py_compile` 通过；pytest 13 个相关模块（context_usage、insights_overview、trace_query、agent_trace、turn_trace_persistence、session_archive_full_history、chat_stream_contract、api_routes、pricing_state、cache_display、desktop_entry、frontend_node_tests、workflow_chat_stream）**162 passed，1 warning**（pynvml FutureWarning，无失败）；新增用例验证了快照字段白名单/钳制、跨 save 继承、Agent 收尾写入、概览优先/回落与无 prompt 泄漏。
- **product-ui.browser.mjs**：**64 cases / 29 interactions / 0 errors / 0 failures / 0 writes**，最低对比度 **4.41**，`typeViolations=0 / bodyViolations=0`；四档配色与三宽度的 7 个工作台 cases 均最小字号 11px、无横向溢出。第九轮 `/trace` 盒、设置、知识库等原有用例全部继续通过。
- **ask-conversation.browser.mjs**（临时 Vite 5174 夹具，测试后已关闭）：组件回放 6 + 页面 1，交互 **18**，对比度 **13** cases、最低 **5.09**，0 errors / 0 writes；触控字号/顶栏调整未影响真实 AskMessage 消息、引用、停止/断流交互。
- **真实历史页面只读探针**（`r10_trace_probe.py`，只切会话/页签与读取）：5 轮 / 174 步骤 → 初始 4 轮折叠、仅渲染最近轮 **7** 个步骤；工具条计数 全部 174 / 仅失败 11 / 仅工具 134；390 与 1440 页面无横向溢出、无 pageerror、无写请求；真实手机截图`.tmp/dsh-redesign/r10-real-trace-390.png` 仅本地验收。既有历史轮次没有快照，当前上下文卡继续显示等待态，未补造历史数字。
- **本地验收截图**（`artifacts/shots`，构建/测试产物未入库）：`product-trace-fold-1440/390.png`、`product-context-saved-usage.png`、`product-fleet-multi-1440/1024/390.png`、`product-evidence-empty.png`、`product-context-waiting.png`；测试夹具在慢响应/筛选/3 子 Agent 场景中均不调用真实模型、不写后端；浏览器验收产生的 4 个零轮占位已按精确 ID 清理；真实会话总数 26→22，既有 22 条保持不变（其中 20 条旧零轮记录只是不再显示在右栏，不删除历史文件）。
- **范围说明**：工作台除概览外的状态栏/对话台仍有其他组件自带的小字或工具控件；本轮只把概览读数与统计字号拉到与洞察同一基线，没有做全站重排。历史旧轮用量不回填；错误/中断回合没有可信收尾用量时不写快照。CSS 去重以冲突/重复覆盖为主，没有合并全部皮肤样式表。
