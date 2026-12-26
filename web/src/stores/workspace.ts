import { computed, reactive, ref } from 'vue'
import { defineStore } from 'pinia'
import { ApiError, asApiError, createClient, isAbort } from '../api/client'
import { codePoints, parseTopK } from '../api/contracts'
import type { Message, Page, Session, Settings, Space } from '../api/contracts'

type Channel = 'auth' | 'spaces' | 'detail' | 'sessions' | 'messages' | 'write' | 'settings'
export type ReadChannel = Exclude<Channel, 'auth' | 'write'>
interface PendingWrite { kind: 'session' | 'question'; key: string; kbId: string; sessionId: string; question: string; retries: number; historyChecked: boolean }
const emptyPage = <T>(): Page<T> => ({ items: [], nextCursor: null })

/**
 * 目的：协调页面作用域、真实服务端数据和有限手动恢复。
 * 约束：凭据留在 client 闭包；任何身份/库/会话切换都取消请求并清空旧视图。
 * 边界：只有响应完整校验且代次匹配才发布状态；失败不制造历史或保存成功。
 */
export const useWorkspace = defineStore('workspace', () => {
  const authenticated = ref(false)
  const authError = ref<ApiError | null>(null)
  const accessBlocked = ref(false)
  const epoch = ref(0)
  const kbId = ref('')
  const sessionId = ref('')
  const spaces = ref(emptyPage<Space>())
  const space = ref<Space | null>(null)
  const sessions = ref(emptyPage<Session>())
  const messages = ref(emptyPage<Message>())
  const settings = ref<Settings | null>(null)
  const draftTopK = ref('')
  const question = ref('')
  const pending = ref<PendingWrite | null>(null)
  const settingsNeedsRead = ref(false)
  const notice = ref('')
  const traceId = ref('')
  const busy = reactive<Partial<Record<Channel, boolean>>>({})
  const errors = reactive<Partial<Record<Channel, ApiError>>>({})
  const readRetries = reactive<Partial<Record<Channel, number>>>({})
  const sequences: Partial<Record<Channel, number>> = {}
  const client = createClient(error => { reset(true); authError.value = error })

  /**
   * 目的：同一页面内也按请求顺序提交列表结果，防止旧历史遮盖新写入。
   * 约束：读写互斥是第一层保护；独立序号使已失效响应及 finally 无权改状态。
   * 边界：权限失效统一撤销未决请求，只有重新进入并核验资源才能恢复操作。
   */
  function invalidate(channel: Channel) {
    sequences[channel] = (sequences[channel] ?? 0) + 1
    busy[channel] = false
  }
  function blockAccess() {
    client.cancel(); accessBlocked.value = true; traceId.value = ''
    for (const channel of ['spaces', 'detail', 'sessions', 'messages', 'write', 'settings'] as Channel[]) invalidate(channel)
    messages.value = emptyPage(); sessions.value = emptyPage(); settings.value = null
    sessionId.value = ''; question.value = ''; pending.value = null; notice.value = ''; settingsNeedsRead.value = true
    if (space.value) space.value = { ...space.value, canAsk: false, canConfigure: false }
  }

  function reset(identity = false) {
    epoch.value++; client.cancel()
    kbId.value = ''; sessionId.value = ''; space.value = null
    spaces.value = emptyPage(); sessions.value = emptyPage(); messages.value = emptyPage()
    settings.value = null; draftTopK.value = ''; question.value = ''; pending.value = null
    notice.value = ''; traceId.value = ''; settingsNeedsRead.value = false; accessBlocked.value = false
    for (const key of Object.keys(busy) as Channel[]) delete busy[key]
    for (const key of Object.keys(errors) as Channel[]) delete errors[key]
    for (const key of Object.keys(readRetries) as Channel[]) delete readRetries[key]
    if (identity) { authenticated.value = false; authError.value = null; client.clear() }
  }
  function logout() { reset(true) }
  function context(kb = '', session = '') { reset(); kbId.value = kb; sessionId.value = session }
  async function run<T>(channel: Channel, action: () => Promise<T>, apply: (value: T) => void): Promise<boolean> {
    if (busy[channel]) return false
    const started = epoch.value
    const sequence = (sequences[channel] ?? 0) + 1
    sequences[channel] = sequence
    const current = () => started === epoch.value && sequence === sequences[channel]
    busy[channel] = true; delete errors[channel]
    try {
      const result = await action()
      if (!current()) return false
      apply(result)
      return true
    } catch (error) {
      if (current() && !isAbort(error)) {
        errors[channel] = asApiError(error)
        if (['FORBIDDEN', 'NOT_FOUND'].includes(errors[channel].code)) {
          blockAccess()
          if (channel === 'detail') space.value = null
          if (channel === 'spaces') spaces.value = emptyPage()
        }
        if (errors[channel].code === 'SPACE_UNAVAILABLE' && space.value) {
          space.value = { ...space.value, status: 'UNAVAILABLE', canAsk: false, canConfigure: false }
        }
      }
      return false
    } finally { if (current()) busy[channel] = false }
  }
  async function login(credential: string) {
    reset(true)
    const started = epoch.value
    if (!credential.trim() || /\s/.test(credential.trim())) { errors.auth = new ApiError('UNAUTHENTICATED'); return false }
    client.authenticate(credential.trim())
    const ok = await run('auth', () => client.spaces(), result => {
      spaces.value = result.data; authenticated.value = true; traceId.value = result.traceId
    })
    if (!ok && started === epoch.value) client.clear()
    return ok
  }
  async function loadSpaces(more = false) {
    if (accessBlocked.value || busy.spaces || (more && !spaces.value.nextCursor)) return false
    const cursor = more ? spaces.value.nextCursor : null
    if (!more) spaces.value = emptyPage()
    return run('spaces', () => client.spaces(cursor), result => {
      spaces.value = { ...result.data, items: more ? [...spaces.value.items, ...result.data.items] : result.data.items }
      traceId.value = result.traceId
    })
  }
  async function loadDetail() {
    if (accessBlocked.value || busy.detail) return false
    space.value = null
    return run('detail', () => client.space(kbId.value), result => { space.value = result.data; traceId.value = result.traceId })
  }
  async function loadSessions(more = false) {
    if (accessBlocked.value || busy.write || busy.sessions || (more && !sessions.value.nextCursor)) return false
    const cursor = more ? sessions.value.nextCursor : null
    if (!more) sessions.value = emptyPage()
    return run('sessions', () => client.sessions(kbId.value, cursor), result => {
      sessions.value = { ...result.data, items: more ? [...sessions.value.items, ...result.data.items] : result.data.items }
      traceId.value = result.traceId
    })
  }
  async function loadMessages(more = false) {
    if (accessBlocked.value || !sessionId.value || busy.write || busy.messages || (more && !messages.value.nextCursor)) return false
    const cursor = more ? messages.value.nextCursor : null
    if (!more) messages.value = emptyPage()
    return run('messages', () => client.messages(kbId.value, sessionId.value, cursor), result => {
      messages.value = { ...result.data, items: more ? [...messages.value.items, ...result.data.items] : result.data.items }
      traceId.value = result.traceId
    })
  }
  async function loadSettings(preserveDraft = false) {
    if (accessBlocked.value || busy.settings) return false
    const started = epoch.value
    notice.value = ''
    settingsNeedsRead.value = true
    settings.value = null
    const ok = await run('settings', () => client.settings(kbId.value), result => {
      settings.value = result.data
      if (!preserveDraft) draftTopK.value = String(result.data.topK)
      settingsNeedsRead.value = false; traceId.value = result.traceId
      notice.value = `已读取当前已保存值：Top K ${result.data.topK}，设置版本 ${result.data.revision}。`
        + (draftTopK.value !== String(result.data.topK) ? '草稿已保留，请比较后决定是否保存。' : '')
    })
    if (!ok && started === epoch.value) notice.value = accessBlocked.value
      ? '当前设置值未确认，请返回授权列表重新选择。'
      : '当前设置值未确认。草稿已保留，请重新读取。'
    return ok
  }
  const dirtySettings = computed(() => draftTopK.value !== '' && (!settings.value || draftTopK.value !== String(settings.value.topK)))
  async function saveSettings() {
    const topK = parseTopK(draftTopK.value)
    if (accessBlocked.value || topK === null || !settings.value || !space.value?.canConfigure || settingsNeedsRead.value || !dirtySettings.value || busy.settings) return false
    const started = epoch.value
    const previous = settings.value
    notice.value = ''
    const ok = await run('settings', () => client.saveSettings(kbId.value, topK, previous.revision), result => {
      settings.value = result.data; traceId.value = result.traceId
    })
    if (started !== epoch.value) return false
    if (!ok) {
      settingsNeedsRead.value = true
      if (errors.settings?.code === 'REVISION_CONFLICT') notice.value = '草稿已保留，请先重新读取当前值，再比较并决定是否保存。'
      else notice.value = '保存结果待确认，请先重新读取；不会自动重复写入。'
      return false
    }
    settingsNeedsRead.value = true
    const confirmed = await loadSettings(true)
    if (started !== epoch.value) return false
    if (confirmed && settings.value?.topK === topK && settings.value.revision === previous.revision + 1) {
      draftTopK.value = String(topK)
      notice.value = '已保存并回读确认；后续该知识库检索将读取此设置。'
    } else notice.value = confirmed ? '保存后设置又发生变化。已展示当前服务端值，请比较草稿。' : '保存已返回，但回读失败；生效值待确认，请重新读取。'
    return confirmed
  }
  function canStartWrite(kind: PendingWrite['kind']) {
    return authenticated.value && !accessBlocked.value && !!space.value?.canAsk && !busy.write && !busy.messages
      && (kind === 'question' ? !!sessionId.value : !busy.sessions)
  }
  const canAskQuestion = computed(() => canStartWrite('question') && !pending.value)
  const canCreateSession = computed(() => canStartWrite('session') && !pending.value)
  async function sendPending() {
    const intent = pending.value
    if (!intent || !canStartWrite(intent.kind)) return false
    invalidate('messages'); delete errors.messages
    messages.value = emptyPage()
    if (intent.kind === 'session') {
      return run('write', () => client.createSession(intent.kbId, intent.key), result => {
        invalidate('sessions'); delete errors.sessions
        sessionId.value = result.data.sessionId
        sessions.value.items = [result.data, ...sessions.value.items.filter(item => item.sessionId !== result.data.sessionId)]
        pending.value = null; question.value = ''; traceId.value = result.traceId
      })
    }
    return run('write', () => client.ask(intent.kbId, intent.sessionId, intent.question, intent.key), result => {
      invalidate('messages'); delete errors.messages
      messages.value = { items: [result.data], nextCursor: null }
      pending.value = null; question.value = ''; traceId.value = result.traceId
      notice.value = '本次检索记录已保存。可刷新历史查看全部记录。'
    })
  }
  async function createSession() {
    if (!canCreateSession.value) return false
    pending.value = { kind: 'session', key: crypto.randomUUID(), kbId: kbId.value, sessionId: '', question: '', retries: 0, historyChecked: false }
    return sendPending()
  }
  async function ask() {
    const normalized = question.value.trim()
    if (!normalized || codePoints(normalized) > 2000 || !canAskQuestion.value) return false
    pending.value = { kind: 'question', key: crypto.randomUUID(), kbId: kbId.value, sessionId: sessionId.value, question: normalized, retries: 0, historyChecked: false }
    notice.value = ''
    return sendPending()
  }
  async function checkPendingHistory() {
    const intent = pending.value
    if (!intent) return false
    const ok = intent.kind === 'question' ? await loadMessages() : await loadSessions()
    if (pending.value === intent && ok) intent.historyChecked = true
    return ok
  }
  function canRetryWrite(now: number) {
    const intent = pending.value
    const error = errors.write
    return !!intent && canStartWrite(intent.kind) && !!error && intent.retries < 1 && intent.historyChecked && now >= error.retryAt
      && ['UPSTREAM_TIMEOUT', 'NETWORK_ERROR', 'REQUEST_IN_PROGRESS', 'CAPACITY_LIMIT'].includes(error.code)
      && (error.code !== 'CAPACITY_LIMIT' || error.retryAt > 0)
  }
  async function retryWrite(sameRunConfirmed: boolean) {
    if (!sameRunConfirmed || !canRetryWrite(Date.now()) || !pending.value) return false
    pending.value.retries++; pending.value.historyChecked = false
    return sendPending()
  }
  function dismissPending() { pending.value = null; delete errors.write; notice.value = '已结束本次恢复。原请求可能已保存，请核查历史后再发起新的操作。' }
  function canRetryRead(channel: ReadChannel, now = Date.now()) {
    const error = errors[channel]
    return authenticated.value && !accessBlocked.value && !busy[channel] && !!error
      && !['UNAUTHENTICATED', 'FORBIDDEN', 'NOT_FOUND', 'BAD_REQUEST', 'PARAM_INVALID', 'UPSTREAM_UNAVAILABLE'].includes(error.code)
      && (readRetries[channel] ?? 0) < 1 && now >= error.retryAt
      && (!['messages', 'sessions'].includes(channel) || !busy.write)
      && (channel !== 'messages' || !!sessionId.value)
      && (error.code !== 'CAPACITY_LIMIT' || error.retryAt > 0)
  }
  async function retryRead(channel: ReadChannel) {
    if (!canRetryRead(channel)) return false
    readRetries[channel] = (readRetries[channel] ?? 0) + 1
    return ({ spaces: loadSpaces, detail: loadDetail, sessions: loadSessions, messages: loadMessages, settings: () => loadSettings(true) })[channel]()
  }
  return { authenticated, authError, accessBlocked, canAskQuestion, canCreateSession, epoch, kbId, sessionId, spaces, space, sessions, messages, settings, draftTopK, question,
    pending, settingsNeedsRead, notice, traceId, busy, errors, readRetries, dirtySettings,
    login, logout, context, loadSpaces, loadDetail, loadSessions, loadMessages, loadSettings, saveSettings,
    createSession, ask, checkPendingHistory, canRetryWrite, retryWrite, dismissPending, canRetryRead, retryRead }
})
