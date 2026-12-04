<script setup lang="ts">
// 视频审核抽屉：看板 + 审核投票。
// 数据集固定于当前项目的 .docmind/video-review（后端限定路径）。
// 读：用例状态、多审核员一致率、审核员可靠性、轮次。
// 写：逐事件 confirm/correct/reject 投票、建轮/关轮（后端 X-DocMind-Surface 放行）。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { videoReviewApi } from '../api'
import type {
  AdjudicationCandidate,
  AgreementResponse,
  BundleRow,
  CaseListResponse,
  DatasetLintReport,
  EventVoteRow,
  ReliabilityRow,
  ReportRow,
  ReviewCaseRow,
  ReviewFrame,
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

// —— 质量与审计（质检 / 仲裁 / 审计包）——
const lintReport = ref<DatasetLintReport | null>(null)
// 结构通过 ≠ 画面已核实：无字幕证据且未人工审核的用例，事件是否真发生只能靠人看画面。
const visualUnverified = computed(() => {
  const q = lintReport.value?.annotation_quality
  const n = q && typeof q === 'object' ? (q as { visual_unverified_cases?: unknown }).visual_unverified_cases : undefined
  return typeof n === 'number' && n > 0 ? n : 0
})
const adjudication = ref<AdjudicationCandidate | null>(null)
const bundles = ref<BundleRow[]>([])
const reports = ref<ReportRow[]>([])
const frames = ref<ReviewFrame[]>([])
const framesError = ref('')
const framesBusy = ref(false)
const auditBusy = ref(false)
const lintBusy = ref(false)
const adjudicateBusy = ref(false)
const reportBusy = ref(false)

async function loadLint() {
  lintBusy.value = true
  try {
    const data = await videoReviewApi.lint()
    lintReport.value = data.lint
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '读取数据集质检失败'
  } finally {
    lintBusy.value = false
  }
}

async function previewAdjudication() {
  if (!selectedCase.value) return
  adjudicateBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    const data = await videoReviewApi.previewAdjudication(selectedCase.value, {
      roundId: selectedRound.value || undefined,
    })
    adjudication.value = data.adjudication
    notice.value = data.adjudication.report?.passed
      ? '仲裁候选已生成，可写回金标准。'
      : '审核未达成一致门槛，暂不可仲裁。'
  } catch (exc) {
    adjudication.value = null
    error.value = exc instanceof Error ? exc.message : '仲裁预览失败'
  } finally {
    adjudicateBusy.value = false
  }
}

async function applyAdjudication() {
  if (!selectedCase.value || !adjudication.value) return
  adjudicateBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    const data = await videoReviewApi.applyAdjudication(selectedCase.value, {
      roundId: selectedRound.value || undefined,
    })
    notice.value = data.applied?.gold_eligible
      ? '已按多数结果写回，用例晋级金标准。'
      : '已写回仲裁结果。'
    adjudication.value = null
    await loadCases()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '应用仲裁失败'
  } finally {
    adjudicateBusy.value = false
  }
}

async function loadBundles() {
  try {
    const data = await videoReviewApi.listBundles()
    bundles.value = data.bundles || []
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '读取审计包列表失败'
  }
}

async function exportBundle() {
  auditBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    const data = await videoReviewApi.exportBundle()
    notice.value = `已导出审计包 ${data.bundle.name}（${data.bundle.sha256.slice(0, 12)}）。`
    await loadBundles()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '导出审计包失败'
  } finally {
    auditBusy.value = false
  }
}

async function verifyBundle(name: string) {
  auditBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    await videoReviewApi.verifyBundle(name)
    notice.value = `审计包 ${name} 校验通过。`
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '校验审计包失败'
  } finally {
    auditBusy.value = false
  }
}

async function importBundle(name: string) {
  auditBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    const data = await videoReviewApi.importBundle(name)
    notice.value = `已恢复到 ${data.imported.name}（可继续审核/仲裁）。`
    await loadBundles()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '导入审计包失败'
  } finally {
    auditBusy.value = false
  }
}

async function loadReports() {
  try {
    const data = await videoReviewApi.listReports()
    reports.value = data.reports || []
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '读取报告列表失败'
  }
}

async function loadFrames() {
  frames.value = []
  framesError.value = ''
  if (!selectedCase.value) return
  framesBusy.value = true
  try {
    const data = await videoReviewApi.caseFrames(selectedCase.value)
    frames.value = data.frames || []
  } catch (exc) {
    // 抽帧失败（如媒体缺失/不可解码）不阻断审核投票，只提示。
    framesError.value = exc instanceof Error ? exc.message : '读取用例画面失败'
  } finally {
    framesBusy.value = false
  }
}

async function createReport() {
  reportBusy.value = true
  error.value = ''
  notice.value = ''
  try {
    const data = await videoReviewApi.createReport(selectedRound.value || undefined)
    notice.value = `已生成审核报告 ${data.report.name}。`
    await loadReports()
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : '生成报告失败'
  } finally {
    reportBusy.value = false
  }
}

function openReport(name: string) {
  window.open(videoReviewApi.reportHtmlUrl(name), '_blank', 'noopener')
}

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
    if (selectedCase.value) {
      await loadCaseDetail()
      void loadFrames()
    }
    await Promise.all([loadBundles(), loadLint(), loadReports()])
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
  void loadFrames()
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

          <details class="vr-newround" open>
            <summary>质量与审计</summary>
            <div class="vr-audit">
              <div class="vr-audit-row">
                <span>数据集质检</span>
                <span v-if="lintReport" :class="['vr-pass', lintReport.passed ? 'ok' : 'bad']">
                  {{ lintReport.status }} · {{ lintReport.counts.passed }}/{{ lintReport.counts.cases }} 通过
                </span>
                <span v-else class="vr-meta">{{ lintBusy ? '读取中…' : '未读取' }}</span>
                <button class="vr-mini" type="button" :disabled="lintBusy" @click="loadLint">刷新</button>
              </div>
              <div v-if="visualUnverified" class="vr-audit-row">
                <span>画面核实</span>
                <span class="vr-pass warn">
                  {{ visualUnverified }}/{{ lintReport?.counts.cases }} 个用例结构通过但画面未核实
                </span>
              </div>
              <div class="vr-audit-row">
                <span>仲裁</span>
                <span class="vr-meta">
                  {{ adjudication?.report?.passed ? '已成熟，可写回金标准' : '需一致票后才可写回' }}
                </span>
              </div>
              <div class="vr-audit-actions">
                <button class="vr-mini" type="button" :disabled="adjudicateBusy || !selectedCase" @click="previewAdjudication">
                  预览仲裁
                </button>
                <button
                  class="vr-mini"
                  type="button"
                  :disabled="adjudicateBusy || !adjudication?.report?.passed"
                  :title="adjudication?.report?.passed ? '' : '预览且达成门槛后可写回'"
                  @click="applyAdjudication"
                >
                  写回金标准
                </button>
              </div>
              <details class="vr-newround vr-bundles">
                <summary>审计包（导出 / 校验 / 恢复）</summary>
                <div class="vr-audit-actions">
                  <button class="vr-mini" type="button" :disabled="auditBusy" @click="exportBundle">
                    {{ auditBusy ? '处理中…' : '导出审计包' }}
                  </button>
                </div>
                <ul v-if="bundles.length" class="vr-bundle-list">
                  <li v-for="bundle in bundles" :key="bundle.name" class="vr-bundle">
                    <span class="vr-bundle-name" :title="bundle.name">{{ bundle.name }}</span>
                    <span class="vr-meta">{{ Math.ceil(bundle.bytes / 1024) }}KB</span>
                    <button class="vr-mini" type="button" :disabled="auditBusy" @click="verifyBundle(bundle.name)">校验</button>
                    <button class="vr-mini" type="button" :disabled="auditBusy" @click="importBundle(bundle.name)">恢复</button>
                  </li>
                </ul>
                <p v-else class="vr-hint">还没有审计包。导出后可用于离线归档或迁移到另一台机器恢复。</p>
              </details>
              <details class="vr-newround vr-bundles">
                <summary>审核报告（HTML + JSON）</summary>
                <div class="vr-audit-actions">
                  <button class="vr-mini" type="button" :disabled="reportBusy" @click="createReport">
                    {{ reportBusy ? '生成中…' : '生成报告' }}
                  </button>
                </div>
                <ul v-if="reports.length" class="vr-bundle-list">
                  <li v-for="rep in reports" :key="rep.name" class="vr-bundle">
                    <span class="vr-bundle-name" :title="rep.name">{{ rep.name }}</span>
                    <span v-if="typeof rep.cases === 'number'" class="vr-meta">{{ rep.cases }} 例</span>
                    <button
                      class="vr-mini"
                      type="button"
                      :disabled="!rep.has_html"
                      @click="openReport(rep.name)"
                    >
                      打开
                    </button>
                  </li>
                </ul>
                <p v-else class="vr-hint">还没有报告。生成后可在新标签页查看 HTML 报告。</p>
              </details>
            </div>
          </details>
        </section>

        <section class="vr-main">
          <div class="vr-frames">
            <h4>用例画面（按事件时间点抽取）</h4>
            <p v-if="framesBusy" class="vr-hint">正在抽取关键帧…</p>
            <p v-else-if="framesError" class="vr-hint vr-frames-err">{{ framesError }}</p>
            <div v-else-if="frames.length" class="vr-frame-grid">
              <figure v-for="(frame, i) in frames" :key="i" class="vr-frame">
                <img :src="'data:image/jpeg;base64,' + frame.image_b64" :alt="frame.labels.join('；')" />
                <figcaption>
                  <span class="vr-frame-t">{{ frame.actual_s.toFixed(2) }}s</span>
                  <span class="vr-frame-label">{{ frame.labels.join('；') }}</span>
                </figcaption>
              </figure>
            </div>
            <p v-else class="vr-hint">选择用例后显示按事件时间点抽取的画面，便于对照审核。</p>
          </div>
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
.vr-pass.bad {
  color: #ff7b7b;
}
.vr-frames {
  margin-bottom: 16px;
}
.vr-frames-err {
  color: #e0b050;
}
.vr-frame-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 8px;
  margin-top: 8px;
}
.vr-frame {
  margin: 0;
  border: 1px solid var(--border-1, #2a2e36);
  border-radius: 6px;
  overflow: hidden;
}
.vr-frame img {
  display: block;
  width: 100%;
  height: auto;
  background: #000;
}
.vr-frame figcaption {
  padding: 4px 6px;
  font-size: 11px;
  line-height: 1.4;
  color: var(--text-3, #9aa0aa);
}
.vr-frame-t {
  font-weight: 600;
  color: var(--text-2, #c2c6cc);
  margin-right: 4px;
}
.vr-frame-label {
  word-break: break-word;
}
.vr-audit {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
}
.vr-audit-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.vr-audit-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.vr-bundles {
  margin-top: 4px;
}
.vr-bundle-list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.vr-bundle {
  display: flex;
  align-items: center;
  gap: 6px;
}
.vr-bundle-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
