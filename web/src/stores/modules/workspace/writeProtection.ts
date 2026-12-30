import { computed, onScopeDispose, reactive, ref } from 'vue'
import { ApiError } from '@/utils/http'
import { codePoints } from '@/utils/validation'
import type { BlockedWriteState, PendingWrite, WorkspaceState } from './state'
import { createWriteFingerprint } from './writeFingerprint'

function rejectionReason(error: ApiError): BlockedWriteState {
  if (error.code === 'CAPACITY_LIMIT' && error.status === 429) {
    if (error.retryAfterState === 'absent') return 'capacity'
    return error.retryAfterState === 'valid' ? 'temporary-protected' : 'invalid'
  }
  if (error.code === 'REQUEST_IN_PROGRESS' && error.status === 409) return 'in-progress'
  const invalid = ['INVALID_RESPONSE', 'CAPACITY_LIMIT', 'PARAM_INVALID', 'BAD_REQUEST', 'SPACE_UNAVAILABLE', 'REQUEST_IN_PROGRESS']
  return invalid.includes(error.code) ? 'invalid' : 'unknown'
}

export function createWriteProtection(state: WorkspaceState) {
  const {
    authenticated, epoch, kbId, sessionId, accessBlocked, space, busy, pending, pendingWriteState,
    question, validatingWrite, notice, errors,
  } = state

  /**
   * 目的：以请求范围保留未知写入保护，不留问题原文或可重放正文。
   * 约束：仅保存库/会话/操作、本次幂等键及保护原因；同范围未知时保守禁止新写。
   * 边界：读拒绝和切页不能解锁；只有该笔写的明确拒绝/成功或身份清理可解除。
   */
  const unresolved = reactive(new Map<string, { key: string; reason: BlockedWriteState }>())
  const temporaryRefusals = reactive(new Map<string, { until: number; fingerprints: Set<string> }>())
  const fingerprint = createWriteFingerprint()
  let validationSequence = 0
  const cooldownClock = ref(Date.now())
  let cooldownTimer: ReturnType<typeof setTimeout> | undefined
  function clearCooldownTimer() { if (cooldownTimer !== undefined) clearTimeout(cooldownTimer); cooldownTimer = undefined }
  function scheduleCooldown() {
    clearCooldownTimer(); cooldownClock.value = Date.now()
    const future = [...temporaryRefusals.values()].map(item => item.until).filter(time => time > Date.now())
    if (future.length) cooldownTimer = setTimeout(scheduleCooldown, Math.min(Math.max(1, Math.min(...future) - Date.now()), 2147483647))
  }
  onScopeDispose(clearTemporaryRefusals)

  function cancelValidation() {
    validationSequence++
    validatingWrite.value = false
    pendingWriteState.value = 'unknown'
  }

  function clearTemporaryRefusals() {
    temporaryRefusals.clear()
    clearCooldownTimer()
    fingerprint.clear()
  }

  function clearIdentity() {
    clearTemporaryRefusals()
    unresolved.clear()
  }

  function canStartWrite(kind: PendingWrite['kind']) {
    return authenticated.value && !accessBlocked.value && !!space.value?.canAsk && space.value.status === 'AVAILABLE'
      && !busy.write && !busy.messages && !validatingWrite.value
      && (kind === 'question' ? !!sessionId.value : !busy.sessions)
  }
  const intentId = (kind: PendingWrite['kind'], kb: string, session: string) => JSON.stringify([kind, kb, session])
  function releaseIntent(intent: PendingWrite) {
    const scope = intentId(intent.kind, intent.kbId, intent.sessionId)
    if (unresolved.get(scope)?.key === intent.key) unresolved.delete(scope)
  }

  function reserve(intent: PendingWrite) {
    unresolved.set(intentId(intent.kind, intent.kbId, intent.sessionId), { key: intent.key, reason: 'unknown' })
  }

  function deny(key: string) {
    for (const [scope, entry] of unresolved) {
      if (entry.key === key) unresolved.delete(scope)
    }
  }

  function reject(error: ApiError) {
    if (!pending.value) return
    const definiteRejection = (error.code === 'BAD_REQUEST' && [0, 400].includes(error.status))
      || (error.code === 'PARAM_INVALID' && error.status === 422)
      || (error.code === 'SPACE_UNAVAILABLE' && error.status === 409)
    if (definiteRejection) {
      releaseIntent(pending.value)
      pendingWriteState.value = 'rejected'
    } else if (pendingWriteState.value !== 'temporary') {
      const reason = rejectionReason(error)
      const scope = intentId(pending.value.kind, pending.value.kbId, pending.value.sessionId)
      if (unresolved.get(scope)?.key === pending.value.key) unresolved.set(scope, { key: pending.value.key, reason })
      pendingWriteState.value = reason
    }
  }

  const questionWaiting = computed(() => {
    void cooldownClock.value
    return (temporaryRefusals.get(intentId('question', kbId.value, sessionId.value))?.until ?? 0) > Date.now()
  })
  const questionWriteUnresolved = computed(() => unresolved.has(intentId('question', kbId.value, sessionId.value)) || questionWaiting.value)
  const sessionWriteUnresolved = computed(() => unresolved.has(intentId('session', kbId.value, '')))
  const blockedWriteMessage = (reason: BlockedWriteState) => ({
    unknown: '先前写入结果尚未核实。', capacity: '本轮容量已满，未提供恢复等待期。',
    'in-progress': '原请求仍在处理中。', invalid: '写入响应异常，不能确认安全恢复条件。',
    'temporary-protected': '已返回临时拒绝，但暂不能安全区分新的独立提交。',
  })[reason]
  const writePauseMessage = computed(() => {
    const entry = unresolved.get(intentId('question', kbId.value, sessionId.value)) ?? unresolved.get(intentId('session', kbId.value, ''))
    return entry ? blockedWriteMessage(entry.reason) : questionWaiting.value ? '临时拥塞等待期尚未结束；到期后可输入不同的新问题。' : ''
  })
  const canAskQuestion = computed(() => canStartWrite('question') && !pending.value
    && !questionWriteUnresolved.value)
  const canCreateSession = computed(() => canStartWrite('session') && !pending.value
    && !sessionWriteUnresolved.value)

  /**
   * 目的：仅将有效429临时拒绝转为有期限等待和原意图指纹保护。
   * 约束：状态/错误包/等待值均须成立，且仍为该代次、范围和幂等键；未知与满额不释放。
   * 边界：指纹失败或异步期间切页保持原范围锁；创建正文恒为{}，不存在可区分的新正文。
   */
  async function recordTemporaryRefusal(intent: PendingWrite, error: unknown, started: number) {
    if (intent.kind !== 'question' || !(error instanceof ApiError)) return
    if (error.status !== 429 || error.code !== 'CAPACITY_LIMIT' || !error.retryAt) return
    const scope = intentId(intent.kind, intent.kbId, intent.sessionId)
    const signature = await fingerprint.sign(scope, intent.question)
    if (!signature || started !== epoch.value || accessBlocked.value) return
    if (pending.value?.key !== intent.key || unresolved.get(scope)?.key !== intent.key) return
    const earlier = temporaryRefusals.get(scope)
    const fingerprints = new Set(earlier?.fingerprints ?? [])
    fingerprints.add(signature)
    temporaryRefusals.set(scope, { until: Math.max(earlier?.until ?? 0, error.retryAt), fingerprints })
    releaseIntent(intent); intent.question = ''; question.value = ''; pendingWriteState.value = 'temporary'; scheduleCooldown()
  }

  /** 校验与发起同一意图之间不再异步让出执行权，避免重复提交或切库后错发。 */
  async function submitQuestion(send: (normalized: string) => Promise<boolean>) {
    const normalized = question.value.trim()
    if (!normalized || codePoints(normalized) > 2000 || !canAskQuestion.value) return false
    const started = epoch.value
    const scope = intentId('question', kbId.value, sessionId.value)
    if (temporaryRefusals.has(scope)) {
      const sequence = ++validationSequence
      validatingWrite.value = true
      const signature = await fingerprint.sign(scope, normalized)
      if (sequence !== validationSequence || started !== epoch.value) return false
      validatingWrite.value = false
      if (!signature) { notice.value = '无法核验本次问题是否与原请求重复，本次未发送，请稍后核查。'; return false }
      if (temporaryRefusals.get(scope)?.fingerprints.has(signature)) {
        notice.value = '本问题与先前临时拒绝的原意图相同，禁止换键补发；请核查历史或输入确实不同的新问题。'
        return false
      }
      if (question.value.trim() !== normalized || !canAskQuestion.value) return false
    }
    return send(normalized)
  }

  function dismissPending() {
    const intent = pending.value
    const scope = intent ? intentId(intent.kind, intent.kbId, intent.sessionId) : ''
    pending.value = null; question.value = ''; delete errors.write
    if (unresolved.has(scope)) notice.value = `已结束本次恢复并清除问题原文。${blockedWriteMessage(unresolved.get(scope)!.reason)}本运行身份内该请求范围暂停新写入，请查看授权历史或使用追踪 ID 核查。`
    else if (temporaryRefusals.has(scope)) notice.value = '已清除问题原文。本次为临时拥塞拒绝，请遵守等待期；到期后可输入确实不同的新问题，原意图仍禁止换键补发。'
    else if (intent) notice.value = '本次请求已明确拒绝，原问题已清除；可在当前授权范围修正输入后提交新的请求。'
    else notice.value = '已清除本次输入，请按当前权限和恢复状态继续操作。'
  }

  return {
    cancelValidation, clearIdentity, reserve, deny, reject, releaseIntent, canStartWrite,
    recordTemporaryRefusal, submitQuestion,
    view: {
      canAskQuestion, canCreateSession, writePauseMessage, questionWaiting,
      questionWriteUnresolved, sessionWriteUnresolved, dismissPending,
    },
  }
}
