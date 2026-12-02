<script setup lang="ts">
// 视频审核抽屉：看板 + 审核投票。
// 数据集固定于当前项目的 .docmind/video-review（后端限定路径）。
// 读：用例状态、多审核员一致率、审核员可靠性、轮次。
// 写：逐事件 confirm/correct/reject 投票、建轮/关轮（后端 X-DocMind-Surface 放行）。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { videoReviewApi } from '../api'
import type {
  AgreementResponse,
  CaseListResponse,
  EventVoteRow,
  ReliabilityRow,
  ReviewCaseRow,
  RoundRow,
  SubmitBallotPayload,
} from '../api'
import { allEventsDecided, buildBallotEvents } from '../videoReviewBallot'
import { useWorkbench } from '../composables/workbench'

const { videoReviewOpen, closeVideoReview } = useWorkbench()

const cases = ref<ReviewCaseRow[]>([])
const listMeta = ref<Pick<CaseListResponse, 'dataset_id' | 'dataset_version'> | null>(null)
const rounds = ref<RoundRow[]>([])
const selectedCase = ref('')
const selectedRound = ref('')
const reviewerId = ref('')
const agreement = ref<AgreementResponse | null>(null)
const decisions = ref<Record<string, 'confirm' | 'correct' | 'reject'>>({})
const correctTimes = ref<Record<string, number>>({})
const reliabilityRows = ref<ReliabilityRow[]>([])
const loading = ref(false)
const saving = ref(false)
const error = ref('')
const notice = ref('')

const activeRound = computed(() =>
  rounds.value.find((row) => row.round_id === selectedRound.value) || null,
)

function resetDecisions() {
  // 独立审核：默认不预填任何选择，避免审核员跟随现有多数派；由审核员逐个事件表态。
  decisions.value = {}
  correctTimes.value = {}
}

const allDecided = computed(() =>
  allEventsDecided(
    (agreement.value?.events || []).map((event) => event.name),
    { decisions: decisions.value, correctTimes: correctTimes.value },
  ),
)

async function loadCases() {
  loading.value = true
  error.value = ''
  try {
    const data = await videoReviewApi.listCases()
    cases.value = data.cases || []
    listMeta.value = { dataset_id: data.dataset_id, dataset_version: data.dataset_version }
    if (!selectedCase.value && cases.value.length) {
      selectedCase.value = cases.value[0].case_id
    }
    await loadRounds()
    if (selectedCase.value) await loadCaseDetail()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '读取审核数据集失败'
  } finally {
    loading.value = false
  }
}

async function loadRounds() {
  try {
    const data = await videoReviewApi.listRounds(selectedCase.value || undefined)
    rounds.value = data.rounds || []
    if (selectedRound.value && !rounds.value.some((r) => r.round_id === selectedRound.value)) {
      selectedRound.value = ''
    }
  } catch {
    rounds.value = []
  }
}

async function onCaseChange() {
  // 切到别的用例：轮次属于用例，必须清空选中轮次并按新用例重载，避免残留上一用例的轮次。
  selectedRound.value = ''
  await loadRounds()
  await loadCaseDetail()
}

async function loadCaseDetail() {
  if (!selectedCase.value) return
  error.value = ''
  try {
    agreement.value = await videoReviewApi.agreement(
      selectedCase.value,
      selectedRound.value || undefined,
    )
    resetDecisions()
  } catch (exc) {
    agreement.value = null
    error.value = exc instanceof Error ? exc.message : '读取一致率失败'
  }
  await loadReliability()
}

async function loadReliability() {
  reliabilityRows.value = []
  if (!selectedCase.value) return
  try {
    const data = await videoReviewApi.reliability(
      selectedCase.value,
      selectedRound.value || undefined,
    )
    reliabilityRows.value = (data.reviewers || []) as ReliabilityRow[]
  } catch {
    // 可靠性是辅助视图；读取失败不阻断看板，保持空表。
    reliabilityRows.value = []
  }
}

const newRoundReviewers = ref('')
const newRoundMinReviewers = ref(2)
const newRoundMinAgreement = ref(0.8)
const roundBusy = ref(false)

async function createRound() {
  if (!selectedCase.value) return
  const reviewers = newRoundReviewers.value
    .split(/[,\s、]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  if (reviewers.length < 2) {
    error.value = '发起轮次至少需要 2 名审核员（用逗号或空格分隔）。'
    return
  }
  roundBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    const created = await videoReviewApi.createRound({
      case_id: selectedCase.value,
      reviewers,
      min_reviewers: newRoundMinReviewers.value,
      min_agreement: newRoundMinAgreement.value,
      created_by: reviewerId.value.trim() || 'web',
    })
    notice.value = `已创建轮次 ${String(created.round.round_id).slice(0, 8)}。`
    await loadRounds()
    selectedRound.value = created.round.round_id
    await loadCaseDetail()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '创建轮次失败'
  } finally {
    roundBusy.value = false
  }
}

async function closeActiveRound() {
  if (!activeRound.value) return
  roundBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    await videoReviewApi.closeRound(activeRound.value.round_id)
    notice.value = '轮次已关闭。'
    await loadRounds()
    await loadCaseDetail()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '关闭轮次失败'
  } finally {
    roundBusy.value = false
  }
}

function setDecision(name: string, value: 'confirm' | 'correct' | 'reject') {
  decisions.value = { ...decisions.value, [name]: value }
}

function setCorrectTime(name: string, value: string) {
  const parsed = Number(value)
  if (value === '' || !Number.isFinite(parsed)) {
    const next = { ...correctTimes.value }
    delete next[name]
    correctTimes.value = next
    return
  }
  correctTimes.value = { ...correctTimes.value, [name]: parsed }
}

async function submitBallot() {
  if (!selectedCase.value) return
  if (!reviewerId.value.trim()) {
    error.value = '请填写审核员标识后再提交。'
    return
  }
  if (!allDecided.value) {
    error.value = '请为每个事件选择确认/修正/驳回（修正需填入时间）。'
    return
  }
  const events = buildBallotEvents(
    (agreement.value?.events || []).map((event) => event.name),
    { decisions: decisions.value, correctTimes: correctTimes.value },
  )
  saving.value = true
  error.value = ''
  notice.value = ''
  try {
    const payload: SubmitBallotPayload = {
      case_id: selectedCase.value,
      reviewer_id: reviewerId.value.trim(),
      decision: 'approve',
      events,
      round_id: selectedRound.value || null,
    }
    await videoReviewApi.submitBallot(payload)
    notice.value = '投票已提交。'
    await loadCaseDetail()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '提交投票失败'
  } finally {
    saving.value = false
  }
}

function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && videoReviewOpen.value) closeVideoReview()
}

watch(videoReviewOpen, (open) => {
  if (open) {
    window.addEventListener('keydown', onKeydown)
    loadCases()
  } else {
    window.removeEventListener('keydown', onKeydown)
  }
}, { immediate: true })

onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown))

function fmtRate(value: number | undefined): string {
  return typeof value === 'number' ? `${(value * 100).toFixed(0)}%` : '—'
}

function tone(status: EventVoteRow['status']): string {
  if (status === 'unanimous') return 'ok'
  if (status === 'majority') return 'ok'
  if (status === 'rejected') return 'muted'
  if (status === 'conflict') return 'bad'
  return 'warn'
}
</script>

<template>
  <Teleport to="body">
    <div v-if="videoReviewOpen" class="vr-backdrop" @click="closeVideoReview" />
    <aside
      v-if="videoReviewOpen"
      class="vr-drawer"
      role="dialog"
      aria-modal="true"
      aria-label="视频审核"
    >
      <header class="vr-head">
        <div class="vr-head-title">
          <b>视频审核</b>
          <span v-if="listMeta" class="vr-meta">
            {{ listMeta.dataset_id }}@{{ listMeta.dataset_version }}
          </span>
          <span v-else class="vr-meta">.docmind/video-review</span>
        </div>
        <div class="vr-head-actions">
          <button class="vr-icon" type="button" title="刷新" :disabled="loading" @click="loadCases">
            ⟳
          </button>
          <button
            class="vr-icon"
            type="button"
            title="关闭（Esc）"
            aria-label="关闭视频审核面板"
            @click="closeVideoReview"
          >
            ×
          </button>
        </div>
      </header>

      <p v-if="error" class="vr-err">{{ error }}</p>
      <p v-if="notice" class="vr-notice">{{ notice }}</p>

      <div v-if="!loading && !cases.length" class="vr-empty">
        当前项目没有审核数据集（.docmind/video-review/dataset.json）。
      </div>

      <div v-else class="vr-body">
        <section class="vr-side">
          <label class="vr-field">
            <span>用例</span>
            <select v-model="selectedCase" @change="onCaseChange">
              <option v-for="row in cases" :key="row.case_id" :value="row.case_id">
                {{ row.case_id }}{{ row.gold_eligible ? ' · 金标准' : '' }}
              </option>
            </select>
          </label>
          <label class="vr-field">
            <span>轮次</span>
            <select v-model="selectedRound" @change="loadCaseDetail">
              <option value="">ad-hoc（全部轮次）</option>
              <option v-for="row in rounds" :key="row.round_id" :value="row.round_id">
                {{ row.round_id.slice(0, 8) }}{{ row.status === 'closed' ? ' · 已关闭' : '' }}
              </option>
            </select>
          </label>
          <div v-if="activeRound" class="vr-round-info">
            <div>指派：{{ activeRound.assigned_reviewers.join('、') }}</div>
            <div>
              门槛：≥{{ activeRound.min_reviewers }} 人 / 一致率 ≥
              {{ fmtRate(activeRound.min_agreement) }}
            </div>
            <button
              v-if="activeRound.status === 'open'"
              class="vr-mini"
              type="button"
              :disabled="roundBusy"
              @click="closeActiveRound"
            >
              关闭该轮次
            </button>
          </div>
          <details class="vr-newround">
            <summary>发起新轮次</summary>
            <label class="vr-field">
              <span>审核员（逗号或空格分隔）</span>
              <input
                v-model="newRoundReviewers"
                type="text"
                placeholder="alice, bob, carol"
                maxlength="600"
              />
            </label>
            <label class="vr-field">
              <span>最少审核人数</span>
              <input v-model.number="newRoundMinReviewers" type="number" min="2" max="20" />
            </label>
            <label class="vr-field">
              <span>最低一致率（0-1）</span>
              <input
                v-model.number="newRoundMinAgreement"
                type="number"
                min="0.51"
                max="1"
                step="0.05"
              />
            </label>
            <button class="vr-submit" type="button" :disabled="roundBusy" @click="createRound">
              {{ roundBusy ? '处理中…' : '发起轮次' }}
            </button>
          </details>
          <label class="vr-field">
            <span>审核员标识</span>
            <input v-model="reviewerId" type="text" placeholder="填写你的标识" maxlength="120" />
          </label>
          <div v-if="agreement" class="vr-summary">
            <div>已投：{{ agreement.reviewer_count }} 人</div>
            <div :class="['vr-pass', agreement.passed ? 'ok' : 'warn']">
              {{ agreement.passed ? '达到门槛' : '未达门槛 / 待更多票' }}
            </div>
          </div>
        </section>

        <section class="vr-main">
          <h4 v-if="agreement">事件一致率（{{ agreement.events.length }} 个事件）</h4>
          <p v-else class="vr-hint">选择用例后显示各事件的确认 / 修正 / 驳回比例。</p>
          <div v-if="agreement" class="vr-events">
            <div v-for="event in agreement.events" :key="event.name" class="vr-event">
              <div class="vr-event-head">
                <span class="vr-event-name">{{ event.name }}</span>
                <span :class="['vr-tone', tone(event.status)]">{{ event.status }}</span>
                <span class="vr-rate">接受 {{ fmtRate(event.accept_rate) }}</span>
                <span class="vr-votes">
                  确认 {{ event.decisions.confirm }} · 修正 {{ event.decisions.correct }} ·
                  驳回 {{ event.decisions.reject }}
                </span>
              </div>
              <div class="vr-vote-row">
                <button
                  v-for="choice in ['confirm', 'correct', 'reject']"
                  :key="choice"
                  type="button"
                  :class="['vr-vote', { active: decisions[event.name] === choice }]"
                  @click="setDecision(event.name, choice)"
                >
                  {{ choice === 'confirm' ? '确认' : choice === 'correct' ? '修正' : '驳回' }}
                </button>
                <input
                  v-if="decisions[event.name] === 'correct'"
                  class="vr-time"
                  type="number"
                  step="0.01"
                  min="0"
                  placeholder="修正时间(秒)"
                  :value="correctTimes[event.name] ?? ''"
                  @input="setCorrectTime(event.name, ($event.target as HTMLInputElement).value)"
                />
              </div>
            </div>
            <button
              class="vr-submit"
              type="button"
              :disabled="saving || !allDecided"
              :title="allDecided ? '' : '请为每个事件表态后再提交'"
              @click="submitBallot"
            >
              {{ saving ? '提交中…' : '提交我的投票' }}
            </button>
          </div>

          <div v-if="reliabilityRows.length" class="vr-reliability">
            <h4>审核员可靠性（对照当前金标准）</h4>
            <table class="vr-rel-table">
              <thead>
                <tr>
                  <th>审核员</th>
                  <th>票数</th>
                  <th>准确率</th>
                  <th>精确率</th>
                  <th>召回率</th>
                  <th>F1</th>
                  <th>时间 MAE(s)</th>
                  <th>指派完成</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in reliabilityRows" :key="row.reviewer_id">
                  <td>{{ row.reviewer_id }}</td>
                  <td>{{ row.ballots ?? '—' }}</td>
                  <td>{{ fmtRate(row.accuracy ?? undefined) }}</td>
                  <td>{{ fmtRate(row.precision ?? undefined) }}</td>
                  <td>{{ fmtRate(row.recall ?? undefined) }}</td>
                  <td>{{ fmtRate(row.f1 ?? undefined) }}</td>
                  <td>{{ typeof row.timestamp_mae_s === 'number' ? row.timestamp_mae_s.toFixed(2) : '—' }}</td>
                  <td>{{ fmtRate(row.assignment_completion_rate ?? undefined) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </aside>
  </Teleport>
</template>

<style scoped>
.vr-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(8, 10, 14, 0.45);
  z-index: 60;
}
.vr-drawer {
  position: fixed;
  top: 0;
  right: 0;
  height: 100vh;
  width: min(760px, 92vw);
  display: flex;
  flex-direction: column;
  background: var(--surface-1, #16181d);
  color: var(--text-1, #e6e8ec);
  border-left: 1px solid var(--border-1, #2a2e36);
  z-index: 61;
  box-shadow: -8px 0 32px rgba(0, 0, 0, 0.4);
}
.vr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 18px;
  border-bottom: 1px solid var(--border-1, #2a2e36);
}
.vr-head-title b {
  font-size: 15px;
}
.vr-meta {
  margin-left: 10px;
  font-size: 12px;
  color: var(--text-3, #9aa0aa);
}
.vr-head-actions {
  display: flex;
  gap: 6px;
}
.vr-icon {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  border: 1px solid var(--border-1, #2a2e36);
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.vr-err {
  margin: 10px 18px 0;
  color: #ff7b7b;
  font-size: 13px;
}
.vr-notice {
  margin: 10px 18px 0;
  color: #6fd08c;
  font-size: 13px;
}
.vr-empty {
  padding: 40px 18px;
  color: var(--text-3, #9aa0aa);
  font-size: 13px;
}
.vr-body {
  display: grid;
  grid-template-columns: 260px 1fr;
  gap: 16px;
  padding: 16px 18px;
  overflow: auto;
}
.vr-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 12px;
  font-size: 13px;
}
.vr-field select,
.vr-field input {
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--border-1, #2a2e36);
  background: var(--surface-0, #0f1115);
  color: inherit;
}
.vr-round-info,
.vr-summary {
  font-size: 12px;
  color: var(--text-2, #c2c6cc);
  margin-bottom: 12px;
  line-height: 1.7;
}
.vr-pass.ok {
  color: #6fd08c;
}
.vr-pass.warn {
  color: #e0b050;
}
.vr-event {
  border: 1px solid var(--border-1, #2a2e36);
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 10px;
}
.vr-event-head {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: baseline;
  font-size: 13px;
}
.vr-event-name {
  font-weight: 600;
}
.vr-rate,
.vr-votes {
  color: var(--text-3, #9aa0aa);
}
.vr-tone.ok {
  color: #6fd08c;
}
.vr-tone.bad {
  color: #ff7b7b;
}
.vr-tone.warn {
  color: #e0b050;
}
.vr-tone.muted {
  color: var(--text-3, #9aa0aa);
}
.vr-vote-row {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}
.vr-vote {
  padding: 4px 12px;
  border-radius: 6px;
  border: 1px solid var(--border-1, #2a2e36);
  background: transparent;
  color: inherit;
  cursor: pointer;
  font-size: 12px;
}
.vr-vote.active {
  background: var(--accent-1, #3b82f6);
  border-color: var(--accent-1, #3b82f6);
  color: #fff;
}
.vr-time {
  width: 120px;
  padding: 4px 8px;
  border-radius: 6px;
  border: 1px solid var(--border-1, #2a2e36);
  background: var(--surface-0, #0f1115);
  color: inherit;
  font-size: 12px;
}
.vr-submit {
  margin-top: 6px;
  padding: 8px 18px;
  border-radius: 8px;
  border: none;
  background: var(--accent-1, #3b82f6);
  color: #fff;
  cursor: pointer;
  font-size: 13px;
}
.vr-submit:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.vr-hint {
  color: var(--text-3, #9aa0aa);
  font-size: 13px;
}
.vr-mini {
  margin-top: 6px;
  padding: 3px 10px;
  border-radius: 6px;
  border: 1px solid var(--border-1, #2a2e36);
  background: transparent;
  color: inherit;
  cursor: pointer;
  font-size: 12px;
}
.vr-newround {
  margin: 4px 0 12px;
  font-size: 12px;
}
.vr-newround summary {
  cursor: pointer;
  color: var(--text-2, #c2c6cc);
  margin-bottom: 8px;
}
.vr-reliability {
  margin-top: 18px;
}
.vr-rel-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.vr-rel-table th,
.vr-rel-table td {
  border: 1px solid var(--border-1, #2a2e36);
  padding: 4px 6px;
  text-align: right;
}
.vr-rel-table th:first-child,
.vr-rel-table td:first-child {
  text-align: left;
}
.vr-rel-table thead th {
  color: var(--text-3, #9aa0aa);
  font-weight: 500;
}
</style>
