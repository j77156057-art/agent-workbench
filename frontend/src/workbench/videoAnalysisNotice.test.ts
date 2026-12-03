import assert from 'node:assert/strict'
import test from 'node:test'

import { buildVideoNotice } from './videoAnalysisNotice.ts'

test('视觉与音轨都正常时：视觉不出提示，只报转写来源', () => {
  const notice = buildVideoNotice(
    { mode: 'harness_video_timeline', model: 'qwen3.6' },
    { available: true, cues: [1, 2, 3], audit: { source: 'stt_local' } },
  )
  assert.equal(notice, '音轨：本机 Whisper 本地转写（3 段）')
})

test('远程 STT 转写标注远程来源', () => {
  const notice = buildVideoNotice(undefined, {
    available: true,
    audit: { source: 'stt_api', cue_count: 5 },
  })
  assert.equal(notice, '音轨：远程 STT 转写（5 段）')
})

test('本地转写无 cues 时回落到 cue_count', () => {
  const notice = buildVideoNotice(undefined, {
    available: true,
    audit: { source: 'stt_local', cue_count: 2 },
  })
  assert.equal(notice, '音轨：本机 Whisper 本地转写（2 段）')
})

test('视觉模型缺失时优先提示视觉（context 为空最需要解释）', () => {
  const notice = buildVideoNotice(
    { mode: 'unavailable', reason: 'vision_model_missing' },
    { available: false, audit: { reason: 'stt_not_configured' } },
  )
  assert.equal(
    notice,
    '视觉：未配置视觉模型，未得到画面观察。 音轨：未配置服务端语音识别，未转写。',
  )
})

test('视觉能力未核实映射成可读文案', () => {
  const notice = buildVideoNotice({ mode: 'unavailable', reason: 'vision_capability_unverified' })
  assert.equal(notice, '视觉：视觉模型能力未核实，未得到画面观察。')
})

test('视觉 error 模式带上错误名', () => {
  const notice = buildVideoNotice({ mode: 'error', error: 'TimeoutError' })
  assert.equal(notice, '视觉：TimeoutError，未得到画面观察。')
})

test('音轨未转写作非"未配置"原因时透出原始原因', () => {
  const notice = buildVideoNotice(undefined, {
    available: false,
    audit: { reason: 'duration_exceeded' },
  })
  assert.equal(notice, '音轨：未转写（duration_exceeded）。')
})

test('全部正常且无音轨信息时不出任何提示', () => {
  assert.equal(buildVideoNotice({ mode: 'harness' }), '')
  assert.equal(buildVideoNotice(), '')
})

test('音轨 available 为真但缺 source 时不出音轨提示（避免误报）', () => {
  assert.equal(buildVideoNotice(undefined, { available: true }), '')
})
