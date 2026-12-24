<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import RegionHomeView from './RegionHomeView.vue'
import { demoMode } from '../composables/demo'
import { useWorkbench } from '../composables/workbench'
import { appEvents } from '../eventBus'
import { getProjectId, projectApi, taskApi } from '../api'

const {
  tree, recentFiles, openRecent, openSymbolMap,
  openRegionMap, openChanges,
} = useWorkbench()

const projects = ref<{ project_id: string; name: string; root: string }[]>([])
const tasks = ref<{ id: string; title: string; status: string }[]>([])
const projectRoot = computed(() => tree.value?.code_root || '')
const regionsEnabled = computed(() => demoMode.value || !!tree.value?.regions_enabled)
const noProject = computed(() => !demoMode.value && !projectRoot.value)
const hasRecentWork = computed(() => tasks.value.length > 0 || recentFiles.value.length > 0)
const rootStatus = ref<Awaited<ReturnType<typeof projectApi.codeRootStatus>> | null>(null)
const rootStatusError = ref('')

function normalizePath(path: string) {
  return path.replace(/\\/g, '/').replace(/\/+$/, '')
}

const currentProjectName = computed(() => {
  if (demoMode.value) return '示例游戏项目'
  const root = normalizePath(projectRoot.value)
  if (!root) return '尚未打开项目'
  const project = projects.value.find((p) => p.project_id === getProjectId() && normalizePath(p.root) === root)
  return project?.name || root.split('/').pop() || projectRoot.value
})

watch([projectRoot, demoMode], async ([root, isDemo], _previous, onCleanup) => {
  let active = true
  onCleanup(() => { active = false })
  tasks.value = []
  projects.value = []
  rootStatus.value = null
  rootStatusError.value = ''
  if (!root || isDemo) return
  const projectId = getProjectId()
  await Promise.all([
    projectApi.list().then((r) => {
      if (active && projectId === getProjectId()) projects.value = r.projects || []
    }).catch(() => { /* 项目名回退为目录名。 */ }),
    taskApi.list().then((r) => {
      if (!active || projectId !== getProjectId()) return
      tasks.value = (r.tasks || []).slice(-5).reverse().map((t) => ({
        id: String(t.id ?? ''),
        title: String(t.title ?? '未命名任务'),
        status: String(t.status ?? ''),
      }))
    }).catch(() => { /* 没有任务时保持空白，不展示示例数据。 */ }),
    projectApi.codeRootStatus().then((status) => {
      if (active && projectId === getProjectId()) rootStatus.value = status
    }).catch((error: Error) => {
      if (active) rootStatusError.value = error.message || '检索目录核对失败'
    }),
  ])
}, { immediate: true })

const TASK_STATUS_LABELS: Record<string, string> = {
  pending: '待执行', running: '执行中', active: '执行中', completed: '已完成',
  completed_unverified: '待验证', done: '已完成', ok: '已完成', failed: '失败',
  blocked: '阻塞', cancelled: '已取消',
}
const taskStatusLabel = (status: string) => TASK_STATUS_LABELS[status] || status

function focusChat(q?: string) {
  appEvents.emit('docmind:focus-chat', { q })
}
function openProjectMenu() {
  appEvents.emit('docmind:open-project-menu')
}
function showSymbolMap() {
  if (demoMode.value || noProject.value) return
  openSymbolMap()
}
function showChanges() {
  if (demoMode.value || noProject.value) return
  openChanges()
}
</script>

<template>
  <div class="ov" :class="{ 'ov-blank': noProject }">
    <div class="ov-inner">
      <header class="ov-page-head">
        <div class="ov-page-head-copy">
          <p v-if="!noProject" class="ov-eyebrow">{{ currentProjectName }}</p>
          <h1>{{ !noProject && hasRecentWork ? '继续工作' : '开始工作' }}</h1>
          <p class="ov-sub">{{ noProject ? '选择本地目录作为工作区，或直接在下方描述目标让 AI 帮你分析。' : '从文件树打开代码，或在下方直接描述目标。' }}</p>
        </div>
        <button type="button" class="ov-primary" @click="focusChat()">
          询问 AI
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
            <path d="M3 7h8M8 4l3 3-3 3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </button>
      </header>

      <p v-if="rootStatusError" class="ov-alert ov-alert-error" role="alert">
        检索目录核对失败：{{ rootStatusError }}
      </p>
      <template v-else-if="rootStatus">
        <p v-if="!rootStatus.effective" class="ov-alert ov-alert-error" role="alert">
          尚未设置生效的检索目录，AI 可能无法读取当前项目。
        </p>
        <p v-else-if="rootStatus.mismatch_top_vs_project" class="ov-alert ov-alert-warning" role="alert">
          检索目录与当前项目不一致，可能读到旧项目。请检查设置。
        </p>
      </template>

      <div class="ov-grid">
        <section class="ov-panel ov-work" aria-label="最近工作">
          <template v-if="noProject">
            <div class="ov-empty">
              <span class="ov-empty-mark" aria-hidden="true">
                <svg width="22" height="22" viewBox="0 0 22 22" fill="none">
                  <path d="M2 6a1 1 0 0 1 1-1h6l2 2h8a1 1 0 0 1 1 1v10H2V6Z" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>
                </svg>
              </span>
              <h2>先打开一个项目</h2>
              <p>选择本地目录，即可浏览文件、理解代码并继续开发。也可以从顶部项目菜单打开（Alt+P）。</p>
              <button type="button" class="ov-cta" @click="openProjectMenu">
                选择项目文件夹
                <svg width="13" height="13" viewBox="0 0 13 13" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M2.5 6.5h8M7 3l3.5 3.5L7 10"/>
                </svg>
              </button>
            </div>
          </template>
          <template v-else-if="!hasRecentWork">
            <div class="ov-empty">
              <div class="ov-first-copy">
                <span class="ov-first-mark" aria-hidden="true">
                  <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">
                    <path d="M4 3.5h8l4 4v9H4zM12 3.5v4h4M7 11h6M7 14h4" />
                  </svg>
                </span>
                <div>
                  <h2>从项目上下文开始</h2>
                  <p>最近工作会自动保存在这里。先选一个方向，AI 会结合当前项目代码回答并附上文件依据。</p>
                </div>
              </div>
              <div class="ov-first-actions" aria-label="开始项目分析">
                <button type="button" class="ov-first-action" @click="focusChat('请梳理当前项目的目录结构，指出入口文件、核心模块和主要依赖，并引用对应文件。')">
                  <span class="ov-first-index">01</span>
                  <span class="ov-first-label"><strong>了解项目结构</strong><small>入口、目录与核心模块</small></span>
                  <svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8h9M8 4l4 4-4 4" /></svg>
                </button>
                <button type="button" class="ov-first-action" @click="focusChat('请从当前项目中找到主要运行流程，按调用顺序解释它如何工作，并引用关键文件和行号。')">
                  <span class="ov-first-index">02</span>
                  <span class="ov-first-label"><strong>追踪关键流程</strong><small>从入口到主要调用链</small></span>
                  <svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8h9M8 4l4 4-4 4" /></svg>
                </button>
                <button type="button" class="ov-first-action" @click="focusChat('请基于当前项目代码找出最值得优先检查的三个风险点，说明影响并引用文件位置。')">
                  <span class="ov-first-index">03</span>
                  <span class="ov-first-label"><strong>检查潜在风险</strong><small>结合代码依据说明影响</small></span>
                  <svg viewBox="0 0 16 16" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 8h9M8 4l4 4-4 4" /></svg>
                </button>
              </div>
            </div>
          </template>
          <template v-else>
            <section v-if="tasks.length" class="ov-section" aria-labelledby="ov-tasks-title">
              <header class="ov-section-head">
                <h2 id="ov-tasks-title">最近任务</h2>
                <span>{{ tasks.length }} 条</span>
              </header>
              <ul class="ov-task-list">
                <li v-for="(task, index) in tasks" :key="task.id || index" class="ov-task">
                  <span class="ov-task-dot" aria-hidden="true" />
                  <span class="ov-task-title" :title="task.title">{{ task.title }}</span>
                  <span v-if="task.status" class="ov-task-status">{{ taskStatusLabel(task.status) }}</span>
                </li>
              </ul>
            </section>
            <section v-if="recentFiles.length" class="ov-section" aria-labelledby="ov-recent-title">
              <header class="ov-section-head">
                <h2 id="ov-recent-title">最近打开</h2>
              </header>
              <ul class="ov-recent-list">
                <li v-for="file in recentFiles.slice(0, 5)" :key="file.path">
                  <button type="button" class="ov-recent-item" :title="file.path" @click="openRecent(file.path)">
                    <span class="ov-recent-name">{{ file.name }}</span>
                    <span class="ov-recent-dir">{{ normalizePath(file.path).split('/').slice(0, -1).join('/') || '根目录' }}</span>
                  </button>
                </li>
              </ul>
            </section>
          </template>
        </section>

        <aside class="ov-panel ov-tools" aria-label="项目工具">
          <header class="ov-section-head">
            <h2>项目工具</h2>
          </header>
          <button type="button" class="ov-tool" :disabled="demoMode || noProject" @click="showSymbolMap">
            <span class="ov-tool-glyph" aria-hidden="true">
              <svg width="15" height="15" viewBox="0 0 15 15" fill="none" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round">
                <path d="M5 3 2 7.5 5 12M10 3l3 4.5-3 4.5M8.2 2.5 6.8 12.5"/>
              </svg>
            </span>
            <span class="ov-tool-copy"><b>代码地图</b><small>查看符号与调用关系</small></span>
            <span class="ov-tool-arrow" aria-hidden="true">
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 6.5h8M7 3l3.5 3.5L7 10"/></svg>
            </span>
          </button>
          <button type="button" class="ov-tool" :disabled="demoMode || noProject" @click="showChanges">
            <span class="ov-tool-glyph" aria-hidden="true">
              <svg width="15" height="15" viewBox="0 0 15 15" fill="none" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round">
                <path d="M2.5 4.5h4M4.5 2.5v4M9 10.5h3.5"/>
              </svg>
            </span>
            <span class="ov-tool-copy"><b>查看改动</b><small>检查未提交的修改</small></span>
            <span class="ov-tool-arrow" aria-hidden="true">
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 6.5h8M7 3l3.5 3.5L7 10"/></svg>
            </span>
          </button>
          <button type="button" class="ov-tool" :disabled="noProject" @click="openRegionMap">
            <span class="ov-tool-glyph" aria-hidden="true">
              <svg width="15" height="15" viewBox="0 0 15 15" fill="none">
                <rect x="2" y="2" width="4" height="4" stroke="currentColor" stroke-width="1.1"/>
                <rect x="9" y="2" width="4" height="4" stroke="currentColor" stroke-width="1.1"/>
                <rect x="2" y="9" width="4" height="4" stroke="currentColor" stroke-width="1.1"/>
                <rect x="9" y="9" width="4" height="4" stroke="currentColor" stroke-width="1.1"/>
              </svg>
            </span>
            <span class="ov-tool-copy"><b>分区管理</b><small>约定 AI 的修改范围</small></span>
            <span class="ov-tool-arrow" aria-hidden="true">
              <svg width="13" height="13" viewBox="0 0 13 13" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 6.5h8M7 3l3.5 3.5L7 10"/></svg>
            </span>
          </button>
        </aside>
      </div>

      <RegionHomeView v-if="regionsEnabled" />
    </div>
  </div>
</template>

<style scoped>
.ov {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow: auto;
  background: var(--bg);
  color: var(--text);
  container-type: inline-size;
  display: flex;
  flex-direction: column;
}
.ov-inner {
  width: min(100%, 1120px);
  margin: 0 auto;
  padding: 24px 28px 36px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}
/* 空态（未选项目）：内容很短，顶对齐会在下方留出 60% 的纯空白；
   垂直居中让「开始工作」成为视觉重心。有内容时仍顶对齐。 */
.ov-blank .ov-inner { margin-top: auto; margin-bottom: auto; }
.ov-page-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.ov-page-head-copy { min-width: 0; }
.ov-eyebrow {
  margin: 0 0 4px;
  color: var(--text-muted);
  font-family: var(--font-mono);
  font-size: var(--fs-cap);
  letter-spacing: .08em;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ov-page-head h1 { margin: 0; font-size: var(--fs-h1); font-weight: 650; line-height: 1.35; letter-spacing: -.02em; }
.ov-page-head p { margin: 4px 0 0; color: var(--text-muted); font-size: var(--fs-md); line-height: 1.6; }
/* 主 CTA 用 --accent 底 + --accent-ink 字（标准搭配）：--accent-deep 在
   墨屿夜航下与 --accent-ink 只有 3.11:1（实测被对比度门禁抓出）。 */
.ov-primary {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 36px;
  padding: 8px 14px;
  border: 1px solid var(--accent);
  border-radius: var(--r-md);
  background: var(--accent);
  color: var(--accent-ink);
  font-size: var(--fs-md);
  font-weight: 600;
  cursor: pointer;
  --btn-fill: var(--accent);
}
.ov-primary:hover { background: color-mix(in srgb, var(--accent) 86%, var(--ink)); --btn-fill: color-mix(in srgb, var(--accent) 86%, var(--ink)); }
.ov-alert {
  margin: 0;
  padding: 8px 12px;
  border-left: 2px solid var(--danger);
  background: color-mix(in srgb, var(--danger) 7%, var(--bg-raised));
  color: var(--text);
  font-size: var(--fs-md);
  line-height: 1.6;
}
.ov-alert-warning { border-left-color: var(--amber); background: color-mix(in srgb, var(--amber) 7%, var(--bg-raised)); }
/* stretch：两列卡片底边对齐（此前 align-items:start 时左卡 176px、右卡 234px，
   底边一高一低）；右栏内部用纵向 flex 让工具行均分多出来的高度。 */
.ov-grid { display: grid; grid-template-columns: minmax(0, 1fr) 290px; align-items: stretch; gap: 18px; }
.ov-panel { min-width: 0; border: 1px solid var(--border); border-radius: var(--r-md); background: var(--bg-raised); }
.ov-work { min-height: 176px; padding: 18px 20px; display: flex; flex-direction: column; justify-content: center; }
.ov-section + .ov-section { margin-top: 22px; padding-top: 18px; border-top: 1px solid var(--border); }
.ov-section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
.ov-section-head h2 { margin: 0; font-size: var(--fs-md); font-weight: 600; line-height: 1.5; }
.ov-section-head > span { color: var(--text-muted); font-size: var(--fs-sm); }
.ov-empty { min-height: 138px; display: flex; flex-direction: column; align-items: flex-start; justify-content: center; }
.ov-empty-mark { display: grid; place-items: center; width: 38px; height: 38px; margin-bottom: 12px; border: 1px solid var(--border); color: var(--text-muted); }
.ov-empty h2 { margin: 0; font-size: var(--fs-h3); font-weight: 600; line-height: 1.5; }
.ov-empty p { max-width: 520px; margin: 8px 0 0; color: var(--text-muted); font-size: var(--fs-md); line-height: 1.7; }
.ov-first-copy { display: flex; align-items: flex-start; gap: 12px; }
.ov-first-mark { display: grid; place-items: center; flex: 0 0 auto; width: 34px; height: 34px; border: 1px solid color-mix(in srgb, var(--accent) 22%, var(--border)); border-radius: 8px; background: color-mix(in srgb, var(--accent) 7%, var(--bg-raised)); color: var(--accent-text); }
.ov-first-copy h2 { font-size: 14px; letter-spacing: -.015em; }
.ov-first-copy p { max-width: 650px; margin-top: 3px; font-size: 11px; line-height: 1.65; }
.ov-first-actions { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin-top: 17px; }
.ov-first-action { min-width: 0; min-height: 57px; display: grid; grid-template-columns: 24px minmax(0, 1fr) 14px; align-items: center; gap: 8px; padding: 9px 10px; border: 1px solid var(--border); border-radius: 8px; background: color-mix(in srgb, var(--bg-raised) 70%, var(--bg)); color: var(--text); text-align: left; cursor: pointer; transition: border-color .15s ease, background .15s ease, transform .15s ease; }
.ov-first-action:hover { border-color: color-mix(in srgb, var(--accent) 32%, var(--border)); background: color-mix(in srgb, var(--accent) 5%, var(--bg-raised)); transform: translateY(-1px); }
.ov-first-action:focus-visible { outline: 2px solid var(--accent-text); outline-offset: 2px; }
.ov-first-index { color: var(--accent-text); font: 10px/1 var(--font-mono); }
.ov-first-label { min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.ov-first-label strong { overflow: hidden; font-size: 10px; font-weight: 650; text-overflow: ellipsis; white-space: nowrap; }
.ov-first-label small { overflow: hidden; color: var(--text-muted); font-size: 9px; text-overflow: ellipsis; white-space: nowrap; }
.ov-first-action > svg { color: var(--text-faint); transition: transform .15s ease, color .15s ease; }
.ov-first-action:hover > svg { color: var(--accent-text); transform: translateX(2px); }
.ov-cta {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 36px;
  margin-top: 16px;
  padding: 8px 14px;
  border: 1px solid var(--accent);
  border-radius: var(--r-md);
  background: var(--accent);
  color: var(--accent-ink);
  font-size: var(--fs-md);
  font-weight: 600;
  cursor: pointer;
  transition: background .15s ease;
}
.ov-cta:hover { background: color-mix(in srgb, var(--accent) 86%, var(--ink)); }
.ov-cta:focus-visible { outline: 2px solid var(--accent-text); outline-offset: 2px; }
.ov-task-list, .ov-recent-list { list-style: none; margin: 0; padding: 0; }
.ov-task { display: flex; align-items: center; gap: 10px; min-height: 40px; border-bottom: 1px solid var(--border); font-size: var(--fs-md); line-height: 1.5; }
.ov-task:last-child { border-bottom: 0; }
.ov-task-dot { flex: none; width: 5px; height: 5px; border-radius: 50%; background: var(--text-faint); }
.ov-task-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov-task-status { flex: none; color: var(--text-muted); font-size: var(--fs-sm); }
.ov-recent-item { width: 100%; display: flex; flex-direction: column; gap: 2px; min-height: 44px; padding: 8px 8px; text-align: left; border: 0; border-radius: var(--r-sm); background: none; color: var(--text); cursor: pointer; }
.ov-recent-item:hover { background: var(--bg-hover); }
.ov-recent-name { font-size: var(--fs-md); line-height: 1.5; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov-recent-dir { color: var(--text-muted); font: var(--fs-cap)/1.5 var(--font-mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov-tools { padding: 12px; display: flex; flex-direction: column; }
.ov-tools .ov-section-head { padding: 4px 6px 8px; margin-bottom: 2px; }
.ov-tool {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1 1 0;
  min-height: 58px;
  padding: 8px 8px;
  text-align: left;
  border: 0;
  border-radius: var(--r-sm);
  background: none;
  color: var(--text);
  cursor: pointer;
}
.ov-tool + .ov-tool { border-top: 1px solid var(--border); }
.ov-tool:hover:not(:disabled) { background: var(--bg-hover); }
.ov-tool:disabled { opacity: .5; cursor: not-allowed; }
.ov-tool-glyph { flex: 0 0 24px; display: grid; place-items: center; color: var(--text-muted); font: 14px/1 var(--font-mono); }
.ov-tool-copy { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.ov-tool-copy b { font-size: var(--fs-md); font-weight: 500; line-height: 1.5; }
.ov-tool-copy small { color: var(--text-muted); font-size: var(--fs-sm); line-height: 1.5; }
.ov-tool-arrow { display: inline-flex; align-items: center; color: var(--text-faint); transition: transform .16s ease, color .16s ease; }
.ov-tool:hover:not(:disabled) .ov-tool-arrow { color: var(--accent-text); transform: translateX(2px); }
.ov button:focus-visible { outline: 2px solid var(--accent-text); outline-offset: 2px; }
.ov-primary, .ov-recent-item, .ov-tool, .ov-cta { transition: background .15s ease, color .15s ease; }
@container (max-width: 760px) {
  .ov-grid { grid-template-columns: minmax(0, 1fr); }
  .ov-first-action { min-height: 48px; }
  .ov-tools { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); padding: 8px; }
  .ov-tools .ov-section-head { grid-column: 1 / -1; }
  .ov-tool { align-items: flex-start; padding: 10px 8px; }
  .ov-tool + .ov-tool { border-top: 0; border-left: 1px solid var(--border); }
  .ov-tool-arrow { display: none; }
}
@container (max-width: 520px) {
  .ov-inner { padding: 18px 14px 28px; gap: 14px; }
  .ov-first-actions { grid-template-columns: minmax(0, 1fr); }
  .ov-page-head { align-items: flex-start; }
  .ov-page-head h1 { font-size: var(--fs-h2); }
  .ov-page-head p { max-width: 240px; }
  .ov-work { padding: 16px; }
  .ov-tools { grid-template-columns: minmax(0, 1fr); }
  .ov-tool + .ov-tool { border-left: 0; border-top: 1px solid var(--border); }
}
@media (prefers-reduced-motion: reduce) {
  .ov-primary, .ov-recent-item, .ov-tool, .ov-cta, .ov-tool-arrow, .ov-first-action, .ov-first-action > svg { transition: none; }
}
</style>
