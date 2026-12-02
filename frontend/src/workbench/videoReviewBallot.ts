// 视频审核投票的纯逻辑：把逐事件的决策 + 修正时间整理成提交体，并判断是否全部表态。
// 抽成无副作用函数，便于单测锁住「修正必须带时间、未表态不可提交」这类回归。
import type { BallotEvent } from './api'

export type Decision = 'confirm' | 'correct' | 'reject'

export interface EventDecisionState {
  decisions: Record<string, Decision | undefined>
  correctTimes: Record<string, number | undefined>
}

/** 所有事件都必须有决策；选择「修正」的必须带有限数字时间。 */
export function allEventsDecided(
  eventNames: string[],
  state: EventDecisionState,
): boolean {
  if (!eventNames.length) return false
  return eventNames.every((name) => {
    const choice = state.decisions[name]
    if (!choice) return false
    if (choice === 'correct') {
      const t = state.correctTimes[name]
      return typeof t === 'number' && Number.isFinite(t)
    }
    return true
  })
}

/** 组装逐事件投票；只有 correct 携带 timestamp_s，其余不带。 */
export function buildBallotEvents(
  eventNames: string[],
  state: EventDecisionState,
): BallotEvent[] {
  return eventNames.map((name) => {
    const decision = state.decisions[name] ?? 'confirm'
    const row: BallotEvent = { name, decision }
    if (decision === 'correct') {
      row.timestamp_s = state.correctTimes[name]
    }
    return row
  })
}
