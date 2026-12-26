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

function measure() {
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
  const roots = '.tnav, .ask-main, .ask-side, .ov, .ws-bar, .cd-empty, .cd-inputbar, .wb-topbar'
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
  return { overflow: document.documentElement.scrollWidth > innerWidth, pairs: pairs.length, minimum: Math.min(...pairs.map(p => p.ratio)), failures: pairs.filter(p => p.ratio + .01 < p.threshold) }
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

async function createPage(skin, width, height = 900, finalText = '这是隔离的界面测试回答，未调用真实模型。', palette = '') {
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
  const sessions = Array.from({ length: 18 }, (_, i) => ({ session_id: `ask-ui-fixture-${i}`, title: i === 0 ? '项目架构与入口分析' : `资料阅读记录 ${i}`, preview: '界面回归测试会话', updated_at: '2026-10-28T08:00:00Z' }))
  await page.route('**/api/**', async route => {
    const req = route.request()
    const pathname = new URL(req.url()).pathname
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
    if (pathname === '/api/sessions') return json({ ok: true, items: sessions })
    if (pathname.startsWith('/api/sessions/')) {
      if (req.method() === 'DELETE') return json({ ok: true })
      return json({ ok: true, session_id: pathname.split('/').at(-1), turns: pathname.endsWith('ask-ui-fixture-0') ? [{ user: '这个项目的入口在哪里？', assistant: '项目由前端界面和后端服务组成。\n\n## 接下来\n先阅读入口文件，再检查主要模块。' }] : [] })
    }
    if (pathname === '/api/turn/active') return json({ ok: true, turns: [] })
    if (pathname === '/api/insights/overview') {
      insightsCalls++
      if (insightsFail) return json({ ok: false, error: '界面测试：账本暂不可用' }, 503)
      return json(insightsFixture())
    }
    if (pathname === '/api/chat') {
      chatCalls++
      if (failChat) return json({ error: '界面测试：服务暂不可用' }, 503)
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
  // 2026-12 第七轮收尾：/trace 轨迹总览表头遮挡修复 + 窄屏卡片化 + 设置导航分组。
  {
    const completedRows = Array.from({ length: 13 }, (_, i) => ({
      ts: `2026-12-26T15:${String(10 + i).padStart(2, '0')}:02`, session_id: `web-demo-${String(i + 1).padStart(2, '0')}aabbccddeeff0011`, turn_id: `turn-demo-${i + 1}`,
      provider: 'fake', model: 'x', steps: [{ action: 'web_search', latency_ms: 60 + i, ok: true }, { action: 'read_file', latency_ms: 30 + i, ok: true }],
      prompt_tokens: 310 + i * 10, completion_tokens: 90 + i * 4, total_tokens: 400 + i * 14, elapsed_ms: 640 + i * 20, llm_ms: 420 + i * 10, llm_calls: 1, outcome: 'completed',
    }))
    const traceFixture = {
      ok: true,
      summary: { turns: completedRows.length + 1, total_tokens: 18640, avg_elapsed_ms: 4820, aborted: 0, errors: 1 },
      // /trace 用 slice().reverse() 展示（最新在前）；最新一条故意放末尾并带长错误，验证手机错误卡占满整行。
      items: [
        ...completedRows,
        { ts: '2026-12-26T15:54:23', session_id: 'web-demo-fedcba9876543210', turn_id: 'turn-demo-error', provider: 'opencode', model: 'deepseek-v4.1-flash', steps: [], prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, elapsed_ms: 82534, llm_ms: 0, llm_calls: 0, outcome: 'error', error: 'AuthenticationError: Error code: 401 - This API key has expired. Create a new API key in 0' },
      ],
    }
    const routeTrace = async (page) => {
      await page.route('**/api/trace**', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(traceFixture) }))
    }
    const watchTrace = (page) => page.on('pageerror', e => report.errors.push(e.message))
    // 桌面：表头相对 .table-scroll 正常吸附，绝不压到首行
    const td = await browser.newPage({ viewport: { width: 1600, height: 1000 }, reducedMotion: 'reduce' })
    watchTrace(td); await routeTrace(td)
    await td.goto(base + '/trace'); await td.locator('#tablewrap table tbody tr').first().waitFor(); await td.waitForTimeout(250)
    let geo = await td.evaluate(() => {
      const ts = document.querySelector('.table-scroll'); const th = document.querySelector('table thead th'); const tr = document.querySelector('table tbody tr')
      const r = (el) => { const b = el.getBoundingClientRect(); return { top: b.top, bottom: b.bottom, left: b.left, right: b.right } }
      return { ts: r(ts), th: r(th), tr: r(tr), thPosition: getComputedStyle(th).position, scrollH: ts.scrollHeight, clientH: ts.clientHeight, overflow: document.documentElement.scrollWidth > innerWidth }
    })
    assert.ok(Math.abs(geo.th.top - geo.ts.top) <= 2, `trace table header must sit at the top of its own scroll container, not 70px lower: ${JSON.stringify(geo)}`)
    assert.ok(geo.th.bottom <= geo.tr.top + 1, `trace table header must not overlap the first row: ${JSON.stringify(geo)}`)
    assert.equal(geo.thPosition, 'sticky')
    assert.ok(geo.scrollH > geo.clientH + 40, 'trace table body should scroll inside its own viewport instead of growing the whole page to 200 rows tall')
    assert.equal(geo.overflow, false)
    const topBefore = geo.th.top
    await td.evaluate(() => { document.querySelector('.table-scroll').scrollTop = 160 })
    await td.waitForTimeout(160)
    const pinned = await td.evaluate(() => {
      const ts = document.querySelector('.table-scroll'); const th = document.querySelector('table thead th'); const r = (el) => el.getBoundingClientRect().top
      return { scrollTop: ts.scrollTop, tsTop: r(ts), thTop: r(th) }
    })
    assert.ok(pinned.scrollTop > 100, 'trace table should be scrollable internally')
    assert.ok(Math.abs(pinned.thTop - pinned.tsTop) <= 2 && Math.abs(pinned.thTop - topBefore) <= 2, `trace table header must stay pinned while body scrolls: ${JSON.stringify(pinned)}`)
    await td.screenshot({ path: path.join(output, 'trace-overview-desktop.png') })
    await td.close()

    // 平板：提示可横向滑动看完整列；页面本身不出现横向溢出
    const tb = await browser.newPage({ viewport: { width: 1024, height: 768 }, reducedMotion: 'reduce' })
    watchTrace(tb); await routeTrace(tb)
    await tb.goto(base + '/trace'); await tb.locator('#tablewrap table tbody tr').first().waitFor(); await tb.waitForTimeout(250)
    assert.equal(await tb.locator('.table-hint').isVisible(), true, 'tablet should show the horizontal-scroll hint')
    const tab = await tb.evaluate(() => {
      const ts = document.querySelector('.table-scroll'); const th = document.querySelector('table thead th'); const tr = document.querySelector('table tbody tr')
      return { overflow: document.documentElement.scrollWidth > innerWidth, scrollW: ts.scrollWidth, clientW: ts.clientWidth, thBottom: th.getBoundingClientRect().bottom, trTop: tr.getBoundingClientRect().top }
    })
    assert.equal(tab.overflow, false)
    assert.ok(tab.scrollW > tab.clientW + 100, 'tablet trace table should scroll horizontally rather than crush columns')
    assert.ok(tab.thBottom <= tab.trTop + 1, 'tablet header must not overlap the first row')
    await tb.screenshot({ path: path.join(output, 'trace-overview-tablet.png') })
    await tb.close()

    // 手机：表头隐藏，每行变卡片；字段标签通过 data-label 呈现，页面无横向溢出
    const mb = await browser.newPage({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })
    watchTrace(mb); await routeTrace(mb)
    await mb.goto(base + '/trace'); await mb.locator('#tablewrap table tbody tr').first().waitFor(); await mb.waitForTimeout(250)
    assert.equal(await mb.locator('.table-hint').isVisible(), false, 'mobile uses cards, so the horizontal-scroll hint stays hidden')
    const mob = await mb.evaluate(() => {
      const trs = [...document.querySelectorAll('table tbody tr')]; const first = trs[0]; const res = first.querySelector('td.c-result'); const r = (el) => { const b = el.getBoundingClientRect(); return { top: b.top, left: b.left, right: b.right, width: b.width } }
      const labels = [...first.querySelectorAll('td')].map(td => getComputedStyle(td, '::before').content)
      return { overflow: document.documentElement.scrollWidth > innerWidth, thead: getComputedStyle(document.querySelector('table thead')).display, rowDisplay: getComputedStyle(first).display, headerPos: getComputedStyle(document.querySelector('header')).position, row: r(first), result: r(res), rowWidth: r(first).width, labels, hasErrorClass: first.classList.contains('has-error'), errorRows: document.querySelectorAll('tbody tr.has-error').length, rows: trs.length }
    })
    assert.equal(mob.overflow, false, 'mobile trace cards must not cause page-level horizontal overflow')
    assert.equal(mob.thead, 'none', 'mobile trace table should hide the desktop thead')
    assert.equal(mob.rowDisplay, 'grid', 'mobile trace rows should become labelled cards')
    assert.equal(mob.headerPos, 'static', 'mobile trace page header should scroll away instead of eating the viewport')
    assert.ok(mob.row.left >= 0 && mob.row.right <= 391, `mobile trace card must fit inside 390px viewport: ${JSON.stringify(mob.row)}`)
    assert.ok(mob.result.width > mob.rowWidth * 0.85 && mob.result.left <= mob.row.left + 16, `rows with a long error should give 结果 a full-width row instead of squeezing it into a narrow column: ${JSON.stringify({ result: mob.result, rowWidth: mob.rowWidth, rowLeft: mob.row.left })}`)
    assert.equal(mob.hasErrorClass, true); assert.equal(mob.errorRows, 1)
    for (const label of ['"时间"', '"结果"', '"AI 做了哪些动作（耗时）"', '"会话 / 轮次编号"', '"模型"', '"总耗时"', '"token：提问 / 回答"']) assert.ok(mob.labels.includes(label), `mobile trace field label missing: ${label} in ${JSON.stringify(mob.labels)}`)
    await mb.screenshot({ path: path.join(output, 'trace-overview-mobile.png') })
    await mb.close()
    report.interactions.push('/trace 轨迹总览：表头在独立滚动容器内吸附不遮首行、平板提示横滑、手机行转字段卡片且长错误占满整行')
  }
  assert.equal(report.errors.length, 0, JSON.stringify(report.errors))
  assert.equal(report.writes.length, 0, `Unexpected writes: ${report.writes}`)
} finally {
  await fs.writeFile(path.join(output, 'product-ui-report.json'), JSON.stringify(report, null, 2))
  console.log(JSON.stringify(report, null, 2))
  await browser.close()
}
assert.equal(report.cases.flatMap(c => c.failures).length, 0, 'Rendered text contrast failures')
