import assert from 'node:assert/strict'
import test from 'node:test'

import { encodeTask } from './taskHeader.ts'

test('任务头编码保持中文与多行原文', () => {
  const task = '修复登录接口\n第二行：CI 共享正文 token 刷新'
  const encoded = encodeTask(task)
  assert.match(encoded, /^[A-Za-z0-9+/]+={0,2}$/)
  assert.equal(Buffer.from(encoded, 'base64').toString('utf8'), task)
})

test('空任务编码为空字节串', () => {
  assert.equal(encodeTask(''), '')
})
