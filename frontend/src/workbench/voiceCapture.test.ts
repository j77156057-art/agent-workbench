import assert from 'node:assert/strict'
import test from 'node:test'

import { shouldUseServerRecorder } from './voiceCapture.ts'

test('服务端 STT 已配置时优先使用服务端录音', () => {
  assert.equal(shouldUseServerRecorder(true, true, true), true)
})

test('仅有 Web Speech 时使用浏览器识别', () => {
  assert.equal(shouldUseServerRecorder(false, true, true), false)
})

test('没有 Web Speech 时尝试服务端录音', () => {
  assert.equal(shouldUseServerRecorder(false, false, true), true)
})

test('无法录音时不得进入服务端录音分支', () => {
  assert.equal(shouldUseServerRecorder(true, true, false), false)
})
