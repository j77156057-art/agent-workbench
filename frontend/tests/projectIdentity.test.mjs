// dev 页面必须带「只属于本项目」的指纹，否则后端 owns_port 判不了归属：
// 两个 worktree 同号不同地址族地跑 vite 时，视觉验收会拍到别人的画面并报成功
// （docs/known-defect-port-ownership-has-no-fingerprint.md）。
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { projectIdentity, projectIdentityDigest } from '../projectIdentity.ts'

const FRONTEND = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const ROOT = resolve(FRONTEND, '..')
// 2026-12 两页融合后只有统一页的两个入口别名：/（index.html）与 /workbench（workbench.html）。
// 旧的 landing.html 引用不存在的 src/landing/main.ts，已删除，避免再被误当可用入口。
const ENTRIES = ['index.html', 'workbench.html']

function transform(plugin, html) {
  assert.equal(typeof plugin.transformIndexHtml, 'function')
  return plugin.transformIndexHtml(html)
}

test('插件只在 dev server 生效，生产构建不注入', () => {
  const plugin = projectIdentity(ROOT)
  assert.equal(plugin.apply, 'serve', 'apply 不是 serve 的话生产构建也会带上开发机指纹')
  assert.equal(plugin.name, 'docmind-project-identity')
})

test('两个入口在 dev 下都注入同一个项目指纹', () => {
  const plugin = projectIdentity(ROOT)
  const digest = projectIdentityDigest(ROOT)
  assert.match(digest, /^[0-9a-f]{12}$/)
  for (const entry of ENTRIES) {
    const html = readFileSync(resolve(FRONTEND, entry), 'utf8')
    const out = transform(plugin, html)
    assert.ok(out.includes(`<meta name="docmind-project" content="${digest}">`),
      `${entry} 没拿到项目指纹`)
    assert.equal(out.match(/name="docmind-project"/g).length, 1,
      `${entry} 的指纹重复注入`)
  }
})

test('同一 root 两次计算结果相同，不同 root 结果不同', () => {
  assert.equal(projectIdentityDigest(ROOT), projectIdentityDigest(ROOT))
  assert.notEqual(projectIdentityDigest(ROOT), projectIdentityDigest(resolve(ROOT, 'other-worktree')),
    '不同项目算出同一个指纹就失去了区分意义')
})

test('Windows 下路径大小写与斜杠写法不影响指纹（后端用同一套归一化）', () => {
  if (globalThis.process?.platform !== 'win32') return
  const variant = ROOT.replace(/\\/g, '/').toLowerCase()
  assert.equal(projectIdentityDigest(ROOT), projectIdentityDigest(variant))
})

test('vite.config.ts 真的挂上了 projectIdentity', () => {
  const source = readFileSync(resolve(FRONTEND, 'vite.config.ts'), 'utf8')
  assert.match(source, /import\s*\{\s*projectIdentity\s*\}\s*from\s*'\.\/projectIdentity'/,
    '插件必须从独立模块导入，守卫才能直测它的行为')
  assert.match(source, /projectIdentity\(resolve\(__dirname,\s*'\.\.'\)\)/,
    '必须以项目 root（frontend 上一级）计算指纹')
})

test('已构建的 web 产物不含开发指纹', () => {
  for (const entry of ENTRIES) {
    const built = resolve(ROOT, 'web', entry)
    if (!existsSync(built)) continue
    const html = readFileSync(built, 'utf8')
    assert.ok(!html.includes('docmind-project'), `${entry} 生产产物里带了开发机指纹`)
  }
})
