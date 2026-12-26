#!/usr/bin/env node
// 首屏与单文件产物体积预算（离线，构建后运行）。
// 约束的是「新的大依赖别误进首屏」和「单块别无限膨胀」，不是替代 Lighthouse。
// 首屏 = index.html / workbench.html 直接 <script>/<link> 引用的资源；动态 import 的
// 模型查看器 / CodeMirror / 右侧栏等懒块只受单文件上限约束，不计入首屏总量。
import fs from 'node:fs'
import path from 'node:path'
import zlib from 'node:zlib'
import { fileURLToPath } from 'node:url'

export const BUDGETS = {
  initialJsRaw: 300_000,
  initialJsGzip: 108_000,
  initialCssRaw: 580_000,
  initialCssGzip: 170_000,
  initialTotalGzip: 278_000,
  singleJsRaw: 1_200_000,
  singleCssRaw: 400_000,
}

export function evaluateBudget(webDir) {
  const pages = ['index.html', 'workbench.html']
  const rows = []
  const initial = new Map()
  for (const page of pages) {
    const html = fs.readFileSync(path.join(webDir, page), 'utf8')
    for (const match of html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)) {
      const rel = match[1].replace(/^\//, '')
      if (!initial.has(rel)) {
        const bytes = fs.readFileSync(path.join(webDir, rel))
        initial.set(rel, { raw: bytes.length, gzip: zlib.gzipSync(bytes, { level: 9 }).length })
      }
    }
  }
  const sums = { jsRaw: 0, jsGzip: 0, cssRaw: 0, cssGzip: 0 }
  for (const [name, size] of initial) {
    const isJs = name.endsWith('.js')
    const isCss = name.endsWith('.css')
    if (!isJs && !isCss) continue
    rows.push({ name, ...size })
    if (isJs) { sums.jsRaw += size.raw; sums.jsGzip += size.gzip }
    if (isCss) { sums.cssRaw += size.raw; sums.cssGzip += size.gzip }
  }
  const initialTotalGzip = sums.jsGzip + sums.cssGzip
  const failures = []
  const check = (label, actual, limit) => {
    if (actual > limit) failures.push(label + ': ' + actual + ' > ' + limit)
  }
  check('initialJsRaw', sums.jsRaw, BUDGETS.initialJsRaw)
  check('initialJsGzip', sums.jsGzip, BUDGETS.initialJsGzip)
  check('initialCssRaw', sums.cssRaw, BUDGETS.initialCssRaw)
  check('initialCssGzip', sums.cssGzip, BUDGETS.initialCssGzip)
  check('initialTotalGzip', initialTotalGzip, BUDGETS.initialTotalGzip)
  const assetsDir = path.join(webDir, 'assets')
  const single = { jsMax: { name: '', raw: 0 }, cssMax: { name: '', raw: 0 } }
  for (const name of fs.readdirSync(assetsDir)) {
    if (!name.endsWith('.js') && !name.endsWith('.css')) continue
    const raw = fs.statSync(path.join(assetsDir, name)).size
    const slot = name.endsWith('.js') ? single.jsMax : single.cssMax
    if (raw > slot.raw) { slot.name = name; slot.raw = raw }
  }
  check('singleJsRaw', single.jsMax.raw, BUDGETS.singleJsRaw)
  check('singleCssRaw', single.cssMax.raw, BUDGETS.singleCssRaw)
  return {
    initial: rows,
    totals: { ...sums, initialTotalGzip },
    single,
    budgets: BUDGETS,
    failures,
  }
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)
if (isMain) {
  const webDir = path.resolve(fileURLToPath(new URL('../../web', import.meta.url)))
  const result = evaluateBudget(webDir)
  console.log('首屏资源（raw / gzip）：')
  for (const row of result.initial) console.log('  ' + row.name + '  ' + row.raw + ' / ' + row.gzip + ' B')
  console.log('首屏合计：JS raw=' + result.totals.jsRaw + ' gzip=' + result.totals.jsGzip
    + '；CSS raw=' + result.totals.cssRaw + ' gzip=' + result.totals.cssGzip
    + '；总 gzip=' + result.totals.initialTotalGzip + ' B')
  console.log('单文件上限：JS max ' + result.single.jsMax.name + ' ' + result.single.jsMax.raw
    + ' B；CSS max ' + result.single.cssMax.name + ' ' + result.single.cssMax.raw + ' B')
  if (result.failures.length) {
    console.error('性能预算超出：\n  ' + result.failures.join('\n  '))
    process.exit(1)
  }
  console.log('性能预算通过。')
}
