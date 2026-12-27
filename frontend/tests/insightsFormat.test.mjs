import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import {
  INSIGHT_PALETTE, countArchivedAgents, fmtAgo, fmtAvg, fmtCompact, fmtDate, fmtDuration, fmtInt, fmtPct,
  fmtShortDuration, fmtTs, outcomeColor, outcomeTone, providerLabel, roleColor, roleLabel,
  shortSessionId, snippet,
} from '../src/ask/insightsFormat.ts'

test('数值与百分比：千分位、紧凑单位、零值与极小占比', () => {
  assert.equal(fmtInt(665), '665')
  assert.equal(fmtInt(136408), '136,408')
  assert.equal(fmtInt(undefined), '0')
  assert.equal(fmtCompact(0), '0')
  assert.equal(fmtCompact(999), '999')
  assert.equal(fmtCompact(1000), '1.0k')
  assert.equal(fmtCompact(136408), '136.4k')
  assert.equal(fmtCompact(2361447), '2.36M')
  assert.equal(fmtCompact(1919000000), '1.92B')
  assert.equal(fmtPct(0, 0), '0%')
  assert.equal(fmtPct(1, 2), '50.0%')
  assert.equal(fmtPct(1, 10000), '<0.1%')
})

test('时长：毫秒 / 秒 / 分 / 小时的展示口径', () => {
  assert.equal(fmtAvg(3480), '3.48 秒')
  assert.equal(fmtAvg(2314063), '38.6 分')
  assert.equal(fmtDuration(392), '392 毫秒')
  assert.equal(fmtDuration(2314063), '38 分 34 秒')
  assert.equal(fmtDuration(3660000), '1 小时 1 分')
  assert.equal(fmtShortDuration(82534), '1.4m')
  assert.equal(fmtShortDuration(3480), '3.48s')
  assert.equal(fmtShortDuration(120000), '2.0m')
})

test('时间：ISO 本地展示与中文相对时间（注入 now，避免脆弱）', () => {
  assert.equal(fmtTs('2026-11-28T16:25:05'), '11-28 16:25')
  assert.equal(fmtTs('bad'), 'bad')
  assert.equal(fmtDate('2026-11-28T16:25:05'), '11-28')
  const now = Date.parse('2026-12-26T21:00:00+08:00')
  assert.equal(fmtAgo('2026-12-26T20:59:30+08:00', now), '刚刚')
  assert.equal(fmtAgo('2026-12-26T20:45:00+08:00', now), '15 分钟前')
  assert.equal(fmtAgo('2026-12-26T18:00:00+08:00', now), '3 小时前')
  assert.equal(fmtAgo('2026-12-24T21:00:00+08:00', now), '2 天前')
  assert.equal(fmtAgo('2026-11-09T19:51:14+08:00', now), '1 个月前')
  assert.equal(fmtAgo('2025-12-01T00:00:00+08:00', now), '1 年前')
  assert.equal(fmtAgo('', now), '未记录')
})

test('带时区的 ISO 时间按本地时区显示；无时区墙钟格式保持不变', () => {
  const local = (iso) => {
    const d = new Date(iso)
    const p = (n) => String(n).padStart(2, '0')
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes())
  }
  const utc = '2026-12-27T07:37:04.627+00:00'
  assert.equal(fmtTs(utc), local(utc), '子 Agent 的 UTC last_seen 必须转成本地时区')
  assert.equal(fmtTs('2026-12-27T07:37:04Z'), local('2026-12-27T07:37:04Z'))
  assert.equal(fmtTs('2026-12-27T07:37:04+00:00'), local('2026-12-27T07:37:04+00:00'))
  assert.equal(fmtTs('2026-12-27T15:37:04'), '12-27 15:37', '无偏移墙钟不能二次挪动')
  if (new Date(utc).getTimezoneOffset() === -480) assert.equal(fmtTs(utc), '12-27 15:37')
})

test('当前编队归档计数只算当前花名册之外的 agent_id，避免本轮子 Agent 被误报为归档', () => {
  const main = { agent_id: 'main', is_main: true }
  const a = { agent_id: 'ag-1', is_main: false }
  const b = { agent_id: 'ag-2', is_main: false }
  assert.equal(countArchivedAgents([main, a, b], [main]), 2)
  assert.equal(countArchivedAgents([main, a, b], [main, a, b]), 0, 'roster 与 current 相同（真实委派后）不是归档')
  assert.equal(countArchivedAgents([main, a, b], [main, b]), 1)
  assert.equal(countArchivedAgents([main, a, a], [main]), 1, '同一 agent_id 重复也只算一个')
  assert.equal(countArchivedAgents([main], [main]), 0)
  assert.equal(countArchivedAgents(null, [main]), 0)
  assert.equal(countArchivedAgents([main, a], null), 1)
  assert.equal(countArchivedAgents([], [main]), 0)
})

test('语义映射：未知角色 / 来源 / 结果有稳定回退，不伪装成完成', () => {
  assert.equal(roleLabel('researcher'), '检索专员')
  assert.equal(roleLabel('reviewer'), '评审专员')
  assert.equal(roleLabel('tester'), '验证专员')
  assert.equal(roleLabel('coder'), '实现专员')
  assert.equal(roleLabel('custom'), 'custom')
  assert.equal(providerLabel('fake'), '仿真账本')
  assert.equal(providerLabel('mock'), '本地模拟')
  assert.equal(providerLabel('?'), '未标注来源')
  assert.equal(providerLabel('my-cloud'), 'my-cloud')
  assert.equal(outcomeTone('completed'), 'good')
  assert.equal(outcomeTone('format_stall'), 'warn')
  assert.equal(outcomeTone('failed'), 'bad')
  assert.equal(outcomeTone('weird'), 'muted')
  assert.equal(outcomeColor('not-a-result'), INSIGHT_PALETTE.slate)
  assert.equal(roleColor('not-a-role'), INSIGHT_PALETTE.slate)
  assert.equal(outcomeColor('completed'), INSIGHT_PALETTE.green)
})

test('会话 id 与文本摘要：长 id 中间省略，正文压缩空白并截断', () => {
  assert.equal(shortSessionId('ask-0123456789abcdef01234567'), 'ask-012345678…4567')
  assert.equal(shortSessionId('short-id'), 'short-id')
  assert.equal(shortSessionId(''), '—')
  assert.equal(snippet('  第一行\n\n第二行   第三行  ', 50), '第一行 第二行 第三行')
  assert.equal(snippet('0123456789', 6), '01234…')
  assert.equal(snippet('', 20), '')
})

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8')
const stripComments = (css) => css.replace(/\/\*[\s\S]*?\*\//g, '')
const fontPx = (css) => [...stripComments(css).matchAll(/font-size\s*:\s*([0-9.]+)px/g)].map((m) => Number(m[1]))

test('可读性下限：洞察与共用顶栏/知识库样式不再声明小于 11px 的字号', () => {
  for (const rel of ['src/ask/insights.css', 'src/ask/ask-harness.css']) {
    const decls = fontPx(read(rel))
    assert.ok(decls.length > 100, rel + ' 应包含样式字号声明')
    const tiny = decls.filter((px) => px < 11)
    assert.deepEqual(tiny, [], rel + ' 仍有小字声明: ' + tiny.slice(0, 12).join(', '))
  }
})

test('说明正文与设置分组标签：不低于 12px / 11px，SVG 网络标签随移动端画布等比提升', () => {
  const ins = stripComments(read('src/ask/insights.css'))
  const bodyList = ins.match(/\.ins-card-title p,\s*\n?\.ins-empty-panel p,[\s\S]*?\.ins-scope-strip \{ font-size: ([0-9.]+)px; \}/)
  assert.ok(bodyList, '应保留说明正文的 12px 基线规则')
  assert.ok(Number(bodyList[1]) >= 12)
  const noteRules = [...stripComments(read('src/ask/ask-harness.css')).matchAll(/\.kn-scope-note > div \{[^}]*font-size:\s*([0-9.]+)px/g)]
  assert.ok(noteRules.length >= 2)
  for (const m of noteRules) assert.ok(Number(m[1]) >= 12, '知识库范围说明应至少 12px')
  const group = stripComments(read('src/workbench/components/SettingsView.vue')).match(/\.sv-nav-group \{[^}]*?font-size:\s*([0-9.]+)px/s)
  assert.ok(group && Number(group[1]) >= 11, '设置分组标题应至少 11px')
  assert.match(ins, /\.ins-net-label[^{]*\{[^}]*font-size:\s*12\.5px/)
  assert.match(ins, /\.ins-net-sub \{[^}]*font-size:\s*11px/)
  assert.match(ins, /@container \(max-width: 679px\)[\s\S]*?\.ins-net-inner \{ min-width: 760px; \}/)
})

test('/trace 访问令牌只写 sessionStorage，旧 localStorage 令牌仅迁移后移除', () => {
  const html = read('../web/trace.html')
  assert.doesNotMatch(html, /localStorage\.setItem\s*\(/)
  assert.match(html, /sessionStorage\.setItem\(TOKEN_KEY/)
  assert.match(html, /localStorage\.removeItem\(TOKEN_KEY\)/)
})
