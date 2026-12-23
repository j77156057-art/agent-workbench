import { createHash } from 'node:crypto'
import { resolve } from 'node:path'
import type { Plugin } from 'vite'

/**
 * dev 时往每个入口 HTML 注入项目身份，让后端 `dev_server.owns_port()` 能判归属。
 *
 * 两个 worktree 会同号不同地址族地并存（127.0.0.1:5173 与 [::1]:5173），
 * 页面若没有只属于自己的标记，视觉验收会拍到别人的画面并报成功（假绿灯）。
 * 用哈希而非明文：路径含盘符与目录名，明文会泄露本机结构；
 * 只在 dev（apply: 'serve'）注入：打包产物只有一份，不该带开发机信息。
 * 指纹只由项目 root 决定，与端口无关 —— 端口会漂移，指纹不能跟着变。
 * 归一化（正斜杠 + Windows 小写）必须与后端 `dev_server.project_fingerprint` 一致：
 * 否则同一项目在不同进程里算出的字符串不同，指纹就对不上了。
 */
export function projectIdentityDigest(root: string): string {
  const slashed = resolve(root).replace(/\\/g, '/')
  const normalized = process.platform === 'win32' ? slashed.toLowerCase() : slashed
  return createHash('sha256').update(normalized).digest('hex').slice(0, 12)
}

export function projectIdentity(root: string): Plugin {
  const digest = projectIdentityDigest(root)
  return {
    name: 'docmind-project-identity',
    apply: 'serve',
    transformIndexHtml(html: string) {
      if (html.includes('name="docmind-project"')) return html
      const tag = `<meta name="docmind-project" content="${digest}">`
      return html.replace(/<head>/i, `<head>\n    ${tag}`)
    },
  }
}
