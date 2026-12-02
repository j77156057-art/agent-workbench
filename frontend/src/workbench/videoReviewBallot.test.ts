import assert from 'node:assert/strict'
import test from 'node:test'

import { allEventsDecided, buildBallotEvents } from './videoReviewBallot.ts'

test('未表态的事件不算全部决定', () => {
  const names = ['start', 'jump']
  assert.equal(allEventsDecided(names, { decisions: {}, correctTimes: {} }), false)
  assert.equal(
    allEventsDecided(names, { decisions: { start: 'confirm' }, correctTimes: {} }),
    false,
  )
})

test('全部确认时视为已全部决定', () => {
  const names = ['start', 'jump']
  assert.equal(
    allEventsDecided(names, {
      decisions: { start: 'confirm', jump: 'reject' },
      correctTimes: {},
    }),
    true,
  )
})

test('修正缺少时间不算全部决定', () => {
  const names = ['start']
  assert.equal(
    allEventsDecided(names, {
      decisions: { start: 'correct' },
      correctTimes: {},
    }),
    false,
  )
  assert.equal(
    allEventsDecided(names, {
      decisions: { start: 'correct' },
      correctTimes: { start: Number.NaN },
    }),
    false,
  )
  assert.equal(
    allEventsDecided(names, {
      decisions: { start: 'correct' },
      correctTimes: { start: 1.5 },
    }),
    true,
  )
})

test('空事件列表永不可提交', () => {
  assert.equal(allEventsDecided([], { decisions: {}, correctTimes: {} }), false)
})

test('只有 correct 携带 timestamp_s', () => {
  const events = buildBallotEvents(['start', 'jump', 'end'], {
    decisions: { start: 'confirm', jump: 'correct', end: 'reject' },
    correctTimes: { jump: 2.25 },
  })
  assert.deepEqual(events, [
    { name: 'start', decision: 'confirm' },
    { name: 'jump', decision: 'correct', timestamp_s: 2.25 },
    { name: 'end', decision: 'reject' },
  ])
})

test('上报 mapping 中不泄漏其他字段', () => {
  const events = buildBallotEvents(['a'], {
    decisions: { a: 'reject' },
    correctTimes: { a: 9.9 },
  })
  assert.deepEqual(events, [{ name: 'a', decision: 'reject' }])
})
