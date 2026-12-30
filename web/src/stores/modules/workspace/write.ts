import { ref } from 'vue'
import type { WorkspaceScope } from './auth'
import { emptyPage, type ReadChannel } from './state'

interface HistoryActions {
  loadMessages: () => Promise<boolean>
  loadSessions: () => Promise<boolean>
  retryRead: (channel: ReadChannel) => Promise<boolean>
}

export function createWriteActions(
  { state, client, run, invalidate, pagination, protection }: WorkspaceScope,
  { loadMessages, loadSessions, retryRead }: HistoryActions,
) {
  const {
    accessBlocked, epoch, errors, kbId, sessionId, sessions, messages, messageBack,
    pending, pendingWriteState, question, traceId, notice,
  } = state
  const { canStartWrite, releaseIntent, recordTemporaryRefusal } = protection

  /**
   * 目的：在没有独立证据时关闭实际重放。
   * 约束：冻结契约无证明接口，内部状态不对外暴露且没有置真路径。
   * 边界：历史、操作者声明和直接修改 pending 均不能授予重发。
   */
  const independentlyVerified = ref(false)

  async function sendPending() {
    const intent = pending.value
    if (!intent || !canStartWrite(intent.kind)) return false
    invalidate('messages'); delete errors.messages
    const needsHistory = intent.kind === 'question' && messages.value.items.length > 0
    const started = epoch.value
    messages.value = emptyPage()
    protection.reserve(intent)
    if (intent.kind === 'session') {
      return run('write', () => client.createSession(intent.kbId, intent.key), result => {
        invalidate('sessions'); delete errors.sessions
        sessionId.value = result.data.sessionId
        sessions.value.items = [result.data, ...sessions.value.items.filter(item => item.sessionId !== result.data.sessionId)]
        releaseIntent(intent)
        pending.value = null; question.value = ''; traceId.value = result.traceId
      })
    }
    const posted = await run('write', async () => {
      try { return await client.ask(intent.kbId, intent.sessionId, intent.question, intent.key) }
      catch (error) { await recordTemporaryRefusal(intent, error, started); throw error }
    }, result => {
      invalidate('messages'); delete errors.messages
      messages.value = { items: [result.data], nextCursor: null }
      pagination.cursor = null; messageBack.value = []
      releaseIntent(intent)
      pending.value = null; question.value = ''; traceId.value = result.traceId
      notice.value = '本次检索记录已保存。可刷新历史查看全部记录。'
    })
    if (posted && started === epoch.value && needsHistory) {
      const refreshed = await loadMessages()
      if (started === epoch.value && !refreshed && !accessBlocked.value) notice.value = '问题已保存，但历史重新核查失败；未展示旧消息或来源。'
    }
    return posted && started === epoch.value
  }

  function startWrite(kind: 'session' | 'question', text = '') {
    pendingWriteState.value = 'unknown'
    pending.value = {
      kind, key: crypto.randomUUID(), kbId: kbId.value, sessionId: kind === 'session' ? '' : sessionId.value,
      question: text, retries: 0, historyChecked: false, notSubmittedConfirmed: false,
    }
    if (kind === 'question') notice.value = ''
    return sendPending()
  }

  async function createSession() {
    if (!protection.view.canCreateSession.value) return false
    return startWrite('session')
  }

  function ask() {
    return protection.submitQuestion(text => startWrite('question', text))
  }

  async function checkPendingHistory() {
    const intent = pending.value
    if (!intent) return false
    const channel = intent.kind === 'question' ? 'messages' : 'sessions'
    const loadHistory = intent.kind === 'question' ? loadMessages : loadSessions
    const ok = errors[channel] ? await retryRead(channel) : await loadHistory()
    if (pending.value === intent && ok) {
      intent.historyChecked = true
      notice.value = '已读取历史；记录或空页均不能独自确认原请求是否提交。未获独立核实前保持待确认。'
    }
    return ok
  }
  /**
   * 目的：把读取历史与独立确认未提交分开，避免未知写入重复执行。
   * 约束：冻结接口没有运行期/提交结果证明；独立证明状态不对外暴露，也没有置真入口。
   * 边界：布尔声明和空历史均不足；保留原键待核查，所有实际重放均拒绝。
   */
  function confirmPendingNotSubmitted(confirmed: boolean) {
    if (pending.value?.historyChecked && confirmed) notice.value = '操作者声明不是独立证据。现有接口无法核实运行期与未提交状态，禁止重发。'
  }
  function canRetryWrite(now: number) {
    const intent = pending.value
    const error = errors.write
    return !!intent && intent.kbId === kbId.value && (intent.kind === 'session' || intent.sessionId === sessionId.value)
      && canStartWrite(intent.kind) && !!error && intent.retries < 1 && intent.historyChecked
      && intent.notSubmittedConfirmed && independentlyVerified.value && now >= error.retryAt
      && ['UPSTREAM_TIMEOUT', 'NETWORK_ERROR', 'REQUEST_IN_PROGRESS', 'CAPACITY_LIMIT'].includes(error.code)
      && (error.code !== 'CAPACITY_LIMIT' || error.retryAt > 0)
  }
  async function retryWrite(sameRunConfirmed: boolean) {
    if (!sameRunConfirmed || !canRetryWrite(Date.now()) || !pending.value) return false
    pending.value.retries++; pending.value.historyChecked = false; pending.value.notSubmittedConfirmed = false
    return sendPending()
  }

  return {
    ...protection.view, createSession, ask, checkPendingHistory,
    confirmPendingNotSubmitted, canRetryWrite, retryWrite,
  }
}
