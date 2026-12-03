/**
 * 视频分析后的状态提示归一：把后端 video 端点返回的视觉 audit 与音轨 audit
 * 压成一条面向用户的提示串。context 为空时，用户最需要知道「为什么没有内容」，
 * 所以视觉失败优先，其次才是音轨转写来源。
 *
 * 纯函数：不读 DOM、不 fetch，可被 Node 单测直接跑。后端 audit 的 mode/reason
 * 是枚举字符串，这里集中处理，避免散落在组件里的判定随后端取值漂移。
 */
export interface VisionAudit {
  mode?: string
  provider?: string
  model?: string
  reason?: string
  error?: string
}

export interface AudioTranscriptAudit {
  status?: string
  reason?: string
  source?: string
  cue_count?: number
}

export interface AudioTranscriptView {
  available: boolean
  cues?: unknown[]
  audit?: AudioTranscriptAudit
}

const VISION_REASON_LABEL: Record<string, string> = {
  vision_model_missing: '未配置视觉模型',
  vision_capability_unverified: '视觉模型能力未核实',
}

function visionNoticeOf(audit?: VisionAudit): string {
  if (!audit) return ''
  if (audit.mode !== 'unavailable' && audit.mode !== 'error') return ''
  const reason = (audit.reason && VISION_REASON_LABEL[audit.reason])
    || audit.error
    || audit.reason
    || '视觉分析失败'
  return `视觉：${reason}，未得到画面观察。`
}

function audioNoticeOf(transcript?: AudioTranscriptView): string {
  if (!transcript) return ''
  const audit = transcript.audit
  if (transcript.available && audit?.source) {
    const n = transcript.cues?.length || audit.cue_count || 0
    const label = audit.source === 'stt_local' ? '本机 Whisper 本地转写' : '远程 STT 转写'
    return `音轨：${label}（${n} 段）`
  }
  if (audit?.reason) {
    return audit.reason === 'stt_not_configured'
      ? '音轨：未配置服务端语音识别，未转写。'
      : `音轨：未转写（${audit.reason}）。`
  }
  return ''
}

export function buildVideoNotice(
  visionAudit?: VisionAudit,
  transcript?: AudioTranscriptView,
): string {
  return [visionNoticeOf(visionAudit), audioNoticeOf(transcript)]
    .filter(Boolean)
    .join(' ')
}
