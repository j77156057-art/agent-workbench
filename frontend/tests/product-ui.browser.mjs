import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import fs from 'node:fs/promises'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || path.join(process.env.USERPROFILE || process.env.HOME, '.workbuddy/binaries/node/workspace/node_modules/playwright-core'))
const root = fileURLToPath(new URL('../../', import.meta.url))
const output = path.join(root, 'artifacts/shots')
const base = process.env.DOCMIND_UI_TEST_URL || 'http://127.0.0.1:8000'
const report = { cases: [], interactions: [], errors: [], writes: [] }
const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge', headless: true,
  args: process.env.PLAYWRIGHT_NO_SANDBOX === '1' ? ['--no-sandbox', '--disable-dev-shm-usage'] : [] })

function measure(extraRoots = '') {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 1
  const ctx = canvas.getContext('2d', { willReadFrequently: true })
  const rgb = (color) => {
    ctx.clearRect(0, 0, 1, 1)
    ctx.fillStyle = color
    ctx.fillRect(0, 0, 1, 1)
    return [...ctx.getImageData(0, 0, 1, 1).data]
  }
  const over = (fg, bg) => fg.slice(0, 3).map((v, i) => v * fg[3] / 255 + bg[i] * (1 - fg[3] / 255)).concat(255)
  const background = (el) => {
    const parent = el.parentElement ? background(el.parentElement) : [255, 255, 255, 255]
    return over(rgb(getComputedStyle(el).backgroundColor), parent)
  }
  const light = (color) => color.slice(0, 3).map(v => v / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4).reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0)
  const contrast = (fg, bg) => (Math.max(light(fg), light(bg)) + .05) / (Math.min(light(fg), light(bg)) + .05)
  // 2026-12：顶部全局导航独立于 .ask-main（统一页两种模式共用），单独纳入对比度采样。
  const roots = '.tnav, .ask-main, .ask-side, .ov, .ws-bar, .cd-empty, .cd-inputbar, .wb-topbar' + (extraRoots ? ', ' + extraRoots : '')
  const pairs = []
  for (const el of document.querySelectorAll(`${roots}`)) {
    for (const item of [el, ...el.querySelectorAll('*')]) {
      const box = item.getBoundingClientRect()
      const style = getComputedStyle(item)
      if (!box.width || !box.height || box.bottom <= 0 || box.top >= innerHeight || box.right <= 0 || box.left >= innerWidth || item.closest('[disabled], [inert], [aria-hidden="true"]') || style.visibility !== 'visible') continue
      const direct = [...item.childNodes].filter(n => n.nodeType === Node.TEXT_NODE).map(n => n.textContent).join('').trim()
      const placeholder = item instanceof HTMLTextAreaElement && !item.value && item.placeholder
      if (!direct && !placeholder) continue
      const actual = placeholder ? getComputedStyle(item, '::placeholder') : style
      const bg = background(item)
      const ratio = contrast(over(rgb(actual.color), bg), bg)
      const size = Number.parseFloat(style.fontSize)
      const threshold = size >= 24 || (size >= 18.66 && Number.parseFloat(style.fontWeight) >= 700) ? 3 : 4.5
      pairs.push({ text: (direct || placeholder).slice(0, 40), class: item.className, ratio: +ratio.toFixed(2), threshold })
    }
  }
  // 2026-12 第九轮：可读性字号下限（可见文字 ≥11px，说明正文 ≥12px）。
  // 零字号的屏幕阅读器专用标签（如按钮内 action-btn）不是可见文字，跳过。
  let typeMin = null
  const typeViolations = []
  let typeCount = 0
  const typeWalker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (typeWalker.nextNode()) {
    const node = typeWalker.currentNode
    const text = (node.textContent || '').trim()
    if (!text) continue
    const el = node.parentElement
    if (!el || !el.closest('.tnav, .ask-main, .ask-side')) continue
    const box = el.getBoundingClientRect()
    if (box.width < 1 || box.height < 1) continue
    const st = getComputedStyle(el)
    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') continue
    const size = Number.parseFloat(st.fontSize)
    if (!Number.isFinite(size) || size <= 0) continue
    typeCount++
    if (typeMin == null || size < typeMin) typeMin = size
    // 0 字号是屏幕阅读器专用标签（如 .cd-send-label），不是可见小字。
    if (size >= 0.1 && size < 10.99) typeViolations.push({ text: text.slice(0, 30), class: String(el.className.baseVal || el.className || ''), size })
  }
  const bodySelectors = '.ins-card-title p, .ins-empty-panel p, .ins-scope-strip, .ins-boundary-list li, .ins-boundary-foot p, .ins-solo-note, .ins-solo-copy p, .ins-solo-copy small, .ins-conv-note, .ins-ctx-caption, .ins-footnote, .ins-hint, .ins-note, .ins-agent-copy p, .ins-error-panel .ins-error-hint, .kn-scope-note > div, .ins-foot-note'
  const bodyViolations = []
  let bodyMin = null
  for (const el of document.querySelectorAll(bodySelectors)) {
    const box = el.getBoundingClientRect()
    if (box.width < 1 || box.height < 1) continue
    const st = getComputedStyle(el)
    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') continue
    const text = (el.innerText || el.textContent || '').trim()
    if (!text) continue
    const size = Number.parseFloat(st.fontSize)
    if (bodyMin == null || size < bodyMin) bodyMin = size
    if (size < 11.99) bodyViolations.push({ text: text.slice(0, 30), class: String(el.className.baseVal || el.className || ''), size })
  }
  return {
    overflow: document.documentElement.scrollWidth > innerWidth,
    pairs: pairs.length,
    minimum: Math.min(...pairs.map(p => p.ratio)),
    failures: pairs.filter(p => p.ratio + .01 < p.threshold),
    typeCount,
    typeMin: typeMin == null ? null : +typeMin.toFixed(2),
    typeViolations,
    bodyMin: bodyMin == null ? null : +bodyMin.toFixed(2),
    bodyViolations,
  }
}

// 工作台的颜色由**配色档**（palette，palette.ts）决定，不是 skins.ts 那套皮肤
// （skins.ts 只管问答页）。2026-11-20 起工作台默认是「墨屿纸感」，所以对比度
// 采样必须显式带上配色档 —— 否则工作台那四轮「换皮肤」量到的其实是同一档，
// 另外三档（浅色 / 观测舱 / 墨屿夜航）根本没被测到。
const WORKBENCH_PALETTES = ['light', 'observatory', 'moyu', 'moyu-night']
// 两页在 2026-11-20 合并到同一个键（docmind.skin）之后，工作台的「配色档」
// 就是皮肤表里的一个子集。测试里同样按这张映射写回去，两页必然同源。
const PALETTE_TO_SKIN = { light: 'zinc', observatory: 'observatory', moyu: 'moyu', 'moyu-night': 'moyu-night' }

// 2026-12 第五轮：运行洞察（上下文统计 / 多 Agent 编队）的隔离数据。
// 数值与形状覆盖：4 层注入、缓存命中/未命中、完成/失败/格式停滞/空回答、委派与子 Agent 实例；
// 与真实后端 /api/insights/overview 的契约一致，UI 回归不依赖本机 trace 账本里恰好有哪些历史记录。
function insightsFixture() {
  const labels = { completed: '正常完成', failed: '失败', format_stall: '格式停滞', empty: '空回答' }
  const outcomes = ['completed', 'completed', 'completed', 'failed', 'format_stall', 'completed', 'completed', 'empty', 'completed', 'completed', 'failed', 'completed']
  const timeline = outcomes.map((o, i) => {
    const failed = o === 'failed'
    const stall = o === 'format_stall'
    const withTokens = i % 2 === 1
    const elapsed = failed ? 24000 : stall ? 18000 : 800 + i * 60
    const llm = failed ? 16000 : 600
    return {
      turn_id: 'ui-ins-' + i, ts: '2026-11-28T16:' + String(10 + i).padStart(2, '0') + ':05',
      provider: 'opencode', model: 'deepseek-v4.1-flash',
      elapsed_ms: elapsed, llm_ms: llm, orchestration_ms: elapsed - llm,
      prompt_tokens: withTokens ? 4000 : 0, completion_tokens: withTokens ? 1200 : 0,
      total_tokens: withTokens ? 5200 : 0, steps: i % 4 === 1 ? 1 : i % 4 === 2 ? 2 : i % 4 === 3 ? 2 : 0,
      outcome: o, outcome_label: labels[o],
      injected_chars: i < 9 ? 1800 : 0, injected_blocks: i < 9 ? 1 : 0,
      error: failed ? '界面测试：模型调用失败（隔离样本）' : null,
    }
  })
  const sum = (key) => timeline.reduce((s, r) => s + (r[key] || 0), 0)
  const elapsedSum = sum('elapsed_ms')
  const llmSum = sum('llm_ms')
  const promptSum = sum('prompt_tokens')
  const completionSum = sum('completion_tokens')
  const tokenSum = sum('total_tokens')
  const stepSum = sum('steps')
  const modelReplies = timeline.filter(r => r.completion_tokens > 0 || r.outcome === 'completed').length
  const errors = timeline.filter(r => r.error).length
  const latestInj = timeline.slice().reverse().find(r => r.injected_blocks > 0)
  const latestIdx = latestInj ? timeline.indexOf(latestInj) : -1
  const outcomeCount = (key) => timeline.filter(r => r.outcome === key).length
  // 子 Agent 历史运行（与 trace 里 sub-* 同构的紧凑样本）
  const subTemplate = [
    ['sub-anon-fixture-a1', 5200, 3100, 1600, 'completed', '正常完成', false],
    ['sub-anon-fixture-a2', 6400, 3900, 1600, 'completed', '正常完成', false],
    ['sub-anon-fixture-a3', 32000, 30100, 2004, 'empty', '空回答', false],
    ['sub-anon-fixture-b1', 8100, 5100, 1800, 'completed', '正常完成', true],
    ['sub-anon-fixture-a4', 4800, 2900, 1400, 'failed', '失败', true],
    ['sub-anon-fixture-c1', 9300, 6200, 1500, 'completed', '正常完成', false],
  ]
  const subRuns = subTemplate.map((row, i) => ({
    ts: '2026-11-28T16:' + String(20 + i).padStart(2, '0') + ':00', session_id: row[0],
    elapsed_ms: row[1], llm_ms: row[2], tokens: row[3], steps: i === 1 ? 1 : 0,
    outcome: row[4], outcome_label: row[5], has_error: row[6],
  }))
  const subElapsed = subRuns.reduce((s, r) => s + r.elapsed_ms, 0)
  const subLlm = subRuns.reduce((s, r) => s + r.llm_ms, 0)
  const subTokens = subRuns.reduce((s, r) => s + r.tokens, 0)
  const subSessions = Array.from(new Set(subRuns.map(r => r.session_id)))
  const subOutcomeKeys = Array.from(new Set(subRuns.map(r => r.outcome)))
  const topSessions = subSessions.map(sid => {
    const rows = subRuns.filter(r => r.session_id === sid)
    return { session_id: sid, turns: rows.length, tokens: rows.reduce((s, r) => s + r.tokens, 0), elapsed_ms: rows.reduce((s, r) => s + r.elapsed_ms, 0), steps: rows.reduce((s, r) => s + r.steps, 0), last_ts: rows[rows.length - 1].ts, outcome: rows[rows.length - 1].outcome_label }
  }).sort((a, b) => b.tokens - a.tokens || b.elapsed_ms - a.elapsed_ms).slice(0, 6)
  const firstTs = timeline[0].ts
  const lastTs = timeline[timeline.length - 1].ts
  return {
    ok: true, generated_at: '2026-11-28T16:25:05',
    scope: { limit: 1000, sampled_turns: timeline.length, ledger_turns: timeline.length, is_complete: true, first_ts: firstTs, last_ts: lastTs },
    trace: {
      totals: {
        turns: timeline.length, steps: stepSum, model_replies: modelReplies, delegation_calls: 2,
        elapsed_ms: elapsedSum, llm_ms: llmSum, orchestration_ms: elapsedSum - llmSum,
        errors, aborted: 0, verified: 1, question_chars: 2400, final_chars: 4200,
        injection_chars: 17400, injection_blocks: 9, injection_turns: 9,
        tool_latency_ms: 4380, tool_obs_chars: 3200, tool_arg_chars: 480, avg_elapsed_ms: Math.round(elapsedSum / timeline.length),
      },
      tokens: { prompt: promptSum, completion: completionSum, cache_read: 4200, cache_creation: 0, total: tokenSum },
      providers: [{ provider: 'opencode', model: 'deepseek-v4.1-flash', turns: timeline.length, tokens: tokenSum, prompt_tokens: promptSum, completion_tokens: completionSum, elapsed_ms: elapsedSum, errors }],
      outcomes: ['completed', 'failed', 'format_stall', 'empty'].map(key => ({ key, label: labels[key], count: outcomeCount(key) })).filter(o => o.count > 0),
      injection: {
        turns: 9, blocks: 9, chars: 17400,
        layers: [
          { key: 'legacy', label: '项目长期记忆', blocks: 6, chars: 10800, turns: 6 },
          { key: 'rule', label: '常驻守则', blocks: 1, chars: 2000, turns: 1 },
          { key: 'shared', label: '共享记忆', blocks: 1, chars: 2600, turns: 1 },
          { key: 'hook', label: '会话钩子', blocks: 1, chars: 2000, turns: 1 },
        ],
        latest: {
          turn_id: latestInj ? latestInj.turn_id : '', ts: latestInj ? latestInj.ts : '', model: 'deepseek-v4.1-flash',
          layers: [
            { layer_key: 'rule', label: '常驻守则', chars: 2000, text: '界面隔离样本：常驻守则只用于验证注入快照排版，不是真实规则。' },
            { layer_key: 'shared', label: '共享记忆', chars: 2600, text: '界面隔离样本：共享记忆片段，用于核验多层注入的标签、字符数与预览换行。' },
            { layer_key: 'legacy', label: '项目长期记忆', chars: 10800, text: '界面隔离样本：项目长期记忆正文。真实环境里这一层来自项目运行积累，并会在每轮拼进提示词。' },
          ],
        },
      },
      tools: {
        total: stepSum,
        by_action: [
          { action: 'read_file', label: 'read_file', count: 8, latency_ms: 900, obs_chars: 1360 },
          { action: 'apply_edit', label: '编辑文件', count: 3, latency_ms: 1500, obs_chars: 680 },
          { action: 'delegate', label: '委派子 Agent', count: 2, latency_ms: 1280, obs_chars: 620 },
          { action: 'run_command', label: '运行命令', count: 2, latency_ms: 700, obs_chars: 540 },
        ],
        by_category: [
          { key: 'inspect', label: '读取与检索', count: 8, latency_ms: 900 },
          { key: 'edit', label: '文件改动', count: 3, latency_ms: 1500 },
          { key: 'delegate', label: '委派子 Agent', count: 2, latency_ms: 1280 },
          { key: 'exec', label: '执行与计算', count: 2, latency_ms: 700 },
        ],
      },
      chars: { question: 2400, injection: 17400, tool_obs: 3200, tool_arg: 480, final: 4200 },
      timeline,
    },
    model: { provider: 'opencode', model: 'deepseek-v4.1-flash', context_window: 131072 },
    conversation: {
      session_id: 'ask-ui-fixture-0', title: '项目架构与入口分析', turns: 3,
      user_chars: 42, assistant_chars: 180, actions: 4, observations: 3, thoughts: 2, reflections: 1,
      trace_events: 10, observation_chars: 80, thought_chars: 36, failed_observations: 0, delegation_calls: 1,
      first_ts: '2026-11-28T16:10:05', last_ts: '2026-11-28T16:12:05',
      tool_counts: [
        { action: 'read_file', label: '读取文件', category: 'inspect', category_label: '读取与检索', count: 2 },
        { action: 'delegate', label: '委派子 Agent', category: 'delegate', category_label: '委派子 Agent', count: 1 },
        { action: 'apply_edit', label: '编辑文件', category: 'edit', category_label: '文件改动', count: 1 },
      ],
      categories: [
        { key: 'inspect', label: '读取与检索', count: 2 },
        { key: 'delegate', label: '委派子 Agent', count: 1 },
        { key: 'edit', label: '文件改动', count: 1 },
      ],
      by_turn: [
        { index: 1, turn_id: 'own-1', ts: '2026-11-28T16:10:05', user_chars: 20, assistant_chars: 80, actions: 2, observations: 2, thoughts: 1, reflections: 0, events: 5, observation_chars: 40, thought_chars: 12, failed_observations: 0, has_failure: false },
        { index: 2, turn_id: 'own-2', ts: '2026-11-28T16:11:05', user_chars: 12, assistant_chars: 60, actions: 1, observations: 1, thoughts: 0, reflections: 1, events: 3, observation_chars: 20, thought_chars: 0, failed_observations: 0, has_failure: false },
        { index: 3, turn_id: 'own-3', ts: '2026-11-28T16:12:05', user_chars: 10, assistant_chars: 40, actions: 1, observations: 0, thoughts: 1, reflections: 0, events: 2, observation_chars: 20, thought_chars: 24, failed_observations: 0, has_failure: false },
      ],
    },
    session: {
      session_id: 'ask-ui-fixture-0', turns: 2, user_chars: 42, assistant_chars: 180, trace_steps: 6, updated_at: '2026-10-28T08:00:00Z',
      latest_token_turn: { turn_id: 'ui-ins-9', ts: '2026-11-28T16:19:05', prompt_tokens: 4000, completion_tokens: 1200, total_tokens: 5200, elapsed_ms: 1340 },
    },
    fleet: {
      session_id: 'ask-ui-fixture-0',
      current_roster: {
        count: 1, restored_from_sessions: 0, other_project_sessions: 0, source: 'fixture', error: '',
        items: [
          { agent_id: 'main', name: '平台助手', role: 'main', role_label: '平台助手', status: 'active', status_label: '在线', message_count: 4, last_active: '2026-10-28T08:00:00Z', session_id: 'ask-ui-fixture-0', is_main: true, archive_source: '', chat_session_id: '', depth: null },
        ],
      },
      roster: {
        count: 4, restored_from_sessions: 3, other_project_sessions: 0, source: 'fixture', error: '',
        items: [
          { agent_id: 'main', name: '平台助手', role: 'main', role_label: '平台助手', status: 'active', status_label: '在线', message_count: 4, last_active: '2026-10-28T08:00:00Z', session_id: 'ask-ui-fixture-0', is_main: true, archive_source: '', chat_session_id: '', depth: null },
          { agent_id: 'ag-fixture-001', name: '评审专员 · fixture1', role: 'reviewer', role_label: '评审专员', status: 'unknown', status_label: '结果未知', message_count: 2, last_active: '2026-11-09T19:51:14Z', session_id: '', is_main: false, archive_source: 'sessions', chat_session_id: 'sub-ag-fixture1', depth: 1 },
          { agent_id: 'ag-fixture-002', name: '检索专员 · fixture2', role: 'researcher', role_label: '检索专员', status: 'unknown', status_label: '结果未知', message_count: 2, last_active: '2026-11-09T19:50:12Z', session_id: '', is_main: false, archive_source: 'sessions', chat_session_id: 'sub-ag-fixture2', depth: 1 },
          { agent_id: 'ag-fixture-003', name: '实现专员 · fixture3', role: 'coder', role_label: '实现专员', status: 'unknown', status_label: '结果未知', message_count: 1, last_active: '2026-11-09T19:46:00Z', session_id: '', is_main: false, archive_source: 'sessions', chat_session_id: 'sub-ag-fixture3', depth: 1 },
        ],
      },
      delegation: {
        nodes: [{ id: 'main', parent_id: '', role: 'main', task: '主 Agent', depth: 0, status: 'active', children: 0 }],
        pending_count: 0, alerts_count: 0,
        limits: { max_depth: 4, max_branches: 12, max_children: 4 },
        heartbeat: { interval_seconds: 15, stale_factor: 3 }, error: '',
      },
      trace: {
        totals: { turns: subRuns.length, sessions: subSessions.length, tokens: subTokens, elapsed_ms: subElapsed, llm_ms: subLlm, steps: 1, errors: 2, avg_elapsed_ms: Math.round(subElapsed / subRuns.length) },
        outcomes: subOutcomeKeys.map(key => ({ key, label: labels[key] || key, count: subRuns.filter(r => r.outcome === key).length })),
        timeline: subRuns,
        top_sessions: topSessions,
      },
    },
  }
}

async function createPage(skin, width, height = 900, finalText = '这是隔离的界面测试回答，未调用真实模型。', palette = '', extra = {}) {
  const page = await browser.newPage({ viewport: { width, height }, reducedMotion: 'reduce' })
  page.on('pageerror', error => report.errors.push(error.message))
  page.on('dialog', dialog => dialog.accept())
  await page.addInitScript(({ skin, palette, paletteToSkin }) => {
    // 每个 page 首次加载清空存储；同页 reload 保留 localStorage / sessionStorage，
    // 这样「刷新后仍停在当前对话的上下文页签」才是真实浏览器行为，而不是被测试初始化抹掉。
    if (!sessionStorage.getItem('__docmindUiBooted')) {
      localStorage.clear()
      sessionStorage.clear()
      localStorage.setItem('docmind.skin', skin)
      localStorage.setItem('docmind.skinLocked', '1')
      // 留空 = 用应用自己的默认档；给了才显式切。写的是**皮肤键**（唯一真源）。
      // 注意：这段在**浏览器上下文**里跑，看不到模块作用域，映射必须一起传进来。
      if (palette) localStorage.setItem('docmind.skin', paletteToSkin[palette] || palette)
      sessionStorage.setItem('__docmindUiBooted', '1')
    }
  }, { skin, palette, paletteToSkin: PALETTE_TO_SKIN })
  let chatCalls = 0
  let failChat = false
  let insightsCalls = 0
  let insightsFail = false
  const sessions = extra.sessions || [
    ...Array.from({ length: 18 }, (_, i) => ({ session_id: `ask-ui-fixture-${i}`, title: i === 0 ? '项目架构与入口分析' : `资料阅读记录 ${i}`, preview: '界面回归测试会话', updated_at: '2026-10-28T08:00:00Z', turns: i === 0 ? 1 : 2 })),
    // 零轮占位（打开页面 / 新建未提问）只应留在数据里，不该出现在右栏列表与计数。
    { session_id: 'ask-ui-empty-0', title: '未命名空白问答', preview: '', updated_at: '2026-10-29T08:00:00Z', turns: 0 },
    { session_id: 'web-ui-empty-0', title: '未命名空白工作台', preview: '', updated_at: '2026-10-29T08:00:00Z', turns: 0 },
  ]
  await page.route('**/api/**', async route => {
    const req = route.request()
    const pathname = new URL(req.url()).pathname
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    if (pathname === '/api/sessions') return json({ ok: true, items: sessions })
    if (pathname.startsWith('/api/sessions/')) {
      if (req.method() === 'DELETE') return json({ ok: true })
      const sid = pathname.split('/').at(-1)
      const customTurns = extra.sessionTurns && Object.prototype.hasOwnProperty.call(extra.sessionTurns, sid) ? extra.sessionTurns[sid] : null
      return json({ ok: true, session_id: sid, turns: customTurns || (sid === 'ask-ui-fixture-0' ? [{ user: '这个项目的入口在哪里？', assistant: '项目由前端界面和后端服务组成。\n\n## 接下来\n先阅读入口文件，再检查主要模块。' }] : []) })
    }
    if (pathname === '/api/turn/active') return json({ ok: true, turns: [] })
    if (pathname === '/api/insights/overview') {
      insightsCalls++
      if (extra.failInsightsFirstCalls && insightsCalls <= extra.failInsightsFirstCalls) return json({ ok: false, error: '界面测试：账本暂不可用' }, 503)
      if (insightsFail) return json({ ok: false, error: '界面测试：账本暂不可用' }, 503)
      if (typeof extra.insights === 'function') return json(extra.insights(insightsCalls))
      return json(extra.insights ? structuredClone(extra.insights) : insightsFixture())
    }
    if (pathname === '/api/chat') {
      chatCalls++
      if (extra.chatDelayMs) await new Promise(resolve => setTimeout(resolve, extra.chatDelayMs))
      if (failChat) return json({ error: '界面测试：服务暂不可用' }, 503)
      if (extra.state) extra.state.chatResponded = true
      return route.fulfill({
        contentType: 'text/event-stream',
        body: 'data: ' + JSON.stringify({ type: 'final', text: finalText, status: 'done' }) + '\n\n'
          + 'data: ' + JSON.stringify({ type: 'done' }) + '\n\n',
      })
    }
    if (!['GET', 'HEAD', 'OPTIONS'].includes(req.method())) {
      report.writes.push(pathname)
      return json({ ok: false, error: 'UI test blocks backend writes' }, 409)
    }
    return route.continue()
  })
  return {
    page, calls: () => chatCalls, fail: () => { failChat = true },
    insightsCalls: () => insightsCalls,
    failInsights: () => { insightsFail = true },
    allowInsights: () => { insightsFail = false },
  }
}

try {
  // 2026-11-20：补上「墨屿」两套 —— 问答页此前切到墨屿根本没生效
  // （skins-moyu.css 没进问答页的包），守卫也就一直没测过它。
  for (const skin of ['harness', 'zinc', 'graphite', 'paper', 'seed', 'moyu', 'moyu-night']) {
    for (const width of [1440, 1024, 390]) {
      const { page } = await createPage(skin, width, width === 390 ? 844 : 900)
      await page.goto(base + '/')
      await page.locator('.composer textarea').waitFor()
      await page.locator('.sess-item').first().waitFor({ state: 'attached' })
      await page.evaluate(() => document.fonts.ready)
      const metrics = await page.evaluate(measure)
      report.cases.push({ page: 'ask', skin, width, ...metrics })
      await page.screenshot({ path: path.join(output, `product-ask-${skin}-${width}.png`), fullPage: true })
      assert.equal(metrics.overflow, false, `ask ${skin} ${width} overflow`)
      await page.close()
    }
  }
  const { page, calls, fail } = await createPage('zinc', 1440)
  await page.goto(base + '/')
  const input = page.locator('.composer textarea')
  await input.waitFor()
  const contrastMutation = await page.addStyleTag({ content: '.welcome-title { color: #ffffff !important; background: #ffffff !important; }' })
  // 注入 <style> 后浏览器不一定已经重算样式；等计算值真的变白再测，避免假阴性。
  await page.waitForFunction(() => {
    const el = document.querySelector('.welcome-title')
    if (!el) return false
    const s = getComputedStyle(el)
    return s.color === 'rgb(255, 255, 255)' && s.backgroundColor === 'rgb(255, 255, 255)'
  })
  const mutated = await page.evaluate(measure)
  assert(mutated.failures.some(item => item.class === 'welcome-title' && item.ratio === 1), 'Contrast guard did not detect white-on-white mutation')
  await contrastMutation.evaluate(el => el.remove())
  report.interactions.push('对比度检测器能识别白字白底注入缺陷，移除后恢复')
  await page.getByRole('button', { name: '读懂项目' }).click()
  assert.match(await input.inputValue(), /梳理当前项目/)
  assert.equal(calls(), 0)
  await input.dispatchEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true })
  assert.equal(calls(), 0)
  await page.getByRole('button', { name: '联网搜索', exact: true }).click()
  assert.equal(await page.getByRole('button', { name: '联网搜索', exact: true }).getAttribute('aria-pressed'), 'true')
  await page.locator('.send-btn').click()
  await page.getByText('这是隔离的界面测试回答，未调用真实模型。', { exact: true }).waitFor()
  // 成功回合按现契约隐藏「已回复」徽标；异常才显示。断言无危险态徽标残留。
  assert.equal(await page.locator('.ai-status.tone-danger').count(), 0)
  assert.equal(await page.getByText(/流式连接在服务完成前中断/).count(), 0)
  assert.equal(calls(), 1)
  assert.equal(await page.locator('.suggestions').count(), 0)
  await page.screenshot({ path: path.join(output, 'product-ask-answer.png') })
  await page.getByRole('button', { name: '新对话', exact: true }).click()
  await page.locator('.welcome-title').waitFor()
  await page.locator('.sess-main').filter({ hasText: '项目架构与入口分析' }).click()
  await page.getByText('这个项目的入口在哪里？', { exact: true }).waitFor()
  await page.getByRole('button', { name: '新对话', exact: true }).click()
  fail()
  await input.fill('错误态测试')
  await page.locator('.send-btn').click()
  await page.getByText(/服务暂不可用/).first().waitFor()
  report.interactions.push('建议预填不发送、中文输入法回车、联网开关、发送回答、历史切换、新对话、请求失败')
  await page.setViewportSize({ width: 390, height: 844 })
  const toggle = page.getByRole('button', { name: '打开导航', exact: true })
  await toggle.click()
  assert.equal(await page.locator('.ask-main').evaluate(el => el.inert), true)
  await page.keyboard.press('Escape')
  assert.equal(await toggle.evaluate(el => el === document.activeElement), true)
  await toggle.click()
  await page.keyboard.press('Shift+Tab')
  assert.equal(await page.locator('.ask-side').evaluate(el => el.contains(document.activeElement)), true)
  await page.getByRole('button', { name: '打开模型参数设置', exact: true }).click()
  assert.equal(await page.locator('.ask-main').evaluate(el => el.inert), false)
  assert.equal(await page.locator('.ask-side').isVisible(), false)
  await page.waitForFunction(() => document.activeElement?.closest('.ms-box'))
  report.interactions.push('移动导航打开、Escape与焦点归还、Tab焦点约束、抽屉进入模型设置')
  await page.reload()
  await toggle.click()
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.waitForFunction(() => !document.querySelector('.ask-main').inert)
  report.interactions.push('抽屉打开时切回桌面解除主区锁定')
  await page.close()

  // 工作台的颜色源是**配色档**（palette.ts），不是 skins.ts 那套皮肤 —— 工作台
  // 根本没读 docmind.skin，所以之前这一圈「换皮肤」量到的其实是同一档配色。
  // 2026-11-20 起默认是「墨屿纸感」，因此这里按配色档逐档采样，让四档
  // （浅色 / 观测舱 / 墨屿纸感 / 墨屿夜航）都真正过一遍对比度守卫。
  for (const palette of WORKBENCH_PALETTES) {
    const { page, calls } = await createPage('zinc', 1440, 900, undefined, palette)
    await page.goto(base + '/workbench')
    await page.locator('.ov-page-head').waitFor()
    await page.evaluate(() => document.fonts.ready)
    // 状态栏的降级态（.msb-chip.is-problem）只在**低功耗机器**上出现：CI runner
    // 是这种机器，本地是「高配」，所以本地根本跑不到那个状态 —— 不强制的话，
    // 这个状态在任何一台高配机器上都没被测到（2026-11-20 就是这样漏掉了夜航档
    // 砖橙当文字色、3.99:1 的对比度缺陷）。这里强制成降级态再采样。
    await page.evaluate(() => {
      const chip = document.querySelector('.msb-chip')
      if (!chip) return
      chip.classList.add('is-problem')
      const label = chip.querySelector('.msb-text')
      if (label) label.textContent = '低配 · 等待帧观测'
    })
    const metrics = await page.evaluate(measure)
    report.cases.push({ page: 'workbench', palette, width: 1440, ...metrics })
    await page.screenshot({ path: path.join(output, `product-workbench-${palette}.png`) })
    // 概览页 v2 重构后旧行动按钮「梳理项目结构」已移除，空态主 CTA 是「询问 AI」：
    // 点击只展开对话台并聚焦输入框，不发任何请求。
    const action = page.getByRole('button', { name: '询问 AI', exact: true }).first()
    await action.click()
    await page.waitForFunction(() => document.activeElement === document.querySelector('.cd-input'))
    assert.equal(calls(), 0)
    const inputBox = await page.locator('.cd-input').boundingBox()
    assert(inputBox.y + inputBox.height <= 900, 'workbench composer clipped')
    await page.getByRole('button', { name: '更多', exact: true }).click()
    await page.locator('[data-wb-asset]').click()
    assert.equal(await page.locator('.wb-view-label').textContent(), '素材')
    assert.equal(await page.locator('[data-wb-asset]').getAttribute('aria-current'), 'page')
    const viewButton = page.locator('.wb-view-btn')
    await viewButton.click()
    await page.locator('[data-wb-view="overview"]').click()
    assert.equal(await page.locator('.wb-view-label').textContent(), '概览')
    report.interactions.push(`${palette} 工作台「询问 AI」展开对话台并聚焦输入框、输入框可见、素材从更多进入并回到概览`)
    await page.close()
  }
  // 尺寸回归固定用「墨屿纸感」这一档（当前默认），与上面的四档配色采样分工：
  // 这里量的是布局，palette 覆盖率由上面那圈负责。
  for (const [width, height] of [[1024, 768], [390, 844], [1440, 600]]) {
    const { page } = await createPage('zinc', width, height, undefined, 'moyu')
    await page.goto(base + '/workbench')
    await page.locator('.ov-page-head').waitFor()
    await page.evaluate(() => document.fonts.ready)
    const metrics = await page.evaluate(measure)
    assert.equal(metrics.overflow, false, `workbench ${width} overflow`)
    if (width <= 640) {
      const mainBox = await page.locator('.wb-main').boundingBox()
      assert(mainBox.width >= width - 48, 'Mobile workbench is compressed by file tree')
      const searchBox = await page.locator('.lb-input').boundingBox()
      const topbarBox = await page.locator('.wb-topbar').boundingBox()
      // 顶部新增全局导航后，.wb-topbar 从导航下方开始（y=58），按它自己的上下边界判断。
      assert(searchBox.y >= topbarBox.y && searchBox.y + searchBox.height <= topbarBox.y + topbarBox.height, 'Mobile search is clipped by topbar')
      if (width === 390) {
        const navBox = await page.locator('.tnav').boundingBox()
        assert(navBox.height <= 54, '390px global nav should be one compact row, got ' + navBox.height)
        assert(topbarBox.height <= 84, '390px workbench topbar should be compact, got ' + topbarBox.height)
        assert(navBox.height + topbarBox.height <= 136, '390px combined headers should not exceed 136px, got ' + (navBox.height + topbarBox.height))
        const navVisible = await page.evaluate(() => [...document.querySelectorAll('.tnav > *')].filter(el => { const s = getComputedStyle(el); const b = el.getBoundingClientRect(); return s.display !== 'none' && b.width > 0 && b.height > 0 }).map(el => ({ cls: el.className.split(' ')[0], top: Math.round(el.getBoundingClientRect().top), bottom: Math.round(el.getBoundingClientRect().bottom) })))
        assert.equal(navVisible.length, 3, 'brand / modes / right actions should be the three visible nav groups: ' + JSON.stringify(navVisible))
        const tops = navVisible.map(v => v.top)
        assert.ok(Math.max(...tops) - Math.min(...tops) <= 4, 'brand / modes / right actions should share one row: ' + JSON.stringify(navVisible))
        const hitModes = await page.locator('.tnav-mode').evaluateAll(nodes => nodes.map(el => el.getBoundingClientRect().height))
        assert.ok(hitModes.every(h => h >= 32), 'compact mode switches should stay at least 32px high: ' + JSON.stringify(hitModes))
      }
      // 窄屏首屏默认收起 AI 助手，把高度让给主区内容；用户仍可点标题栏展开。
      assert.equal(await page.locator('.cd-head-toggle').getAttribute('aria-expanded'), 'false', 'Mobile chat dock should start collapsed')
      await page.locator('.cd-head-toggle').click()
      assert.equal(await page.locator('.cd-head-toggle').getAttribute('aria-expanded'), 'true')
      await page.getByRole('button', { name: '打开资源管理器', exact: true }).click()
      await page.locator('.ft-panel').waitFor()
      assert.equal(await page.locator('.wb-main').evaluate(el => el.inert), true)
      await page.keyboard.press('Escape')
      assert.equal(await page.locator('.ft-panel').isVisible(), false)
      assert.equal(await page.locator('.wb-main').evaluate(el => el.inert), false)
      report.interactions.push('移动工作台文件树抽屉、Escape关闭及主区宽度下限')
    }
    report.cases.push({ page: 'workbench', palette: 'moyu', width, height, ...metrics })
    await page.screenshot({ path: path.join(output, `product-workbench-${width}-${height}.png`) })
    await page.locator('.cd-size-btn').click()
    const box = await page.locator('.cd-input').boundingBox()
    assert(box.y + box.height <= height, `expanded composer clipped ${width}x${height}`)
    await page.locator('.cd-head-toggle').click()
    assert.equal(await page.locator('.cd-head-toggle').getAttribute('aria-expanded'), 'false')
    await page.locator('.cd-head-toggle').click()
    assert.equal(await page.locator('.cd-head-toggle').getAttribute('aria-expanded'), 'true')
    report.interactions.push(`${width}×${height} 工作台无横向溢出、展开后输入框可见、折叠恢复`)
    await page.close()
  }
  // 对话台底部锚定：短会话贴输入框；长会话可滚到第一条、上翻出现「回到底部」并能回底
  {
    const bodyMetrics = (page) => page.evaluate(() => {
      const body = document.querySelector('.cd-body')
      const msgs = [...document.querySelectorAll('.cd-msg')]
      const first = msgs[0].getBoundingClientRect()
      const last = msgs.at(-1).getBoundingClientRect()
      const box = body.getBoundingClientRect()
      return {
        expanded: !!document.querySelector('.cd-dock.cd-expanded'),
        bodyHeight: body.clientHeight,
        scrollHeight: body.scrollHeight,
        distance: body.scrollHeight - body.scrollTop - body.clientHeight,
        gapBelowLast: +(box.bottom - last.bottom).toFixed(1),
        gapAboveFirst: +(first.top - box.top).toFixed(1),
        firstVisible: first.top >= box.top - 1,
        jump: !!document.querySelector('.cd-jump-bottom'),
      }
    })
    const { page: short } = await createPage('zinc', 1440, 900, undefined, 'moyu')
    await short.goto(base + '/workbench')
    await short.locator('.cd-input').fill('短会话顶对齐验证')
    await short.locator('.cd-send').click()
    await short.waitForFunction(() => document.querySelector('.cd-msg-assistant .cd-answer')?.textContent.includes('隔离的界面测试回答'))
    await short.waitForTimeout(700)
    const shortM = await bodyMetrics(short)
    assert.equal(shortM.expanded, true, `asking must expand the dock: ${JSON.stringify(shortM)}`)
    assert(shortM.scrollHeight <= shortM.bodyHeight + 1, `short thread should not overflow: ${JSON.stringify(shortM)}`)
    // 2026-11-21：短会话从**顶部**开始排（此前被零高空节点顶到最下面，标题栏与
    // 第一条消息之间空出一大段）。空出来的地方留在下方，靠输入框那侧。
    assert(shortM.firstVisible, `short thread must start at the top of the body: ${JSON.stringify(shortM)}`)
    assert(shortM.gapAboveFirst <= 24, `short thread must not float below the header: ${JSON.stringify(shortM)}`)
    assert.equal(shortM.jump, false, 'no jump control when everything is visible')
    await short.locator('.cd-body').hover()
    await short.mouse.wheel(0, -160)
    await short.waitForTimeout(150)
    assert.equal(await short.locator('.cd-jump-bottom').count(), 0, 'wheel on a short thread must not pretend to leave the bottom')
    await short.screenshot({ path: path.join(output, 'chatdock-top-anchored.png') })
    report.interactions.push('短会话从顶部开始排、空出空间在下方，无溢出时上滚不出现「回到底部」')
    await short.close()

    const longText = Array.from({ length: 40 }, (_, i) => `- 第 ${i + 1} 行：滚动回归的长回答，用来确认消息区可以正常溢出，且从顶上还能回到底部。`).join('\n')
    const { page: long } = await createPage('zinc', 1440, 900, longText, 'moyu')
    await long.goto(base + '/workbench')
    await long.locator('.cd-input').fill('长会话滚动验证')
    await long.locator('.cd-send').click()
    await long.waitForFunction(() => document.querySelector('.cd-msg-assistant .cd-answer')?.textContent.includes('第 40 行'))
    await long.waitForTimeout(900)
    const atBottom = await bodyMetrics(long)
    assert(atBottom.scrollHeight - atBottom.bodyHeight > 200, `long thread should overflow: ${JSON.stringify(atBottom)}`)
    assert(atBottom.distance < 80, `answer must stay glued to the bottom: ${JSON.stringify(atBottom)}`)
    assert.equal(atBottom.jump, false, 'no jump control while at bottom')
    await long.evaluate(() => { const el = document.querySelector('.cd-body'); el.scrollTop = 0; el.dispatchEvent(new Event('scroll')) })
    await long.waitForTimeout(150)
    const upTop = await bodyMetrics(long)
    assert.equal(upTop.firstVisible, true, `first message must be reachable at scrollTop 0: ${JSON.stringify(upTop)}`)
    assert.equal(upTop.jump, true, 'jump control appears after scrolling up')
    await long.screenshot({ path: path.join(output, 'chatdock-scrolled-up.png') })
    await long.locator('.cd-jump-bottom').click()
    await long.waitForTimeout(500)
    const back = await bodyMetrics(long)
    assert(back.distance < 8, `jump control must return to the newest message: ${JSON.stringify(back)}`)
    assert.equal(back.jump, false, 'jump control hides once back at bottom')
    report.interactions.push('长会话溢出后可到顶、上翻出现「回到底部」、点击回到最新')
    await long.close()
  }
  // 2026-12 第三轮：顶部主导航 / 右侧会话与知识库栏 / 问答模式完整设置 / 跨模式页内链接。
  {
    const { page } = await createPage('harness', 1440, 900)
    await page.goto(base + '/')
    await page.locator('.home-layout .home-composer .composer textarea').waitFor()
    assert.equal(await page.locator('.tnav-mode').count(), 2, 'top nav should expose only product-level modes: AI 问答 / 代码工作台')
    assert.deepEqual((await page.locator('.tnav-mode').allInnerTexts()).map(t => t.trim()), ['AI 问答', '代码工作台'])
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), 'AI 问答')
    assert.equal(await page.locator('.ask-side').isVisible(), true, 'desktop should dock the right sessions & knowledge rail')
    assert.equal(await page.locator('.ask-side .dsh-knowledge').isVisible(), true)
    assert.equal(await page.locator('.ask-body > .composer-wrap').count(), 0, 'home composer must stay embedded under the hero')
    assert.equal(await page.locator('.ask-side .dsh-k-meta').innerText(), '项目内共享 · 回答可溯源', 'rail should mark knowledge as project-shared')

    // 对话内页签：知识库 / 上下文 / 编队不再占全站顶栏；进入后仍显示当前对话标题
    const askTabTexts = (await page.locator('.ask-subtab').allInnerTexts()).map(t => t.replace(/\s+/g, ' ').trim())
    assert.equal(askTabTexts.length, 6, 'conversation tabs should be 对话 / 出处 / 轨迹 / 知识库 / 上下文 / 编队')
    assert.ok(askTabTexts[3].startsWith('知识库') && askTabTexts[4] === '上下文' && askTabTexts[5] === '编队')
    await page.locator('.ask-subtab', { hasText: '知识库' }).click()
    await page.locator('.dsh-knowledge-panel').waitFor()
    assert.equal((await page.locator('.ask-subtab.active').innerText()).includes('知识库'), true)
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), 'AI 问答', 'top nav stays on AI 问答 while inside its conversation tabs')
    assert.equal(await page.locator('.ask-ctxbar').count(), 1, 'knowledge tab must keep the conversation context bar')
    assert.ok((await page.locator('.ask-ctxbar .tb-title').innerText()).trim().length > 0, 'knowledge tab must show which conversation it belongs to')
    const knScope = await page.locator('.kn-scope-note').innerText()
    assert.ok(knScope.includes('项目内对话共享') || knScope.includes('项目内对话共享'), 'knowledge scope should say it is shared inside the project')
    assert.ok(knScope.includes('当前对话') && knScope.includes('只属于这篇对话'), 'knowledge scope should name the current conversation for context usage')
    assert.equal(await page.locator('.ask-side').isVisible(), true)
    await page.locator('.ask-subtab', { hasText: '对话' }).click()
    await page.locator('.home-layout').waitFor()
    assert.equal((await page.locator('.ask-subtab.active').innerText()).trim(), '对话')
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), 'AI 问答')

    await page.locator('.tnav-settings').click()
    await page.locator('.sv-box').waitFor()
    assert.equal((await page.locator('.sv-nav-item.on').innerText()).trim(), '外观', 'topbar gear should open full settings on the appearance tab')
    assert.deepEqual((await page.locator('.sv-nav-group').allInnerTexts()).map(t => t.trim()), ['概览', '模型与智能体', '连接与工具', '运行环境', '个性化'], 'settings nav should expose distinct grouped sections')
    assert.deepEqual((await page.locator('.sv-nav-item').allInnerTexts()).map(t => t.trim()), ['用量与费用', '模型', '智能体', '记忆', '网络搜索', 'MCP', '运行与引擎', '外观'], 'settings items should stay under their own groups without duplicate section names')
    assert.equal(await page.locator('.sv-nav-group[role="button"], .sv-nav-group[tabindex]').count(), 0, 'settings group captions should not pretend to be clickable buttons')
    await page.getByRole('button', { name: '记忆', exact: true }).click()
    const memoryLink = page.locator('.sv-hint a', { hasText: '打开上下文洞察' })
    await memoryLink.waitFor()
    await memoryLink.click()
    await page.locator('.rs').waitFor({ state: 'visible' })
    assert.equal(await page.locator('.sv-box').count(), 0, 'settings closes when jumping to the context panel')
    assert.equal((await page.locator('.rs-tab.on').innerText()).trim(), '上下文记忆')
    await page.locator('.rs-close').click()
    await page.locator('.rs').waitFor({ state: 'detached' })

    // 顶部能力入口：子 Agent 卡片墙 / 上下文记忆都开右侧面板；平台助手聚焦输入台
    await page.locator('.tnav-util[aria-label="子 Agent 卡片墙"]').click()
    await page.locator('.rs').waitFor({ state: 'visible' })
    assert.equal((await page.locator('.rs-tab.on').innerText()).trim(), '卡片墙')
    await page.locator('.rs-close').click()
    await page.locator('.rs').waitFor({ state: 'detached' })
    await page.locator('.tnav-util[aria-label="上下文记忆"]').click()
    await page.locator('.rs').waitFor({ state: 'visible' })
    assert.equal((await page.locator('.rs-tab.on').innerText()).trim(), '上下文记忆')
    await page.locator('.rs-close').click()
    await page.locator('.rs').waitFor({ state: 'detached' })
    await page.locator('.tnav-util[aria-label="平台助手"]').click()
    assert.equal(await page.evaluate(() => document.activeElement?.matches('.home-composer textarea, .composer-wrap textarea')), true, '平台助手 should focus the ask composer')
    report.interactions.push('顶部仅两模式、对话内知识库页签（带当前对话标题与归属说明）、完整设置外观、记忆直达与能力入口')

    // 切到代码工作台：右侧栏收起为抽屉；抽屉焦点、Escape 归还；顶部齿轮打开工作台外观设置
    await page.locator('.tnav-mode', { hasText: '代码工作台' }).click()
    await page.locator('.wb-topbar').waitFor()
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), '代码工作台')
    assert.equal(await page.locator('.ask-side').isVisible(), false, 'workbench mode uses the rail as a right drawer')
    assert.equal(await page.locator('.tnav-rail').isVisible(), true)
    await page.locator('.tnav-rail').click()
    await page.locator('.ask-side').waitFor({ state: 'visible' })
    assert.equal(await page.locator('.ask-main').evaluate(el => el.inert), true)
    assert.equal(await page.evaluate(() => document.querySelector('.ask-side').contains(document.activeElement)), true, 'drawer focus should move into the rail')
    await page.keyboard.press('Escape')
    await page.locator('.ask-side').waitFor({ state: 'hidden' })
    assert.equal(await page.locator('.ask-main').evaluate(el => el.inert), false)
    assert.equal(await page.evaluate(() => document.activeElement === document.querySelector('.tnav-rail')), true, 'Escape should return focus to the rail toggle')
    await page.locator('.tnav-settings').click()
    await page.locator('.sv-box').waitFor()
    assert.equal((await page.locator('.sv-nav-item.on').innerText()).trim(), '外观', 'workbench topbar gear should also open appearance')
    await page.getByRole('button', { name: '记忆', exact: true }).click()
    const wbMemoryLink = page.locator('.sv-hint a', { hasText: '打开上下文洞察' })
    await wbMemoryLink.waitFor()
    await wbMemoryLink.click()
    await page.locator('.rs').waitFor({ state: 'visible' })
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), 'AI 问答', 'memory link from workbench settings switches back to Ask mode')
    assert.equal(await page.locator('.sv-box').count(), 0)
    assert.equal((await page.locator('.rs-tab.on').innerText()).trim(), '上下文记忆')
    assert.equal(await page.locator('.ask-side').isVisible(), true, 'desktop Ask mode restores the docked right rail')
    await page.locator('.rs-close').click()
    await page.locator('.rs').waitFor({ state: 'detached' })
    report.interactions.push('工作台模式右栏抽屉焦点/Escape、顶部齿轮外观设置、设置页记忆链接跨模式回问答')
    await page.screenshot({ path: path.join(output, 'unified-navigation-settings-return.png') })
    await page.close()
  }
  // 2026-12 第九轮：390/320 手机设置页。旧版横向滚动把中文压成竖排，激活的「外观」在屏幕外。
  for (const width of [390, 320]) {
    const { page } = await createPage('harness', width, width === 390 ? 844 : 720)
    await page.goto(base + '/')
    await page.locator('.home-layout .home-composer textarea').waitFor()
    await page.locator('.tnav-settings').click()
    await page.locator('.sv-nav .sv-nav-item').first().waitFor()
    await page.waitForTimeout(180)
    const auditNav = () => page.evaluate(() => {
      const box = document.querySelector('.sv-box').getBoundingClientRect()
      const navEl = document.querySelector('.sv-nav')
      const nr = navEl.getBoundingClientRect()
      const items = [...document.querySelectorAll('.sv-nav-item')].map(el => {
        const b = el.getBoundingClientRect(); const cs = getComputedStyle(el)
        return { text: el.innerText.trim(), left: b.left, right: b.right, top: b.top, bottom: b.bottom, height: b.height, width: b.width, fs: parseFloat(cs.fontSize), ws: cs.whiteSpace, on: el.classList.contains('on'), clipped: el.scrollWidth > el.clientWidth + 1 }
      })
      return {
        overflow: document.documentElement.scrollWidth > innerWidth,
        box: { left: box.left, right: box.right, top: box.top, bottom: box.bottom },
        nav: { left: nr.left, right: nr.right, height: nr.height, clientWidth: navEl.clientWidth, scrollWidth: navEl.scrollWidth, overflowX: getComputedStyle(navEl).overflowX, overflowY: getComputedStyle(navEl).overflowY },
        groups: [...document.querySelectorAll('.sv-nav-group')].map(e => ({ text: e.innerText.trim(), display: getComputedStyle(e).display })),
        boxOverflow: document.querySelector('.sv-box').scrollWidth > document.querySelector('.sv-box').clientWidth + 1,
        items,
      }
    })
    const assertMobileNav = (nav, where) => {
      assert.equal(nav.overflow, false, where + ': 设置页不得产生页面横向溢出')
      assert.equal(nav.boxOverflow, false, where + ': 设置弹层内部不得横向溢出')
      assert.equal(nav.items.length, 8, where + ': 应有 8 个设置入口')
      assert.deepEqual(nav.groups.map(g => g.text), ['概览', '模型与智能体', '连接与工具', '运行环境', '个性化'])
      assert.ok(nav.groups.every(g => g.display === 'none'), where + ': 手机设置隐藏分组标题，避免被压成竖排')
      assert.ok(nav.nav.overflowX !== 'auto' && nav.nav.overflowX !== 'scroll', where + ': 手机导航改为换行，不再横向滚动')
      assert.ok(nav.nav.scrollWidth <= nav.nav.clientWidth + 1, where + ': 导航全部内容应在弹层宽度内')
      assert.deepEqual(nav.items.map(i => i.text), ['用量与费用', '模型', '智能体', '记忆', '网络搜索', 'MCP', '运行与引擎', '外观'])
      for (const item of nav.items) {
        assert.ok(item.left >= nav.box.left - .5 && item.right <= nav.box.right + .5 && item.top >= nav.box.top - .5 && item.bottom <= nav.box.bottom + .5, where + ': 入口 ' + item.text + ' 必须完整在弹层和视口内 ' + JSON.stringify(item))
        assert.ok(item.height >= 32 && item.height <= 44, where + ': 入口 ' + item.text + ' 高度 32–44px，实际 ' + item.height)
        assert.ok(item.width >= 40 && item.fs >= 11, where + ': 入口 ' + item.text + ' 应可读可点')
        assert.equal(item.ws, 'nowrap', where + ': 入口 ' + item.text + ' 不得逐字换行')
        assert.equal(item.clipped, false, where + ': 入口 ' + item.text + ' 文字不得被裁切')
      }
      assert.deepEqual(nav.items.filter(i => i.on).map(i => i.text), ['外观'], where + ': 默认应激活外观并可见')
    }
    const askNav = await auditNav()
    assertMobileNav(askNav, `ask-${width}`)
    const navMeasure = await page.evaluate(measure, '.sv-nav')
    assert.equal(navMeasure.failures.length, 0, `${width} 手机设置导航文字对比度不足: ${JSON.stringify(navMeasure.failures)}`)
    for (const [name, needle] of [['模型', '模型'], ['记忆', '记忆'], ['外观', '外观']]) {
      await page.getByRole('button', { name, exact: true }).click()
      await page.waitForTimeout(160)
      const now = await auditNav()
      assert.equal(now.items.find(i => i.on)?.text, name)
      const active = now.items.find(i => i.on)
      assert.ok(active.left >= now.box.left && active.right <= now.box.right && active.top >= now.box.top && active.bottom <= now.box.bottom, '切换后激活入口应完整可见')
      assert.ok(now.items.filter(i => i.on).length === 1, '任何时候只能有一个激活设置入口')
      const heading = await page.locator('.sv-panel:visible .sv-h4').first().innerText()
      assert.ok(heading.includes(needle), `手机设置切到「${name}」后面板标题应切换，实际: ${heading}`)
    }
    await page.keyboard.press('Escape')
    await page.locator('.sv-box').waitFor({ state: 'hidden' })
    assert.equal(await page.locator('.ask-side').isVisible(), false, '手机抽屉保持收起')
    // 工作台齿轮在手机上也打开同一设置面板
    await page.locator('.tnav-mode', { hasText: '代码工作台' }).click()
    await page.locator('.wb-topbar').waitFor()
    await page.locator('.tnav-settings').click()
    await page.locator('.sv-nav .sv-nav-item').first().waitFor()
    await page.waitForTimeout(180)
    assertMobileNav(await auditNav(), `workbench-${width}`)
    await page.keyboard.press('Escape')
    await page.locator('.sv-box').waitFor({ state: 'hidden' })
    report.interactions.push(`${width}px 手机设置：8 个入口以 pill 换行全部可见、外观默认高亮、切换模型/记忆/外观更新面板、问答与工作台入口一致`)
    await page.screenshot({ path: path.join(output, `settings-mobile-${width}.png`) })
    await page.close()
  }
  // 2026-12 第七轮：知识库 / 运行洞察回到当前对话主区后的回归。
  // 对比度 + 溢出：3 皮肤 × 3 宽度；当前对话上下文 / 当前对话编队 / 历史账本(上下文+编队) / 知识库页签均纳入采样。
  // 默认范围必须是当前对话；历史账本需显式点击「历史账本」才会出现，避免跨对话混算。
  for (const skin of ['harness', 'moyu-night', 'zinc']) {
    for (const width of [1440, 1024, 390]) {
      const { page } = await createPage(skin, width, width === 390 ? 844 : 900)
      await page.goto(base + '/')
      await page.locator('.home-layout .home-composer textarea').waitFor()
      await page.locator('.ask-subtab', { hasText: '上下文' }).click()
      await page.locator('.ins-conv-context').waitFor()
      await page.evaluate(() => document.fonts.ready)
      await page.waitForTimeout(180)
      let metrics = await page.evaluate(measure)
      report.cases.push({ page: 'insights-conversation-context', skin, width, ...metrics })
      assert.equal(metrics.overflow, false, 'conversation context ' + skin + ' ' + width + ' overflow')
      if (width === 1440) {
        await page.screenshot({ path: path.join(output, 'product-insights-' + skin + '-' + width + '.png') })
        await page.evaluate(() => { document.querySelector('.ins-scroll').scrollTop = 700 })
        await page.waitForTimeout(180)
        metrics = await page.evaluate(measure)
        report.cases.push({ page: 'insights-conversation-context-lower', skin, width, ...metrics })
        await page.evaluate(() => { document.querySelector('.ins-scroll').scrollTop = 0 })
        // 当前对话 · 编队
        await page.locator('.ask-subtab', { hasText: '编队' }).click()
        await page.locator('.ins-conv-fleet').waitFor()
        await page.waitForTimeout(200)
        metrics = await page.evaluate(measure)
        report.cases.push({ page: 'insights-conversation-fleet', skin, width, ...metrics })
        // 历史账本 · 编队（项目档案） + 下半屏
        await page.locator('.ins-scope-btn', { hasText: '历史账本' }).click()
        await page.locator('.ins-fleet').waitFor()
        await page.waitForTimeout(220)
        metrics = await page.evaluate(measure)
        report.cases.push({ page: 'insights-history-fleet', skin, width, ...metrics })
        await page.evaluate(() => { document.querySelector('.ins-scroll').scrollTop = 900 })
        await page.waitForTimeout(180)
        metrics = await page.evaluate(measure)
        report.cases.push({ page: 'insights-history-fleet-lower', skin, width, ...metrics })
        // 历史账本 · 上下文（切页后范围仍保留为历史账本）
        await page.evaluate(() => { document.querySelector('.ins-scroll').scrollTop = 0 })
        await page.locator('.ask-subtab', { hasText: '上下文' }).click()
        await page.locator('.ins-context').waitFor()
        await page.waitForTimeout(240)
        metrics = await page.evaluate(measure)
        report.cases.push({ page: 'insights-history-context', skin, width, ...metrics })
        await page.evaluate(() => { document.querySelector('.ins-scroll').scrollTop = 1100 })
        await page.waitForTimeout(180)
        metrics = await page.evaluate(measure)
        report.cases.push({ page: 'insights-history-context-lower', skin, width, ...metrics })
      }
      // 知识库页签：所有宽度纳入对比度采样
      await page.locator('.ask-subtab', { hasText: '知识库' }).click()
      await page.locator('.kn-scope-note').waitFor()
      await page.waitForTimeout(220)
      metrics = await page.evaluate(measure)
      report.cases.push({ page: 'ask-knowledge-conversation', skin, width, ...metrics })
      assert.equal(metrics.overflow, false, 'knowledge tab ' + skin + ' ' + width + ' overflow')
      // 第九轮可读性：所有可见文字 ≥11px；说明正文 ≥12px（采样当前/历史、上下文/编队、知识库全部已测页面）。
      for (const c of report.cases.filter(c => c.skin === skin && c.width === width && Array.isArray(c.typeViolations) &&
        (c.page.startsWith('insights-') || c.page === 'ask-knowledge-conversation' || c.page === 'workbench'))) {
        assert.deepEqual(c.typeViolations, [], `${c.page} ${skin} ${width}: 可见文字小于 11px ${JSON.stringify(c.typeViolations.slice(0, 5))}`)
        assert.deepEqual(c.bodyViolations, [], `${c.page} ${skin} ${width}: 说明正文小于 12px ${JSON.stringify(c.bodyViolations.slice(0, 5))}`)
      }
      await page.close()
    }
  }
  {
    const { page, insightsCalls } = await createPage('harness', 1440, 900)
    await page.goto(base + '/')
    await page.locator('.home-layout .home-composer textarea').waitFor()
    // 先进入有内容的历史会话，确保「当前对话」标题与上下文统计都绑定到这个会话（而不是新对话）。
    await page.locator('.rail .sess-item').filter({ has: page.locator('.sess-copy strong', { hasText: /^项目架构与入口分析$/ }) }).locator('.sess-main').click()
    await page.locator('.chat-col .answer').first().waitFor()
    await page.waitForTimeout(300)
    assert.equal((await page.locator('.ask-ctxbar .tb-title').innerText()).trim(), '项目架构与入口分析')
    const navLabels = await page.locator('.tnav-mode').allInnerTexts()
    assert.deepEqual(navLabels.map(t => t.trim()), ['AI 问答', '代码工作台'], 'global nav should only carry product-level modes')
    const askTabs = (await page.locator('.ask-subtab').allInnerTexts()).map(t => t.replace(/\s+/g, ' ').trim())
    assert.equal(askTabs.length, 6, 'conversation tabs should be 对话 / 出处 / 轨迹 / 知识库 / 上下文 / 编队')
    assert.ok(askTabs[3].startsWith('知识库') && askTabs[4] === '上下文' && askTabs[5] === '编队')

    // 1) 默认打开「上下文」：只统计当前对话，不出现历史账本的 665 轮 / Token 环形图
    await page.locator('.ask-subtab', { hasText: '上下文' }).click()
    await page.locator('.ins-conv-context').waitFor()
    assert.equal((await page.locator('.ask-subtab.active').innerText()).includes('上下文'), true)
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), 'AI 问答')
    assert.ok((await page.locator('.ins-head-embed h2').innerText()).includes('当前对话的上下文'))
    assert.ok((await page.locator('.ins-scope-strip').innerText()).includes('当前对话范围'))
    assert.equal(await page.locator('.ins-kpi').count(), 5, 'conversation context should show five KPIs')
    assert.equal(await page.locator('.ins-turn-card .ins-rhythm-bar').count(), 3, 'turn chart should plot only current conversation turns')
    assert.equal(await page.locator('.ins-tool-row').count(), 3, 'tool breakdown should list only current conversation tools')
    assert.equal(await page.locator('.ins-donut').count(), 0, 'conversation scope must not show history ledger donuts')
    assert.equal(await page.locator('.ins-conv-ctx-card').count(), 1)
    assert.equal(await page.locator('.ask-side').isVisible(), true, 'conversation tabs keep the docked rail on desktop')
    const callsBefore = insightsCalls()
    await page.locator('.ins-refresh').click()
    for (let n = 0; n < 30 && insightsCalls() <= callsBefore; n += 1) await page.waitForTimeout(50)
    await page.waitForFunction(() => { const b = document.querySelector('.ins-refresh'); return !!b && !b.disabled })
    assert.ok(insightsCalls() > callsBefore, 'refresh should re-read /api/insights/overview')

    // 2) 显式切到「历史账本」：才显示跨对话 Token/耗时/注入，并持续标明不代表当前对话
    await page.locator('.ins-scope-btn', { hasText: '历史账本' }).click()
    await page.locator('.ins-context').waitFor()
    assert.ok((await page.locator('.ins-head-embed h2').innerText()).includes('历史账本'))
    assert.ok((await page.locator('.ins-scope-strip').innerText()).includes('不代表当前对话'))
    assert.equal(await page.locator('.ins-donut').count(), 2, 'history context should show ledger token and timing donuts')
    assert.equal(await page.locator('.ins-layer-row').count(), 4, 'history ledger should render four memory layers')
    assert.equal(await page.locator('.ins-rhythm-bar').count(), 12, 'history rhythm should plot the sampled ledger turns')
    assert.equal(await page.locator('.ins-latest-preview').count(), 1)

    // 3) 切回当前对话 + 编队：只列本会话成员；不能混入历史归档子 Agent / 459 次子运行
    await page.locator('.ins-scope-btn', { hasText: '当前对话' }).click()
    await page.locator('.ins-conv-context').waitFor()
    await page.locator('.ask-subtab', { hasText: '编队' }).click()
    await page.locator('.ins-conv-fleet').waitFor()
    assert.ok((await page.locator('.ins-head-embed h2').innerText()).includes('当前对话的编队'))
    assert.equal(await page.locator('.ins-solo-panel').count(), 1, 'solo current conversation should use the compact main-agent summary')
    assert.equal(await page.locator('.ins-solo-facts .ins-solo-fact').count(), 4, 'solo summary should surface the four conversation facts')
    const soloText = await page.locator('.ins-solo-panel').innerText()
    assert.ok(soloText.includes('平台助手') && soloText.includes('独立完成 3 轮 / 4 条消息'), 'solo summary should explain who completed the current conversation and its size')
    assert.ok(soloText.includes('0 子 Agent · 独立完成'), 'solo summary should state there are no subagents')
    assert.equal(await page.locator('.ins-net-main').count(), 0, 'solo current conversation should not draw an oversized one-node network')
    assert.equal(await page.locator('.ins-net-node').count(), 0, 'current conversation fleet must not include archived project subagents')
    assert.equal(await page.locator('.ins-member-row').count(), 0, 'solo current conversation should fold the single-member roster into the summary instead of repeating it')
    assert.equal(await page.locator('.ins-agent-detail').count(), 0, 'solo current conversation should not repeat the same main agent in a third card')
    const soloCompose = await page.locator('.ins-compose-card').innerText()
    assert.ok(soloCompose.includes('当前对话委派与协作') && soloCompose.includes('当前会话委派树'), 'solo right card should focus on delegation and collaboration')
    const soloDelegation = (await page.locator('.ins-delegation-chips .ins-mini-stat').allInnerTexts()).map(t => t.replace(/\s+/g, ' ').trim())
    assert.equal(soloDelegation.length, 3, 'solo right card should keep three compact delegation stats')
    assert.ok(soloDelegation.some(t => t.includes('节点 1')) && soloDelegation.some(t => t.includes('待处理 0')) && soloDelegation.some(t => t.includes('告警 0')), `solo delegation stats should read node 1 / pending 0 / alerts 0: ${JSON.stringify(soloDelegation)}`)
    assert.equal(await page.locator('.ins-instance').count(), 0, 'history subagent instances must not show in current conversation scope')
    const convNote = await page.locator('.ins-conv-note').innerText()
    assert.ok(convNote.includes('不在本页指标里') && convNote.includes('项目档案里另有 3 个已归档子 Agent'), 'current fleet should explicitly park archive outside current conversation')

    // 4) 历史账本 · 编队：显式进入后才出现项目档案网络 / 历史实例；节点可选中、指标可切
    await page.locator('.ins-scope-btn', { hasText: '历史账本' }).click()
    await page.locator('.ins-fleet').waitFor()
    assert.equal(await page.locator('.ins-net-node').count(), 3, 'project archive network should include restored subagents')
    assert.equal(await page.locator('.ins-fleet-svg path').count(), 2, 'Fleet timeline should draw an area and a line')
    assert.equal(await page.locator('.ins-instance').count(), 6, 'subagent sessions should be ranked')
    await page.locator('.ins-net-node').nth(1).click()
    assert.ok((await page.locator('.ins-agent-detail').innerText()).includes('检索专员 · fixture2'), 'clicking an archive node should show its dossier')
    await page.locator('.ins-toggle', { hasText: 'Tokens' }).click()
    assert.equal(await page.locator('.ins-toggle', { hasText: 'Tokens' }).getAttribute('aria-pressed'), 'true')

    // 5) 切到另一篇对话：先回该对话聊天页；再点「上下文」按新对话重新读取，标题与数据归属都跟着变
    const beforeTitle = await page.locator('.ask-ctxbar .tb-title').innerText()
    const target = page.locator('.rail .sess-item').filter({ has: page.locator('.sess-copy strong', { hasText: /^资料阅读记录 1$/ }) })
    await target.locator('.sess-main').click()
    await page.locator('.home-layout').waitFor()
    assert.equal((await page.locator('.ask-subtab.active').innerText()).trim(), '对话', 'switching conversation returns to chat first')
    assert.equal(await page.locator('.ins-pane').count(), 0, 'old conversation insights must unmount on session switch')
    const callsAfterSwitch = insightsCalls()
    await page.locator('.ask-subtab', { hasText: '上下文' }).click()
    await page.locator('.ins-conv-context').waitFor()
    await page.waitForFunction(() => { const b = document.querySelector('.ins-refresh'); return !!b && !b.disabled })
    const afterTitle = await page.locator('.ask-ctxbar .tb-title').innerText()
    assert.notEqual(afterTitle, beforeTitle, 'conversation context tab should name the newly selected conversation')
    assert.ok(insightsCalls() > callsAfterSwitch, 'opening 上下文 after switching conversation should fetch fresh conversation aggregates')
    assert.ok((await page.locator('.ins-scope-strip').innerText()).includes('当前对话范围'))

    // 6) 刷新保留该对话的「上下文」页签；顶部 AI 问答仍选中；工作台往返后回对话页
    await page.reload()
    await page.locator('.ins-conv-context').waitFor()
    assert.equal((await page.locator('.ask-subtab.active').innerText()).includes('上下文'), true, 'reload should keep the active conversation tab')
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), 'AI 问答')
    await page.locator('.tnav-mode', { hasText: '代码工作台' }).click()
    await page.locator('.wb-topbar').waitFor()
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), '代码工作台')
    assert.equal(await page.locator('.ask-side').isVisible(), false, 'workbench mode still uses the rail drawer')
    await page.locator('.tnav-mode', { hasText: 'AI 问答' }).click()
    await page.locator('.ask-ctxbar').waitFor()
    assert.equal((await page.locator('.tnav-mode.on').innerText()).trim(), 'AI 问答')
    assert.equal((await page.locator('.ask-subtab.active').innerText()).trim(), '对话', 'top-nav AI 问答 returns to the conversation chat tab')
    assert.equal(await page.locator('.ask-side').isVisible(), true)
    report.interactions.push('对话内运行洞察：六页签 / 当前对话默认范围 / 历史账本显式切换 / 刷新 / 当前与历史编队 / 切换会话按新对话重读 / 刷新保留页签 / 工作台往返回对话')
    await page.close()
  }
  {
    const { page, failInsights, allowInsights } = await createPage('harness', 1440, 900)
    failInsights()
    await page.goto(base + '/')
    await page.locator('.home-layout .home-composer textarea').waitFor()
    await page.locator('.ask-subtab', { hasText: '上下文' }).click()
    await page.locator('.ins-error-panel').waitFor()
    assert.equal(await page.locator('.ins-conv-context').count(), 0, 'failed read must not fall back to fake dashboards')
    assert.ok((await page.locator('.ins-error-panel').innerText()).includes('账本暂不可用'))
    allowInsights()
    await page.locator('.ins-primary-btn').click()
    await page.locator('.ins-conv-context').waitFor()
    assert.equal(await page.locator('.ins-error-panel').count(), 0)
    report.interactions.push('运行洞察读取失败显示错误与重试，不用假数据兜底；恢复后重新加载当前对话上下文')
    await page.close()
  }
  // 2026-12 第十轮：逐轮上下文用量快照、生成中自动刷新、无快照等待态。
  {
    const baseOverview = insightsFixture()
    const state = { chatResponded: false }
    const snap = (used, percent) => ({
      turn_id: 'own-3', ts: '2026-11-28T16:12:05', prompt_tokens: used, completion_tokens: 0,
      total_tokens: used, elapsed_ms: 0, context_window: 131072, prompt_budget: 120000,
      percent, history_tokens: 1800, compact_trigger_tokens: 96000, compact_percent: 2,
      level: 'ok', usage_source: 'turn_snapshot',
    })
    baseOverview.session.latest_token_turn = snap(5200, 4)
    baseOverview.conversation.by_turn[2] = {
      ...baseOverview.conversation.by_turn[2], context_used_tokens: 5200,
      context_window: 131072, context_percent: 4, compact_percent: 2,
    }
    const { page, insightsCalls } = await createPage('harness', 1440, 900, undefined, '', {
      state, chatDelayMs: 6200,
      insights: () => {
        if (!state.chatResponded) return baseOverview
        const next = structuredClone(baseOverview)
        next.session.latest_token_turn = snap(5800, 9)
        next.generated_at = '2026-11-28T16:26:05'
        return next
      },
    })
    await page.goto(base + '/')
    await page.locator('.home-layout .home-composer textarea').waitFor()
    await page.locator('.ask-subtab', { hasText: '上下文' }).click()
    const card = page.locator('.ins-conv-ctx-card')
    await card.waitFor()
    assert.ok((await card.innerText()).includes('已保存用量'), 'saved snapshot badge: ' + await card.innerText())
    assert.ok((await card.innerText()).includes('最近一轮收尾时保存的上下文占用'), 'saved snapshot caption')
    assert.ok((await page.locator('.ins-conv-context').innerText()).includes('预算 4%'))
    // 回对话发一条慢响应；生成中切到上下文，静默轮询必须在终态前发生，且不锁刷新按钮。
    await page.locator('.ask-subtab', { hasText: '对话' }).click()
    const input = page.locator('.home-layout .home-composer textarea')
    await input.fill('检查生成中的上下文自动刷新')
    await page.locator('.send-btn').click()
    await page.locator('.ask-subtab', { hasText: '上下文' }).click()
    await page.locator('.ins-conv-context').waitFor()
    const callsAtMount = insightsCalls()
    assert.ok((await page.locator('.ins-scope-strip').innerText()).includes('生成中自动更新'), 'generating status should be visible')
    for (let n = 0; n < 70 && insightsCalls() <= callsAtMount; n += 1) await page.waitForTimeout(100)
    assert.ok(insightsCalls() > callsAtMount, 'overview should auto-refresh while generation is still running')
    assert.equal(state.chatResponded, false, 'auto refresh must happen before the slow final response')
    assert.equal(await page.locator('.ins-refresh').isDisabled(), false, 'quiet refresh must not lock the manual refresh button')
    assert.ok((await card.innerText()).includes('预算 4%'), 'overview stays on saved snapshot until backend records the new turn')
    await page.waitForFunction(() => document.querySelector('.ins-conv-ctx-card')?.innerText.includes('预算 9%'), null, { timeout: 12000 })
    assert.ok((await card.innerText()).includes('已保存用量'))
    assert.equal(state.chatResponded, true)
    await page.screenshot({ path: path.join(output, 'product-context-saved-usage.png') })
    report.interactions.push('上下文用量快照：冷读显示已保存用量；生成中静默自动刷新且不锁按钮；终态后自动显示新快照')
    await page.close()
  }
  {
    const oldOverview = insightsFixture()
    oldOverview.session.latest_token_turn = null
    oldOverview.session.turns = 2
    for (const t of oldOverview.conversation.by_turn) {
      delete t.context_used_tokens
      delete t.context_window
      delete t.context_percent
      delete t.compact_percent
    }
    const { page } = await createPage('harness', 1440, 900, undefined, '', { insights: oldOverview })
    await page.goto(base + '/')
    await page.locator('.home-layout .home-composer textarea').waitFor()
    await page.locator('.ask-subtab', { hasText: '上下文' }).click()
    await page.locator('.ins-conv-context').waitFor()
    const cardText = await page.locator('.ins-conv-ctx-card').innerText()
    assert.ok(cardText.includes('等待实时快照'), 'legacy session without snapshot should show waiting badge: ' + cardText)
    assert.ok(cardText.includes('没有保存用量快照'), 'legacy waiting state should explain why')
    assert.ok(!cardText.includes('已保存用量'))
    report.interactions.push('旧会话无逐轮用量快照：显示等待态并说明原因，不估算旧轮')
    await page.close()
  }
  // 2026-12 第十轮：当前对话「主控 + 3 子 Agent」编队夹具。
  {
    const makeMulti = () => {
      const f = insightsFixture()
      f.conversation.title = '多 Agent 接口评审'
      f.conversation.turns = 4
      f.conversation.delegation_calls = 3
      const main = f.fleet.current_roster.items[0]
      const subs = [
        { agent_id: 'sub-ui-research', name: '检索专员 · 本会话A', role: 'researcher', role_label: '检索专员', status: 'active', status_label: '在线', message_count: 2, last_active: '2026-11-28T16:12:05', session_id: 'sub-ui-a', is_main: false, archive_source: '', chat_session_id: 'sub-ui-a', depth: 1 },
        { agent_id: 'sub-ui-review', name: '评审专员 · 本会话B', role: 'reviewer', role_label: '评审专员', status: 'pending', status_label: '等待处理', message_count: 1, last_active: '2026-11-28T16:13:05', session_id: 'sub-ui-b', is_main: false, archive_source: '', chat_session_id: 'sub-ui-b', depth: 1 },
        { agent_id: 'sub-ui-code', name: '实现专员 · 本会话C', role: 'coder', role_label: '实现专员', status: 'active', status_label: '在线', message_count: 3, last_active: '2026-11-28T16:14:05', session_id: 'sub-ui-c', is_main: false, archive_source: '', chat_session_id: 'sub-ui-c', depth: 1 },
      ]
      f.fleet.current_roster = { count: 4, restored_from_sessions: 0, other_project_sessions: 0, source: 'fixture', error: '', items: [main, ...subs] }
      f.session.turns = 4
      f.fleet.delegation = {
        nodes: [
          { id: 'main', parent_id: '', role: 'main', task: '主 Agent', depth: 0, status: 'active', children: 3 },
          { id: 'sub-ui-research', parent_id: 'main', role: 'researcher', task: '核对入口与路由', depth: 1, status: 'completed', children: 0 },
          { id: 'sub-ui-review', parent_id: 'main', role: 'reviewer', task: '复核接口契约', depth: 1, status: 'pending', children: 0 },
          { id: 'sub-ui-code', parent_id: 'main', role: 'coder', task: '实现并自测修复', depth: 1, status: 'active', children: 0 },
        ],
        pending_count: 1, alerts_count: 0,
        limits: { max_depth: 4, max_branches: 12, max_children: 4 },
        heartbeat: { interval_seconds: 15, stale_factor: 3 }, error: '',
      }
      return f
    }
    for (const [width, height] of [[1440, 900], [1024, 900], [390, 844]]) {
      const multi = makeMulti()
      const { page } = await createPage('harness', width, height, undefined, '', { insights: multi })
      await page.goto(base + '/')
      await page.locator('.home-layout .home-composer textarea').waitFor()
      await page.locator('.ask-subtab', { hasText: '编队' }).click()
      await page.locator('.ins-conv-fleet').waitFor()
      await page.waitForTimeout(180)
      assert.equal(await page.locator('.ins-solo-panel').count(), 0, 'multi-member fleet must not use the solo summary')
      assert.equal(await page.locator('.ins-net-node').count(), 3, 'network should plot exactly three subagents')
      assert.equal(await page.locator('.ins-net-main').count(), 1)
      assert.equal(await page.locator('.ins-conv-net-wrap').count(), 1)
      assert.equal(await page.locator('.ins-member-row').count(), 4, 'main + three subagents should be listed')
      const kpis = (await page.locator('.ins-kpi').allInnerTexts()).map(t => t.replace(/\s+/g, ' ').trim())
      assert.ok(kpis[0].includes('4') && kpis[0].includes('主控 1 · 子 Agent 3'), 'agent KPI: ' + kpis[0])
      assert.ok(kpis[2].includes('3') && kpis[3].includes('4'), 'sub/nodes KPI: ' + JSON.stringify(kpis))
      assert.ok((await page.locator('.ins-chip').first().innerText()).includes('3 个子 Agent'))
      assert.ok((await page.locator('.ins-conv-fleet').innerText()).includes('4 个成员'))
      const geometry = await page.evaluate(() => {
        const svg = document.querySelector('.ins-net-current-svg')
        const sb = svg.getBoundingClientRect()
        const labels = [...svg.querySelectorAll('.ins-net-label')].map(el => {
          const b = el.getBBox(); const r = el.getBoundingClientRect()
          return { text: el.textContent, x: b.x, y: b.y, w: b.width, h: b.height, within: r.left >= sb.left - 1 && r.right <= sb.right + 1 && r.top >= sb.top - 1 && r.bottom <= sb.bottom + 1 }
        })
        const overlaps = []
        for (let i = 0; i < labels.length; i += 1) {
          for (let j = i + 1; j < labels.length; j += 1) {
            const a = labels[i]; const b = labels[j]
            if (a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y) overlaps.push([a.text, b.text])
          }
        }
        const wrap = document.querySelector('.ins-conv-net-wrap')
        return { labels, overlaps, within: labels.every(l => l.within), scrollable: wrap.scrollWidth > wrap.clientWidth + 1, scrollLeft: Math.round(wrap.scrollLeft), pageOverflow: document.documentElement.scrollWidth > innerWidth }
      })
      assert.equal(geometry.labels.length, 4)
      assert.equal(geometry.within, true, 'network labels should stay inside SVG: ' + JSON.stringify(geometry.labels))
      assert.deepEqual(geometry.overlaps, [], 'network labels must not overlap: ' + JSON.stringify(geometry.labels))
      assert.equal(geometry.pageOverflow, false, 'multi fleet page should not overflow horizontally at ' + width)
      if (width === 390) {
        assert.equal(geometry.scrollable, true, 'mobile network should scroll inside its card rather than compress labels')
        assert.ok(geometry.scrollLeft > 0, 'mobile network should start centered on the main node: ' + geometry.scrollLeft)
        const swipeHint = page.locator('.ins-conv-net-swipe')
        assert.equal(await swipeHint.isVisible(), true, 'mobile multi-agent network must show the horizontal swipe cue')
        assert.ok((await swipeHint.innerText()).includes('左右滑动查看完整编队网络'))
        const sizes = await page.evaluate(() => ({
          scope: Math.min(...[...document.querySelectorAll('.ins-scope-btn')].map(el => el.getBoundingClientRect().height)),
          refresh: document.querySelector('.ins-refresh').getBoundingClientRect().height,
          member: Math.min(...[...document.querySelectorAll('.ins-member-row')].map(el => el.getBoundingClientRect().height)),
        }))
        assert.ok(sizes.scope >= 34 && sizes.refresh >= 36 && sizes.member >= 44, 'mobile insights touch targets: ' + JSON.stringify(sizes))
      }
      await page.evaluate(() => {
        const sc = document.querySelector('.ins-scroll')
        const card = document.querySelector('.ins-network-card')
        if (sc && card) sc.scrollTop = Math.max(0, card.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop - 88)
      })
      await page.waitForTimeout(220)
      await page.screenshot({ path: path.join(output, 'product-fleet-multi-' + width + '.png') })
      await page.locator('.ins-net-node').first().click()
      assert.equal(await page.locator('.ins-net-node.on').count(), 1)
      assert.equal(await page.locator('.ins-net-main.on').count(), 0)
      const detail = await page.locator('.ins-agent-detail').innerText()
      assert.ok(detail.includes('检索专员 · 本会话A') && detail.includes('当前对话子 Agent') && detail.includes('2 条消息'), 'subagent detail should match selected node: ' + detail)
      assert.equal(await page.locator('.ins-member-row.on').count(), 1)
      await page.locator('.ins-member-row').filter({ hasText: '实现专员 · 本会话C' }).click()
      assert.ok((await page.locator('.ins-agent-detail').innerText()).includes('实现专员 · 本会话C'))
      assert.ok((await page.locator('.ins-agent-detail').innerText()).includes('3 条消息'))
      report.interactions.push(width === 390
        ? '390px 当前对话多 Agent 编队：主控+3 子 Agent，卡片内横滑居中、无页面溢出、标签不重叠，触控目标 34–44px，节点与成员行选择同步'
        : width + 'px 当前对话多 Agent 编队：主控+3 子 Agent 网络/成员/KPI 同源，标签不重叠，点子节点与成员行切换详情')
      await page.close()
    }
    // 2026-12 回归：真实委派后的 roster 可能与 current_roster 完全相同；此时不能把当前子 Agent
    // 再误报成“其它会话的归档/历史子运行”，且带时区的最近活动应按本地时区展示。
    {
      const same = makeMulti()
      same.fleet.roster = structuredClone(same.fleet.current_roster)
      same.fleet.trace = { totals: { turns: 0, sessions: 0, tokens: 0, elapsed_ms: 0, llm_ms: 0, steps: 0, errors: 0, avg_elapsed_ms: 0 }, outcomes: [], timeline: [], top_sessions: [] }
      const utcStamp = '2026-12-27T07:37:04.627+00:00'
      same.fleet.current_roster.items[1].last_active = utcStamp
      const dt = new Date(utcStamp)
      const p2 = (n) => String(n).padStart(2, '0')
      const expectedLocal = p2(dt.getMonth() + 1) + '-' + p2(dt.getDate()) + ' ' + p2(dt.getHours()) + ':' + p2(dt.getMinutes())
      const { page } = await createPage('harness', 1440, 900, undefined, '', { insights: same })
      await page.goto(base + '/')
      await page.locator('.home-layout .home-composer textarea').waitFor()
      await page.locator('.ask-subtab', { hasText: '编队' }).click()
      await page.locator('.ins-conv-fleet').waitFor(); await page.waitForTimeout(250)
      assert.equal(await page.locator('.ins-net-node').count(), 3, 'same-roster fleet still renders all current subagents')
      assert.equal(await page.locator('.ins-conv-note').count(), 0, '当前成员与项目档案同源且无其它历史时不应出现归档/历史提示')
      assert.equal(await page.locator('.ins-hint').filter({ hasText: '已归档子 Agent' }).count(), 0)
      await page.locator('.ins-net-node').first().click(); await page.waitForTimeout(250)
      const detail = await page.locator('.ins-agent-detail').innerText()
      assert.ok(detail.includes('最近活动 ' + expectedLocal), 'UTC last_seen should be rendered in local time: wanted ' + expectedLocal + ', got ' + detail)
      assert.ok(!detail.includes('最近活动 07:37') || expectedLocal === '12-27 07:37', '子 Agent 时间不应直接展示 UTC 墙钟')
      report.interactions.push('真实多 Agent 回归：归档计数按当前成员差集为 0，不显示错误归档/历史提示；子 Agent UTC last_seen 转本地时区')
      await page.close()
    }
  }
  // 2026-12 第十轮：右栏隐藏零轮空会话 / 出处空态 / 无快照等待态。
  {
    const noSnap = insightsFixture()
    noSnap.session.latest_token_turn = null
    noSnap.session.turns = 2
    for (const t of noSnap.conversation.by_turn) {
      delete t.context_used_tokens
      delete t.context_window
      delete t.context_percent
      delete t.compact_percent
    }
    const { page } = await createPage('harness', 1440, 900, undefined, '', { insights: noSnap })
    await page.goto(base + '/')
    await page.locator('.rail .sess-item').first().waitFor()
    const titles = (await page.locator('.rail .sess-item .sess-copy strong').allInnerTexts()).map(t => t.trim())
    assert.equal(titles.length, 18, 'zero-turn empty ask/web placeholders should be hidden from the rail')
    assert.ok(!titles.includes('未命名空白问答') && !titles.includes('未命名空白工作台'))
    assert.equal((await page.locator('.rail .dsh-ws-count').innerText()).trim(), '18', 'rail count should exclude hidden blank placeholders')
    await page.locator('.rail .sess-item').filter({ has: page.locator('.sess-copy strong', { hasText: /^项目架构与入口分析$/ }) }).locator('.sess-main').click()
    await page.locator('.chat-col .answer').first().waitFor()
    await page.locator('.ask-subtab', { hasText: '出处' }).click()
    const empty = page.locator('.dsh-evidence-empty')
    await empty.waitFor()
    const emptyText = await empty.innerText()
    assert.ok(emptyText.includes('还没有标注出处的回答'), 'empty headline: ' + emptyText)
    assert.ok(emptyText.includes('已检查 1 轮回答') && emptyText.includes('1 轮没有写入'), 'empty copy should report checked turns: ' + emptyText)
    assert.ok(emptyText.includes('工具读过但没写进回答的文件不计入出处'), 'empty hint should distinguish visited vs cited')
    assert.equal(await empty.locator('button').count(), 2)
    await page.screenshot({ path: path.join(output, 'product-evidence-empty.png') })
    await empty.locator('.evidence-empty-primary').click()
    assert.ok((await page.locator('.ask-subtab.active').innerText()).includes('对话'))
    await page.locator('.ask-subtab', { hasText: '出处' }).click()
    await page.locator('.dsh-evidence-empty .evidence-empty-link').click()
    await page.locator('.ins-conv-context').waitFor()
    const ctxText = await page.locator('.ins-conv-ctx-card').innerText()
    assert.ok(ctxText.includes('等待实时快照'), 'old session without saved snapshot should wait: ' + ctxText)
    assert.ok(ctxText.includes('没有保存用量快照') && ctxText.includes('不估算'))
    assert.ok(!ctxText.includes('已保存用量'))
    await page.screenshot({ path: path.join(output, 'product-context-waiting.png') })
    report.interactions.push('右栏会话计数隐藏零轮占位；无引用出处空态说明检查轮数与工具/正文出处口径，按钮返回对话/上下文；缺失逐轮快照显示等待态')
    await page.close()
  }
  // 2026-12 第十轮：对话内执行轨迹按轮折叠、失败/工具筛选、筛选空态与键盘页签。
  {
    const richTurns = [
      { user: '第一轮：梳理入口', assistant: '第一轮回答正文。', trace: [
        { type: 'reasoning', text: '先判断仓库技术栈与入口。', elapsedMs: 120, at: 1795853401000 },
        { type: 'thought', text: '读取 README 与包配置。' },
        { type: 'action', text: 'read_file(path: README.md)', elapsedMs: 42, at: 1795853401200 },
        { type: 'observation', text: '读取成功：这是界面测试夹具。', ok: true, elapsedMs: 40, at: 1795853401242 },
        { type: 'action', text: 'run_command(command: npm test)', elapsedMs: 86, at: 1795853401300 },
        { type: 'observation', text: '命令失败：退出码 1，样本测试未通过。\n失败请求 +3（日志计数，不应另算失败）', ok: false, elapsedMs: 80, at: 1795853401386 },
        { type: 'reflection', text: '改用更小的组件测试范围。', at: 1795853401500 },
      ] },
      { user: '第二轮：核对成功路径', assistant: '第二轮回答正文。', trace: [
        { type: 'reasoning', text: '成功步骤的推理段落。' },
        { type: 'thought', text: '先读取配置文件。' },
        { type: 'action', text: 'read_file(path: package.json)', elapsedMs: 22 },
        { type: 'observation', text: '读取成功：脚本与依赖已记录。\n日志里的 失败 字样不计为失败。', ok: true, elapsedMs: 25 },
        { type: 'thought', text: '信息足够，可以直接回答。' },
      ] },
      { user: '第三轮：确认修复', assistant: '第三轮回答正文。', trace: [
        { type: 'thought', text: '复测只跑相关组件。' },
        { type: 'action', text: 'run_command(command: npm run test:node)', elapsedMs: 64 },
        { type: 'observation', text: '命令完成，相关测试全部通过。', ok: true, elapsedMs: 61 },
        { type: 'thought', text: '测试通过，可以收尾。' },
      ] },
    ]
    const successTurns = [
      { user: '无失败步骤的对话', assistant: '这里没有失败。', trace: [
        { type: 'thought', text: '直接回答即可。' },
        { type: 'action', text: 'read_file(path: docs/readme.md)', elapsedMs: 12 },
        { type: 'observation', text: '读取成功。', ok: true, elapsedMs: 10 },
      ] },
    ]
    const extraTurns = { 'ask-ui-fixture-0': richTurns, 'ask-ui-fixture-1': successTurns }
    for (const [width, height] of [[1440, 900], [390, 844]]) {
      const { page } = await createPage('harness', width, height, undefined, '', { sessionTurns: extraTurns })
      await page.goto(base + '/')
      await page.locator('.rail .sess-item').first().waitFor({ state: 'attached' })
      const pickHistory = async (title) => {
        if (width <= 920) {
          await page.locator('.tnav-rail').click()
          await page.waitForTimeout(180)
        }
        await page.locator('.rail .sess-item').filter({ has: page.locator('.sess-copy strong', { hasText: title }) }).locator('.sess-main').click()
        await page.locator('.chat-col .answer').first().waitFor()
        if (await page.locator('.ask-main').evaluate(el => el.inert)) {
          await page.keyboard.press('Escape')
          await page.waitForFunction(() => !document.querySelector('.ask-main').inert)
        }
      }
      await pickHistory(/^项目架构与入口分析$/)
      const activeTab = page.locator('.ask-subtab.active')
      await activeTab.focus()
      await page.keyboard.press('ArrowRight')
      assert.ok((await activeTab.innerText()).includes('出处'), 'ArrowRight should move to evidence tab')
      assert.equal(await page.locator('.ask-subtab[tabindex="0"]').count(), 1, 'roving tabindex should keep one tab stop')
      await activeTab.focus()
      await page.keyboard.press('End')
      assert.ok((await activeTab.innerText()).includes('编队'), 'End should move to last tab')
      await page.keyboard.press('Home')
      assert.ok((await activeTab.innerText()).includes('对话'), 'Home should return to first tab')
      await activeTab.focus()
      await page.keyboard.press('ArrowRight')
      await page.keyboard.press('ArrowRight')
      await page.locator('.dsh-trace-panel').waitFor()
      assert.equal((await page.locator('.dsh-trace-panel .dsh-panel-badge').innerText()).trim(), '16 个步骤')
      assert.equal(await page.locator('.trace-turn').count(), 3)
      assert.equal(await page.locator('.trace-turn.is-collapsed').count(), 2, 'only the latest turn should start expanded')
      assert.equal(await page.locator('.trace-turn-toggle[aria-expanded="true"]').count(), 1)
      assert.equal(await page.locator('.trace-step').count(), 4, 'only the latest turn rows should be in the DOM at first')
      assert.equal(await page.locator('.trace-step.is-failure').count(), 0)
      const firstToggle = page.locator('.trace-turn-toggle').first()
      await firstToggle.click()
      assert.equal(await firstToggle.getAttribute('aria-expanded'), 'true')
      assert.equal(await page.locator('.trace-step').count(), 11, 'opening first turn renders its 7 rows + latest 4')
      assert.equal(await page.locator('.trace-step.is-failure').count(), 1, 'only the structured failure observation is marked; log counters are not')
      assert.ok((await page.locator('.trace-step.is-failure').innerText()).includes('失败'))
      assert.equal(await page.locator('.trace-step').filter({ hasText: '成功步骤的推理段落' }).count(), 0, 'collapsed turn body should not be rendered')
      await page.locator('.trace-filter', { hasText: '仅失败' }).click()
      assert.equal(await page.locator('.trace-filter', { hasText: '仅失败' }).getAttribute('aria-pressed'), 'true')
      assert.equal(await page.locator('.trace-turn').count(), 1)
      assert.equal(await page.locator('.trace-step').count(), 1)
      assert.ok((await page.locator('.trace-filter-status').innerText()).includes('仅显示失败步骤：1 条，涉及 1 轮'))
      assert.equal(await page.locator('.trace-turn-toggle').first().getAttribute('aria-expanded'), 'true', 'matching turn opens automatically')
      await page.locator('.trace-filter', { hasText: '仅工具' }).click()
      assert.equal(await page.locator('.trace-turn').count(), 3)
      assert.equal(await page.locator('.trace-step').count(), 8)
      assert.equal(await page.locator('.trace-turn-toggle[aria-expanded="true"]').count(), 3)
      assert.equal(await page.locator('.trace-step.is-thought, .trace-step.is-reasoning, .trace-step.is-reflection').count(), 0)
      assert.equal(await page.locator('.trace-step').filter({ hasText: '成功步骤的推理段落' }).count(), 0)
      await page.locator('.trace-filter', { hasText: '全部' }).click()
      assert.equal(await page.locator('.trace-step').count(), 4, 'switching back to all resets manual expansion to the default latest-only')
      await page.locator('.trace-bulk-btn', { hasText: '全部展开' }).click()
      assert.equal(await page.locator('.trace-step').count(), 16)
      assert.equal(await page.locator('.trace-turn-toggle[aria-expanded="true"]').count(), 3)
      await page.locator('.trace-bulk-btn', { hasText: '全部收起' }).click()
      assert.equal(await page.locator('.trace-step').count(), 0)
      assert.equal(await page.locator('.trace-turn-toggle[aria-expanded="false"]').count(), 3)
      if (width === 390) {
        const targets = await page.evaluate(() => ({
          tabs: [...document.querySelectorAll('.ask-subtab')].map(e => e.getBoundingClientRect().height),
          navIcons: [...document.querySelectorAll('.tnav-icon')].map(e => [e.getBoundingClientRect().width, e.getBoundingClientRect().height]),
          filters: [...document.querySelectorAll('.trace-filter')].map(e => e.getBoundingClientRect().height),
          bulk: [...document.querySelectorAll('.trace-bulk-btn')].map(e => e.getBoundingClientRect().height),
          overflow: document.documentElement.scrollWidth > innerWidth,
        }))
        assert.ok(targets.tabs.every(h => h >= 34), 'mobile roving tabs touch height: ' + JSON.stringify(targets.tabs))
        assert.ok(targets.navIcons.every(([w, h]) => w >= 36 && h >= 36), 'mobile topnav icon targets: ' + JSON.stringify(targets.navIcons))
        assert.ok(targets.filters.every(h => h >= 36) && targets.bulk.every(h => h >= 36), 'trace filter touch targets: ' + JSON.stringify(targets))
        assert.equal(targets.overflow, false)
      }
      await page.locator('.trace-turn-toggle').last().click()
      await page.screenshot({ path: path.join(output, 'product-trace-fold-' + width + '.png') })
      if (width === 1440) {
        await page.locator('.trace-filter', { hasText: '仅失败' }).click()
        await pickHistory(/^资料阅读记录 1$/)
        await page.locator('.ask-subtab', { hasText: '轨迹' }).click()
        await page.locator('.dsh-trace-panel').waitFor()
        assert.ok((await page.locator('.trace-filter.on').innerText()).includes('全部'), 'session switch should reset trace filter to all')
        assert.equal(await page.locator('.trace-step').count(), 3)
        await page.locator('.trace-filter', { hasText: '仅失败' }).click()
        const filterEmpty = page.locator('.trace-filter-empty')
        await filterEmpty.waitFor()
        const filterEmptyText = await filterEmpty.innerText()
        assert.ok(filterEmptyText.includes('没有标记为失败的步骤') && filterEmptyText.includes('1 轮回答里没有匹配项'), 'filter empty state should explain no matches: ' + filterEmptyText)
        assert.equal(await page.locator('.trace-step').count(), 0)
        await page.locator('.trace-reset-btn').click()
        assert.equal(await page.locator('.trace-step').count(), 3)
        assert.equal(await page.locator('.trace-filter-empty').count(), 0)
      }
      report.interactions.push(width + 'px 对话内轨迹：键盘方向键/Home/End 页签、默认仅开最近轮、逐轮展开/收起、仅失败与仅工具筛选、全部展开/收起、切换会话重置' + (width === 390 ? '、触控目标与无溢出' : '、无失败筛选空态与重置'))
      await page.close()
    }
  }
  // 2026-12 第九轮：/trace 默认真实模型、来源/结果/搜索筛选、50 条分页、范围说明、token 仅会话保存。
  {
    const sourceKind = rec => {
      const p = String(rec.provider || '').trim().toLowerCase()
      if (!p) return 'unknown'
      return ['fake', 'mock', 'stub', 'test'].includes(p) ? 'test' : 'real'
    }
    const rawRows = [
      { ts: '2026-11-10T10:00:01', session_id: 'legacy-demo-01', turn_id: 'turn-legacy-01', provider: '', model: 'legacy-model', steps: [], prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, elapsed_ms: 70, llm_ms: 0, llm_calls: 0, outcome: 'format_stall' },
      { ts: '2026-11-10T10:00:02', session_id: 'legacy-demo-02', turn_id: 'turn-legacy-02', provider: '', model: 'legacy-model', steps: [], prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, elapsed_ms: 80, llm_ms: 0, llm_calls: 0, outcome: 'completed' },
    ]
    const testCount = 58
    for (let i = 0; i < testCount; i++) {
      const isLast = i === testCount - 1
      rawRows.push({
        ts: '2026-11-28T16:10:' + String(i).padStart(2, '0'),
        session_id: 'sub-test-' + String(i + 1).padStart(2, '0'), turn_id: 'turn-test-' + (i + 1),
        provider: i % 3 === 0 ? 'mock' : 'fake', model: i % 2 ? 'x' : 'mock',
        steps: i % 2 ? [] : [{ action: 'web_search', latency_ms: 60 + i % 10, ok: true }, { action: 'read_file', latency_ms: 30 + i % 7, ok: true }],
        prompt_tokens: i % 2 ? 0 : 10, completion_tokens: i % 2 ? 0 : 5, total_tokens: i % 2 ? 0 : 15,
        elapsed_ms: 200 + i, llm_ms: 120, llm_calls: 1,
        outcome: isLast ? 'failed' : (i === 56 ? 'format_stall' : (i === 55 ? 'empty' : 'completed')),
        error: isLast ? 'RuntimeError: mock 调用失败（界面夹具长错误：验证手机结果区占满整行与桌面错误列换行，整张卡片不被挤压）' : '',
      })
    }
    // 最新一条真实模型记录；整组 rawRows 按旧→新存放。
    rawRows.push({ ts: '2026-12-26T15:54:23', session_id: 'web-demo-fedcba9876543210', turn_id: 'turn-demo-error', provider: 'opencode', model: 'deepseek-v4.1-flash', steps: [], prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, elapsed_ms: 82534, llm_ms: 0, llm_calls: 0, outcome: 'failed', error: 'AuthenticationError: Error code: 401 - This API key has expired. Create a new API key in 0' })

    const traceResponse = query => {
      const p = new URLSearchParams(query)
      const source = ['all', 'real', 'unknown', 'test'].includes(p.get('source')) ? p.get('source') : 'all'
      const result = ['all', 'ok', 'issue'].includes(p.get('result')) ? p.get('result') : 'all'
      const q = (p.get('q') || '').trim().slice(0, 80)
      const pageSize = Math.max(1, Math.min(100, Number(p.get('page_size') || 50) || 50))
      let wantedPage = Math.trunc(Number(p.get('page') || 1))
      if (!Number.isFinite(wantedPage) || wantedPage < 1) wantedPage = 1
      const decorated = rawRows.map(r => ({ ...r, source: sourceKind(r) }))
      const counts = { all: decorated.length, real: 0, unknown: 0, test: 0 }
      for (const r of decorated) counts[r.source]++
      let filtered = decorated.filter(r => {
        if (source !== 'all' && r.source !== source) return false
        const ok = r.outcome === 'completed' || r.outcome === 'verbatim'
        if (result === 'ok' && !ok) return false
        if (result === 'issue' && ok) return false
        if (q && !['session_id', 'turn_id', 'provider', 'model'].some(k => String(r[k] || '').toLowerCase().includes(q.toLowerCase()))) return false
        return true
      })
      const aggregate = rows => ({
        turns: rows.length,
        total_tokens: rows.reduce((n, r) => n + Number(r.prompt_tokens || 0) + Number(r.completion_tokens || 0), 0),
        avg_elapsed_ms: rows.length ? Math.floor(rows.reduce((n, r) => n + Number(r.elapsed_ms || 0), 0) / rows.length) : 0,
        aborted: rows.filter(r => r.aborted).length,
        errors: rows.filter(r => r.error).length,
      })
      const summary = aggregate(filtered)
      filtered = filtered.slice().reverse()
      const total = filtered.length
      const totalPages = Math.ceil(total / pageSize)
      const page = totalPages === 0 ? 1 : Math.min(wantedPage, totalPages)
      const items = filtered.slice((page - 1) * pageSize, (page - 1) * pageSize + pageSize)
      return { ok: true, items, summary, source_counts: counts, page, page_size: pageSize, total, total_pages: totalPages, filters: { source, result, q } }
    }
    const routeTrace = async (page, mode, calls) => {
      await page.route('**/api/trace**', route => {
        const url = new URL(route.request().url())
        if (url.pathname !== '/api/trace') return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) })
        calls.push(url.search)
        if (mode.offline) return route.abort('failed')
        if (mode.error) return route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ ok: false, error: '界面测试：轨迹暂不可用' }) })
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(traceResponse(url.search)) })
      })
    }
    const traceState = page => page.evaluate(() => {
      const text = sel => (document.querySelector(sel)?.textContent || '').trim()
      const flat = s => String(s || '').split(String.fromCharCode(10)).join(' ')
      const rows = [...document.querySelectorAll('#tablewrap tbody tr')]
      const first = rows[0]
      return {
        tabs: [...document.querySelectorAll('.source-tab')].map(e => ({ source: e.dataset.source, label: e.querySelector('span').textContent.trim(), count: e.querySelector('b').textContent.trim(), pressed: e.getAttribute('aria-pressed'), disabled: e.disabled })),
        cards: [...document.querySelectorAll('#cards .card')].map(e => flat(e.innerText)),
        scope: text('#scopeNote'), scopeClass: document.querySelector('#scopeNote').className,
        rows: rows.length,
        firstTurn: first?.querySelector('.c-session .cell-sub')?.textContent || '',
        firstSource: first?.querySelector('.src-tag')?.textContent || '',
        firstText: first ? flat(first.innerText) : '',
        errorRows: document.querySelectorAll('#tablewrap tbody tr.has-error').length,
        pagerHidden: document.querySelector('#pager').hidden, pagerInfo: text('#pagerInfo'),
        prevDisabled: document.querySelector('#prevPage').disabled, nextDisabled: document.querySelector('#nextPage').disabled,
        topPagerHidden: document.querySelector('#pagerTop').hidden, topPagerDisplay: getComputedStyle(document.querySelector('#pagerTop')).display, topInfo: text('#pagerInfoTop'),
        resetHidden: document.querySelector('#resetFilters').hidden,
        emptyText: text('#tablewrap .empty'),
        overflow: document.documentElement.scrollWidth > innerWidth,
        tokenLS: localStorage.getItem('docmind.token'), tokenSS: sessionStorage.getItem('docmind.token'),
      }
    })
    const waitTrace = async (page, predicate, label) => {
      const start = Date.now()
      let last
      while (Date.now() - start < 9000) {
        last = await traceState(page)
        if (predicate(last)) return last
        await page.waitForTimeout(75)
      }
      assert.fail(label + ' 超时: ' + JSON.stringify(last).slice(0, 1400))
    }

    const mode = { error: false, offline: false }
    const calls = []
    const td = await browser.newPage({ viewport: { width: 1600, height: 1000 }, reducedMotion: 'reduce' })
    td.on('pageerror', e => report.errors.push(e.message))
    await td.addInitScript(() => { try { localStorage.setItem('docmind.token', 'fixture-legacy-token') } catch (e) {} })
    await routeTrace(td, mode, calls)
    await td.goto(base + '/trace')
    let st = await waitTrace(td, s => s.tabs[0]?.count === '1' && s.rows === 1, '默认真实模型')
    assert.deepEqual(st.tabs.map(t => [t.source, t.label, t.count, t.pressed]), [['real', '真实模型', '1', 'true'], ['unknown', '未标注', '2', 'false'], ['test', '测试 / 模拟', '58', 'false'], ['all', '全部账本', '61', 'false']])
    assert.ok(st.scope.includes('当前只统计真实模型 1 条') && st.scope.includes('测试 / 模拟 58 条') && st.scope.includes('未标注 2 条'), st.scope)
    assert.equal(st.scopeClass, 'scope-note')
    assert.ok(st.cards[0].includes('回答轮数 1') && st.cards[1].includes('累计 token 用量 0') && st.cards[4].includes('出错次数 1'), JSON.stringify(st.cards))
    assert.equal(st.firstTurn, 'turn-demo-error'); assert.equal(st.firstSource, '真实模型'); assert.ok(st.firstText.includes('AuthenticationError'))
    assert.equal(st.pagerHidden, false); assert.equal(st.pagerInfo, '第 1 / 1 页 · 共 1 条'); assert.equal(st.prevDisabled, true); assert.equal(st.nextDisabled, true)
    assert.equal(st.topPagerHidden, true); assert.equal(st.resetHidden, true); assert.equal(st.overflow, false)
    assert.equal(st.tokenLS, null); assert.equal(st.tokenSS, 'fixture-legacy-token')
    assert.equal(await td.locator('#token').inputValue(), 'fixture-legacy-token')

    // 切到测试/模拟：58 条分两页，第一页 50 条；最新是带长错误的记录。
    await td.locator('.source-tab[data-source="test"]').click()
    st = await waitTrace(td, s => s.tabs.find(t => t.source === 'test').pressed === 'true' && s.rows === 50 && s.pagerInfo.includes('共 58 条'), '测试第1页')
    assert.ok(st.scope.includes('当前只统计测试 / 模拟 58 条') && st.scope.includes('不计入真实模型用量'), st.scope)
    assert.ok(st.scopeClass.includes('is-warn'))
    assert.ok(st.cards[0].includes('回答轮数 58') && st.cards[1].includes('累计 token 用量 435') && st.cards[4].includes('出错次数 1'), JSON.stringify(st.cards))
    assert.equal(st.firstTurn, 'turn-test-58'); assert.equal(st.firstSource, '测试 / 模拟'); assert.equal(st.errorRows, 1)
    assert.ok(st.firstText.includes('mock 调用失败'))
    assert.equal(st.pagerInfo, '第 1 / 2 页 · 共 58 条'); assert.equal(st.prevDisabled, true); assert.equal(st.nextDisabled, false)
    assert.equal(st.topPagerHidden, false); assert.equal(st.topPagerDisplay, 'none'); assert.equal(st.resetHidden, false)

    const geo = await td.evaluate(() => {
      const ts = document.querySelector('.table-scroll'); const th = document.querySelector('table thead th'); const tr = document.querySelector('table tbody tr')
      const r = el => { const b = el.getBoundingClientRect(); return { top: b.top, bottom: b.bottom } }
      return { ts: r(ts), th: r(th), tr: r(tr), thPosition: getComputedStyle(th).position, scrollH: ts.scrollHeight, clientH: ts.clientHeight, overflow: document.documentElement.scrollWidth > innerWidth }
    })
    assert.equal(geo.overflow, false)
    assert.equal(geo.thPosition, 'sticky')
    assert.ok(Math.abs(geo.th.top - geo.ts.top) <= 2, '桌面表头应贴着独立滚动容器顶部: ' + JSON.stringify(geo))
    assert.ok(geo.th.bottom <= geo.tr.top + 1, '桌面表头不得遮住首行: ' + JSON.stringify(geo))
    assert.ok(geo.scrollH > geo.clientH + 100, '50 条应在容器内滚动，不撑高整页: ' + JSON.stringify(geo))
    const topBefore = geo.th.top
    await td.evaluate(() => { document.querySelector('.table-scroll').scrollTop = 160 })
    await td.waitForTimeout(160)
    const pinned = await td.evaluate(() => {
      const ts = document.querySelector('.table-scroll'); const th = document.querySelector('table thead th'); const top = el => el.getBoundingClientRect().top
      return { scrollTop: ts.scrollTop, tsTop: top(ts), thTop: top(th) }
    })
    assert.ok(pinned.scrollTop > 100)
    assert.ok(Math.abs(pinned.thTop - pinned.tsTop) <= 2 && Math.abs(pinned.thTop - topBefore) <= 2, '滚动后表头仍钉住: ' + JSON.stringify(pinned))
    await td.screenshot({ path: path.join(output, 'trace-overview-desktop.png') })

    // 下一页：8 条；筛选与翻页会进入查询参数。自动刷新保持当前来源与页码。
    await td.locator('#nextPage').click()
    st = await waitTrace(td, s => s.pagerInfo.includes('第 2 / 2 页') && s.rows === 8, '测试第2页')
    assert.equal(st.firstTurn, 'turn-test-8'); assert.equal(st.prevDisabled, false); assert.equal(st.nextDisabled, true)
    assert.equal(st.topPagerHidden, false)
    const beforeAuto = calls.length
    await td.locator('#auto').check()
    let autoQuery = null
    const autoStart = Date.now()
    while (Date.now() - autoStart < 5600) {
      if (calls.length > beforeAuto) { autoQuery = calls[calls.length - 1]; break }
      await td.waitForTimeout(100)
    }
    await td.locator('#auto').uncheck()
    assert.ok(autoQuery, '自动刷新应重新请求 /api/trace')
    const autoParams = new URLSearchParams(autoQuery)
    assert.equal(autoParams.get('source'), 'test'); assert.equal(autoParams.get('page'), '2'); assert.equal(autoParams.get('page_size'), '50'); assert.equal(autoParams.get('result'), 'all')
    st = await traceState(td)
    assert.ok(st.pagerInfo.includes('第 2 / 2 页') && st.rows === 8 && st.firstTurn === 'turn-test-8')

    // 结果筛选：仅异常/未完成 3 条（failed / format_stall / empty）。
    await td.locator('#prevPage').click()
    await waitTrace(td, s => s.pagerInfo.includes('第 1 / 2 页') && s.rows === 50, '回到第1页')
    await td.locator('#resultFilter').selectOption('issue')
    st = await waitTrace(td, s => s.pagerInfo.includes('共 3 条') && s.rows === 3, '仅异常结果')
    assert.ok(st.cards[0].includes('回答轮数 3') && st.cards[4].includes('出错次数 1'), JSON.stringify(st.cards))
    assert.ok(st.scope.includes('只看异常或未完成') && st.scope.includes('命中 3 条'), st.scope)
    assert.ok(st.topPagerHidden)
    await td.locator('#resultFilter').selectOption('all')
    await waitTrace(td, s => s.pagerInfo.includes('第 1 / 2 页') && s.rows === 50, '清掉结果筛选')
    // 搜索（Enter 立即查询）：只保留一轮；大小写不敏感。
    await td.locator('#traceSearch').fill('TURN-TEST-58')
    await td.locator('#traceSearch').press('Enter')
    st = await waitTrace(td, s => s.pagerInfo.includes('共 1 条') && s.rows === 1, '搜索轮次')
    assert.ok(st.scope.includes('搜索「TURN-TEST-58」') && st.scope.includes('命中 1 条'), st.scope)
    assert.equal(st.firstTurn, 'turn-test-58'); assert.equal(st.resetHidden, false); assert.ok(st.topPagerHidden)
    // 空态 + 查看全部账本（重置来源/结果/搜索）。
    await td.locator('#traceSearch').fill('no-such-record')
    await td.locator('#traceSearch').press('Enter')
    st = await waitTrace(td, s => s.rows === 0 && s.emptyText.includes('当前筛选下没有记录'), '空筛选态')
    assert.equal(st.pagerHidden, true); assert.ok(st.topPagerHidden); assert.ok(st.cards[0].includes('回答轮数 0'))
    assert.ok(st.emptyText.includes('查看全部账本') && st.resetHidden === false)
    await td.locator('#emptyShowAll').click()
    st = await waitTrace(td, s => s.tabs.find(t => t.source === 'all').pressed === 'true' && s.pagerInfo.includes('共 61 条') && s.rows === 50, '查看全部账本')
    assert.ok(st.scope.includes('当前为全部账本 61 条') && st.scope.includes('请勿当作真实用量'), st.scope)
    assert.ok(st.scopeClass.includes('is-warn'))
    assert.ok(st.cards[0].includes('回答轮数 61') && st.cards[1].includes('累计 token 用量 435') && st.cards[4].includes('出错次数 2'), JSON.stringify(st.cards))
    assert.equal(st.firstTurn, 'turn-demo-error'); assert.equal(st.firstSource, '真实模型')
    assert.equal(await td.locator('#traceSearch').inputValue(), '')
    assert.equal(await td.locator('#resultFilter').inputValue(), 'all')
    // 重置筛选回到默认真实模型。
    await td.locator('#resetFilters').click()
    st = await waitTrace(td, s => s.tabs.find(t => t.source === 'real').pressed === 'true' && s.pagerInfo.includes('共 1 条') && s.resetHidden, '重置筛选')
    assert.equal(st.firstTurn, 'turn-demo-error'); assert.ok(st.cards[0].includes('回答轮数 1'))
    // 清空账本确认必须说明不按当前筛选缩范围（本测试取消，不真的清空）。
    let dialogMsg = ''
    td.once('dialog', async d => { dialogMsg = d.message(); await d.dismiss() })
    await td.locator('#clear').click()
    await td.waitForTimeout(200)
    assert.ok(dialogMsg.includes('全部来源') && dialogMsg.includes('不受当前筛选限制'), '清空确认应说明范围: ' + dialogMsg)
    assert.equal(calls.filter(q => q.includes('/api/trace/clear')).length, 0)
    await td.close()

    // 平板：测试来源 50 行，容器横滑提示与表头不遮首行；页面无横向溢出。
    const tb = await browser.newPage({ viewport: { width: 1024, height: 768 }, reducedMotion: 'reduce' })
    tb.on('pageerror', e => report.errors.push(e.message))
    await routeTrace(tb, { error: false, offline: false }, [])
    await tb.goto(base + '/trace')
    await waitTrace(tb, s => s.rows === 1 && s.tabs[0]?.count === '1', '平板默认真实模型')
    await tb.locator('.source-tab[data-source="test"]').click()
    await waitTrace(tb, s => s.rows === 50 && s.tabs.find(t => t.source === 'test').pressed === 'true', '平板测试来源')
    assert.equal(await tb.locator('.table-hint').isVisible(), true, '平板应显示表格横向滑动提示')
    const tab = await tb.evaluate(() => {
      const ts = document.querySelector('.table-scroll'); const th = document.querySelector('table thead th'); const tr = document.querySelector('table tbody tr')
      return { overflow: document.documentElement.scrollWidth > innerWidth, scrollW: ts.scrollWidth, clientW: ts.clientWidth, thBottom: th.getBoundingClientRect().bottom, trTop: tr.getBoundingClientRect().top }
    })
    assert.equal(tab.overflow, false)
    assert.ok(tab.scrollW > tab.clientW + 100, '平板应保留完整列宽并横向滚动而不是压扁列: ' + JSON.stringify(tab))
    assert.ok(tab.thBottom <= tab.trTop + 1, '平板表头不得遮住首行')
    await tb.screenshot({ path: path.join(output, 'trace-overview-tablet.png') })
    await tb.close()

    // 手机：真实模型 1 条即错误卡（结果占满整行）；测试来源分页、顶部/底部分页可达、页面无横向溢出。
    const mb = await browser.newPage({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })
    mb.on('pageerror', e => report.errors.push(e.message))
    const mobileCalls = []
    await routeTrace(mb, { error: false, offline: false }, mobileCalls)
    await mb.goto(base + '/trace')
    st = await waitTrace(mb, s => s.rows === 1 && s.firstTurn === 'turn-demo-error', '手机默认真实错误')
    assert.equal(await mb.locator('.table-hint').isVisible(), false, '手机会用字段卡片，不显示表格横滑提示')
    const mob = await mb.evaluate(() => {
      const trs = [...document.querySelectorAll('table tbody tr')]; const first = trs[0]; const res = first.querySelector('td.c-result'); const r = el => { const b = el.getBoundingClientRect(); return { top: b.top, left: b.left, right: b.right, width: b.width, height: b.height } }
      const labels = [...first.querySelectorAll('td')].map(td => getComputedStyle(td, '::before').content)
      return { overflow: document.documentElement.scrollWidth > innerWidth, thead: getComputedStyle(document.querySelector('table thead')).display, rowDisplay: getComputedStyle(first).display, headerPos: getComputedStyle(document.querySelector('header')).position, row: r(first), result: r(res), rowWidth: r(first).width, labels, hasErrorClass: first.classList.contains('has-error'), errorRows: document.querySelectorAll('tbody tr.has-error').length, rows: trs.length }
    })
    assert.equal(mob.overflow, false, '手机轨迹卡片不得造成页面横向溢出')
    assert.equal(mob.thead, 'none', '手机隐藏桌面表头')
    assert.equal(mob.rowDisplay, 'grid', '手机行应为带字段标签的卡片')
    assert.equal(mob.headerPos, 'static', '手机页头应随内容滚走')
    assert.ok(mob.row.left >= 0 && mob.row.right <= 391, '手机卡片必须落在 390px 视口内: ' + JSON.stringify(mob.row))
    assert.ok(mob.result.width > mob.rowWidth * 0.85 && mob.result.left <= mob.row.left + 16, '错误行结果要占满整行: ' + JSON.stringify({ result: mob.result, rowWidth: mob.rowWidth, rowLeft: mob.row.left }))
    assert.equal(mob.hasErrorClass, true); assert.equal(mob.errorRows, 1)
    for (const label of ['"时间"', '"结果"', '"AI 做了哪些动作（耗时）"', '"会话 / 轮次编号"', '"模型"', '"总耗时"', '"token：提问 / 回答"']) assert.ok(mob.labels.includes(label), '手机字段标签缺失: ' + label + ' in ' + JSON.stringify(mob.labels))
    await mb.screenshot({ path: path.join(output, 'trace-overview-mobile-real.png') })
    await mb.locator('.source-tab[data-source="test"]').click()
    st = await waitTrace(mb, s => s.rows === 50 && s.tabs.find(t => t.source === 'test').pressed === 'true', '手机测试来源')
    assert.equal(st.topPagerHidden, false, '多页时手机顶部出现分页，避免滚 50 张卡片才能翻页')
    const mobileUi = await mb.evaluate(() => {
      const r = sel => { const b = document.querySelector(sel).getBoundingClientRect(); return { top: b.top, left: b.left, right: b.right, bottom: b.bottom, height: b.height } }
      return {
        top: r('#pagerTop'), topDisplay: getComputedStyle(document.querySelector('#pagerTop')).display,
        tabs: [...document.querySelectorAll('.source-tab')].map(e => e.getBoundingClientRect().height),
        search: r('#traceSearch').height, result: r('#resultFilter').height,
        topButtons: [r('#prevPageTop').height, r('#nextPageTop').height], bottomButtons: [r('#prevPage').height, r('#nextPage').height],
        overflow: document.documentElement.scrollWidth > innerWidth,
        topInfo: document.querySelector('#pagerInfoTop').textContent.trim(),
      }
    })
    assert.equal(mobileUi.overflow, false)
    assert.equal(mobileUi.topDisplay, 'flex')
    assert.ok(mobileUi.top.left >= 0 && mobileUi.top.right <= 391 && mobileUi.top.height >= 36, '顶部悬浮分页入口必须在首屏可达: ' + JSON.stringify(mobileUi.top))
    assert.ok(mobileUi.tabs.every(h => h >= 36), '手机来源页签高度至少 36px: ' + JSON.stringify(mobileUi.tabs))
    assert.ok(mobileUi.search >= 36 && mobileUi.result >= 36 && mobileUi.topButtons.every(h => h >= 36) && mobileUi.bottomButtons.every(h => h >= 36), '筛选与分页触控高度至少 36px: ' + JSON.stringify(mobileUi))
    assert.equal(mobileUi.topInfo, '第 1 / 2 页 · 共 58 条')
    await mb.screenshot({ path: path.join(output, 'trace-overview-mobile.png') })
    await mb.locator('#nextPageTop').click()
    st = await waitTrace(mb, s => s.pagerInfo.includes('第 2 / 2 页') && s.rows === 8 && s.firstTurn === 'turn-test-8', '手机下一页')
    const afterJump = await mb.evaluate(() => ({ toolsTop: Math.round(document.querySelector('#traceTools').getBoundingClientRect().top), scopeTop: Math.round(document.querySelector('#scopeNote').getBoundingClientRect().top), rows: document.querySelectorAll('tbody tr').length, topInfo: document.querySelector('#pagerInfoTop').textContent.trim(), bottomInfo: document.querySelector('#pagerInfo').textContent.trim() }))
    assert.ok(afterJump.toolsTop >= 0 && afterJump.toolsTop < 60 && afterJump.scopeTop < 180, '翻页后应回到列表顶部，而不是停在上一页底部: ' + JSON.stringify(afterJump))
    assert.equal(afterJump.topInfo, '第 2 / 2 页 · 共 58 条'); assert.equal(afterJump.bottomInfo, '第 2 / 2 页 · 共 58 条'); assert.equal(afterJump.rows, 8)
    await mb.screenshot({ path: path.join(output, 'trace-overview-mobile-page2.png') })
    await mb.close()

    // API 错误保留筛选条并可刷新恢复；完全离线（网络异常）显示 3 条演示并停用筛选/分页。
    const tmMode = { error: true, offline: false }
    const tmCalls = []
    const te = await browser.newPage({ viewport: { width: 1600, height: 1000 }, reducedMotion: 'reduce' })
    te.on('pageerror', e => report.errors.push(e.message))
    await routeTrace(te, tmMode, tmCalls)
    await te.goto(base + '/trace')
    await te.locator('#tablewrap .empty').waitFor()
    let errState = await te.evaluate(() => ({
      text: document.querySelector('#tablewrap .empty').textContent.trim(), scope: document.querySelector('#scopeNote').textContent.trim(),
      cards: document.querySelectorAll('#cards .card').length, pagerHidden: document.querySelector('#pager').hidden,
      navEnabled: [...document.querySelectorAll('.source-tab')].every(b => !b.disabled),
      resultEnabled: !document.querySelector('#resultFilter').disabled, searchEnabled: !document.querySelector('#traceSearch').disabled,
    }))
    assert.ok(errState.text.includes('读取失败') && errState.text.includes('轨迹暂不可用'), JSON.stringify(errState))
    assert.ok(errState.scope.includes('读取失败')); assert.equal(errState.cards, 0); assert.equal(errState.pagerHidden, true)
    assert.ok(errState.navEnabled && errState.resultEnabled && errState.searchEnabled, '错误态保留筛选条用于重试/切换')
    tmMode.error = false
    await te.locator('#refresh').click()
    st = await waitTrace(te, s => s.rows === 1 && s.firstTurn === 'turn-demo-error', '错误恢复')
    tmMode.offline = true
    await te.locator('#refresh').click()
    await te.locator('#demoNote.show').waitFor()
    let demoState = await te.evaluate(() => ({
      rows: document.querySelectorAll('#tablewrap tbody tr').length,
      disabledTabs: [...document.querySelectorAll('.source-tab')].every(b => b.disabled),
      resultDisabled: document.querySelector('#resultFilter').disabled, searchDisabled: document.querySelector('#traceSearch').disabled,
      pagerHidden: document.querySelector('#pager').hidden, topPagerHidden: document.querySelector('#pagerTop').hidden,
      scope: document.querySelector('#scopeNote').textContent.trim(), note: document.querySelector('#demoNote').textContent.trim(),
    }))
    assert.equal(demoState.rows, 3); assert.equal(demoState.disabledTabs, true); assert.equal(demoState.resultDisabled, true); assert.equal(demoState.searchDisabled, true)
    assert.equal(demoState.pagerHidden, true); assert.equal(demoState.topPagerHidden, true)
    assert.ok(demoState.scope.includes('示例演示数据') && demoState.note.includes('示例演示数据'), JSON.stringify(demoState))
    tmMode.offline = false
    await te.locator('#refresh').click()
    st = await waitTrace(te, s => s.rows === 1 && s.firstTurn === 'turn-demo-error' && s.scope.startsWith('当前只统计真实模型'), '离线后恢复')
    assert.equal(await te.locator('#demoNote').isVisible(), false)
    await te.close()

    // 手机/桌面设置对比度采样标签已在第九轮设置块覆盖；这里记录轨迹交互。
    report.interactions.push('/trace 轨迹总览：默认真实模型、范围说明、来源/结果/搜索筛选、50条分页、顶部手机翻页、空态/错误/离线演示恢复、清空范围确认与 token 仅迁移至 sessionStorage')
  }
  assert.equal(report.errors.length, 0, JSON.stringify(report.errors))
  assert.equal(report.writes.length, 0, `Unexpected writes: ${report.writes}`)
} finally {
  await fs.writeFile(path.join(output, 'product-ui-report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify(report, null, 2))
  await browser.close()
}
assert.equal(report.cases.flatMap(c => c.failures).length, 0, 'Rendered text contrast failures')
