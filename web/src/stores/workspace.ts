import { computed, onScopeDispose, reactive, ref } from 'vue'
import { defineStore } from 'pinia'
import { createWriteFingerprint } from './writeFingerprint'
import { ApiError, asApiError, createClient, isAbort } from '../api/client'
import { codePoints, parseTopK } from '../api/contracts'
import type { Message, Page, Session, Settings, Space } from '../api/contracts'

type BlockedWriteState = 'unknown' | 'capacity' | 'in-progress' | 'invalid' | 'temporary-protected'
type Channel = 'auth' | 'spaces' | 'detail' | 'sessions' | 'messages' | 'write' | 'settings'
export type ReadChannel = Exclude<Channel, 'auth' | 'write'>
export interface PendingWrite { kind: 'session' | 'question'; key: string; kbId: string; sessionId: string; question: string; retries: number; historyChecked: boolean; notSubmittedConfirmed: boolean }
const unique = <T>(items: T[], key: (item: T) => string) => [...new Map(items.map(item => [key(item), item])).values()]
const emptyPage = <T>(): Page<T> => ({ items: [], nextCursor: null })

/**
 * 目的：协调页面作用域、真实服务端数据和有限手动恢复。
 * 约束：凭据留在 client 闭包；任何身份/库/会话切换都取消请求并清空旧视图。
 * 边界：只有响应完整校验且代次匹配才发布状态；失败不制造历史或保存成功。
 */
export const useWorkspace = defineStore('workspace', () => {
  const authenticated = ref(false)
  const spacesLoaded = ref(false)
  /**
   * 目的：以请求范围保留未知写入保护，不留问题原文或可重放正文。
   * 约束：仅保存库/会话/操作、本次幂等键及保护原因；同范围未知时保守禁止新写。
   * 边界：读拒绝和切页不能解锁；只有该笔写的明确拒绝/成功或身份清理可解除。
   */
  const unresolved = reactive(new Map<string, { key: string; reason: BlockedWriteState }>())
  const temporaryRefusals = reactive(new Map<string, { until: number; fingerprints: Set<string> }>())
  const fingerprint = createWriteFingerprint()
  const pendingWriteState = ref<BlockedWriteState | 'temporary' | 'rejected'>('unknown')
  const validatingWrite = ref(false)
  let validationSequence = 0
  const cooldownClock = ref(Date.now())
  let cooldownTimer: ReturnType<typeof setTimeout> | undefined
  function clearCooldownTimer() { if (cooldownTimer !== undefined) clearTimeout(cooldownTimer); cooldownTimer = undefined }
  function scheduleCooldown() {
    clearCooldownTimer(); cooldownClock.value = Date.now()
    const future = [...temporaryRefusals.values()].map(item => item.until).filter(time => time > Date.now())
    if (future.length) cooldownTimer = setTimeout(scheduleCooldown, Math.min(Math.max(1, Math.min(...future) - Date.now()), 2147483647))
  }
  onScopeDispose(() => { clearCooldownTimer(); fingerprint.clear(); temporaryRefusals.clear() })
  const retryLedger = new Map<string, number>()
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
  /**
   * 目的：在没有独立证据时关闭实际重放。
   * 约束：冻结契约无证明接口，内部状态不对外暴露且没有置真路径。
   * 边界：历史、操作者声明和直接修改 pending 均不能授予重发。
   */
  const independentlyVerified = ref(false)
  const settingsNeedsRead = ref(false)
  const settingsWriteFailed = ref(false)
  const messageCursor = ref<string | null>(null)
  const messageBack = ref<(string | null)[]>([])
  let failedMessageCursor: string | null = null
  let failedMessageMove: 'first' | 'next' | 'previous' = 'first'
  const failedMore = { spaces: false, sessions: false }
  const notice = ref('')
  const traceId = ref('')
  const busy = reactive<Partial<Record<Channel, boolean>>>({})
  const errors = reactive<Partial<Record<Channel, ApiError>>>({})
  const readRetries = reactive<Partial<Record<Channel, number>>>({})
  const sequences: Partial<Record<Channel, number>> = {}
  const client = createClient(error => { authError.value = error }, undefined, () => { reset(true); authError.value = new ApiError('UNAUTHENTICATED') }, handleDenied)

  /**
   * 目的：同一页面内也按请求顺序提交列表结果，防止旧历史遮盖新写入。
   * 约束：读写互斥是第一层保护；独立序号使已失效响应及 finally 无权改状态。
   * 边界：权限失效统一撤销未决请求，只有重新进入并核验资源才能恢复操作。
   */
  function invalidate(channel: Channel) {
    sequences[channel] = (sequences[channel] ?? 0) + 1
    busy[channel] = false
  }
  /**
   * 目的：HTTP 拒绝即失效，错误正文只用于后补合法追踪号。
   * 约束：client 已核验代次，旧身份/旧资源响应不会进入此回调。
   * 边界：PUT403只撤配置写权，其余拒绝清资源与未知写入原文；无正文也生效。
   */
  function handleDenied(error: ApiError, path: string, method: string, final: boolean, requestKey?: string) {
    const resource = path.split('?')[0] ?? ''
    const channel: Channel = method === 'POST' ? 'write' : resource.endsWith('/retrieval-settings') ? 'settings'
      : resource.endsWith('/messages') ? 'messages' : resource.endsWith('/sessions') ? 'sessions'
        : resource.endsWith('/knowledge-spaces') ? 'spaces' : 'detail'
    if (!final) {
      // 只有当前被拒 POST 的幂等键能释放其自身范围；GET/PUT 不证明其他 POST 未提交。
      if (method === 'POST' && requestKey) {
        for (const [scope, entry] of unresolved) { if (entry.key === requestKey) unresolved.delete(scope) }
      }
      if (method === 'PUT' && error.code === 'FORBIDDEN') {
        draftTopK.value = ''; settingsNeedsRead.value = true
        if (space.value) space.value = { ...space.value, canConfigure: false }
      } else blockAccess()
    }
    errors[channel] = error
  }
  function blockAccess() {
    client.cancel(); validationSequence++; validatingWrite.value = false; pendingWriteState.value = 'unknown'; accessBlocked.value = true; traceId.value = ''
    spaces.value = emptyPage(); spacesLoaded.value = false; failedMore.spaces = false
    for (const channel of ['spaces', 'detail', 'sessions', 'messages', 'write', 'settings'] as Channel[]) invalidate(channel)
    messages.value = emptyPage(); sessions.value = emptyPage(); settings.value = null; draftTopK.value = ''
    sessionId.value = ''; question.value = ''; pending.value = null; notice.value = ''; settingsNeedsRead.value = true
    space.value = null
    messageCursor.value = null; messageBack.value = []
  }

  function reset(identity = false) {
    epoch.value++; client.cancel(); validationSequence++; validatingWrite.value = false; pendingWriteState.value = 'unknown'
    kbId.value = ''; sessionId.value = ''; space.value = null
    spaces.value = emptyPage(); spacesLoaded.value = false; sessions.value = emptyPage(); messages.value = emptyPage()
    settings.value = null; draftTopK.value = ''; question.value = ''; pending.value = null
    notice.value = ''; traceId.value = ''; settingsNeedsRead.value = false; settingsWriteFailed.value = false; accessBlocked.value = false
    messageCursor.value = null; messageBack.value = []; failedMessageCursor = null; failedMessageMove = 'first'
    failedMore.spaces = false; failedMore.sessions = false
    for (const key of Object.keys(busy) as Channel[]) delete busy[key]
    for (const key of Object.keys(errors) as Channel[]) delete errors[key]
    for (const key of Object.keys(readRetries) as Channel[]) delete readRetries[key]
    if (identity) { temporaryRefusals.clear(); clearCooldownTimer(); fingerprint.clear(); unresolved.clear(); retryLedger.clear(); authenticated.value = false; authError.value = null; client.clear() }
  }
  function logout() { reset(true) }
  const retryScope = (channel: ReadChannel) => JSON.stringify([channel, channel === 'spaces' ? '' : kbId.value, channel === 'messages' ? sessionId.value : ''])
  function context(kb = '', session = '') {
    reset(); kbId.value = kb; sessionId.value = session
    for (const channel of ['spaces', 'detail', 'sessions', 'messages', 'settings'] as ReadChannel[]) readRetries[channel] = retryLedger.get(retryScope(channel)) ?? 0
  }
  async function run<T>(channel: Channel, action: () => Promise<T>, apply: (value: T) => void, settingsWrite = false): Promise<boolean> {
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
        const writeError = errors[channel]
        const definiteRejection = (writeError.code === 'BAD_REQUEST' && [0, 400].includes(writeError.status))
          || (writeError.code === 'PARAM_INVALID' && writeError.status === 422)
          || (writeError.code === 'SPACE_UNAVAILABLE' && writeError.status === 409)
        if (channel === 'write' && pending.value) {
          if (definiteRejection) { releaseIntent(pending.value); pendingWriteState.value = 'rejected' }
          else if (pendingWriteState.value !== 'temporary') {
            const reason: BlockedWriteState = writeError.code === 'CAPACITY_LIMIT' && writeError.status === 429
              ? writeError.retryAfterState === 'absent' ? 'capacity' : writeError.retryAfterState === 'valid' ? 'temporary-protected' : 'invalid'
              : writeError.code === 'REQUEST_IN_PROGRESS' && writeError.status === 409 ? 'in-progress'
                : ['INVALID_RESPONSE', 'CAPACITY_LIMIT', 'PARAM_INVALID', 'BAD_REQUEST', 'SPACE_UNAVAILABLE', 'REQUEST_IN_PROGRESS'].includes(writeError.code) ? 'invalid' : 'unknown'
            const scope = intentId(pending.value.kind, pending.value.kbId, pending.value.sessionId)
            if (unresolved.get(scope)?.key === pending.value.key) unresolved.set(scope, { key: pending.value.key, reason })
            pendingWriteState.value = reason
          }
        }
        if (['FORBIDDEN', 'NOT_FOUND'].includes(errors[channel].code)) {
          if (channel === 'settings' && settingsWrite && errors[channel].code === 'FORBIDDEN') {
            draftTopK.value = ''; settingsNeedsRead.value = true
            if (space.value) space.value = { ...space.value, canConfigure: false }
          } else {
            blockAccess()
            if (channel === 'detail' || channel === 'settings') space.value = null
            if (channel === 'spaces') spaces.value = emptyPage()
          }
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
      spaces.value = result.data; spacesLoaded.value = true; authenticated.value = true; traceId.value = result.traceId
    })
    if (!ok && started === epoch.value) client.clear()
    return ok
  }
  async function loadSpaces(more = false) {
    if (accessBlocked.value || busy.spaces || (more && (errors.spaces || !spaces.value.nextCursor))) return false
    failedMore.spaces = more
    const cursor = more ? spaces.value.nextCursor : null
    if (!more) spaces.value = emptyPage()
    return run('spaces', () => client.spaces(cursor), result => {
      spacesLoaded.value = true
      spaces.value = { ...result.data, items: unique(more ? [...spaces.value.items, ...result.data.items] : result.data.items, item => item.kbId) }
      traceId.value = result.traceId
    })
  }
  async function loadDetail() {
    if (accessBlocked.value || busy.detail) return false
    space.value = null
    return run('detail', () => client.space(kbId.value), result => { space.value = result.data; traceId.value = result.traceId })
  }
  async function loadSessions(more = false) {
    if (accessBlocked.value || busy.write || busy.sessions || (more && (errors.sessions || !sessions.value.nextCursor))) return false
    failedMore.sessions = more
    const cursor = more ? sessions.value.nextCursor : null
    if (!more) sessions.value = emptyPage()
    return run('sessions', () => client.sessions(kbId.value, cursor), result => {
      sessions.value = { ...result.data, items: unique(more ? [...sessions.value.items, ...result.data.items] : result.data.items, item => item.sessionId) }
      if (pending.value?.kind === 'session') pending.value.historyChecked = true
      traceId.value = result.traceId
    })
  }
  /**
   * 目的：分页每次仅发布当前服务端重新授权的消息页，撤权后不拼接旧来源。
   * 约束：只缓存不透明前页游标；旧正文在新请求发出前清除，失败不回填。
   * 边界：前后页、刷新、未知写入核查共用一次读取重试预算。
   */
  async function loadMessagePage(cursor: string | null, move: 'first' | 'next' | 'previous') {
    if (accessBlocked.value || !sessionId.value || busy.write || busy.messages) return false
    const previousCursor = messageCursor.value
    failedMessageCursor = cursor; failedMessageMove = move
    messages.value = emptyPage()
    return run('messages', () => client.messages(kbId.value, sessionId.value, cursor), result => {
      messages.value = { ...result.data, items: unique(result.data.items, item => item.messageId) }
      if (move === 'first') messageBack.value = []
      else if (move === 'next') messageBack.value.push(previousCursor)
      else messageBack.value.pop()
      messageCursor.value = cursor; traceId.value = result.traceId
    })
  }
  async function loadMessages(more = false) {
    if (more && (errors.messages || !messages.value.nextCursor)) return false
    return loadMessagePage(more ? messages.value.nextCursor : null, more ? 'next' : 'first')
  }
  async function previousMessages() {
    if (errors.messages || !messageBack.value.length) return false
    return loadMessagePage(messageBack.value[messageBack.value.length - 1] ?? null, 'previous')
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
    if (accessBlocked.value || topK === null || !settings.value || !space.value?.canConfigure || space.value.status !== 'AVAILABLE' || settingsNeedsRead.value || !dirtySettings.value || busy.settings) return false
    const started = epoch.value
    const previous = settings.value
    notice.value = ''; settingsWriteFailed.value = false
    let receipt: Settings | null = null
    const ok = await run('settings', () => client.saveSettings(kbId.value, topK, previous.revision), result => {
      receipt = result.data; traceId.value = result.traceId
    }, true)
    if (started !== epoch.value) return false
    if (!ok) {
      settingsWriteFailed.value = true
      settingsNeedsRead.value = true
      if (errors.settings?.code === 'REVISION_CONFLICT') notice.value = '草稿已保留，请先重新读取当前值，再比较并决定是否保存。'
      else notice.value = '保存结果待确认，请先重新读取；不会自动重复写入。'
      return false
    }
    settingsNeedsRead.value = true
    const confirmed = await loadSettings(true)
    if (started !== epoch.value) return false
    const saved = receipt as Settings | null
    const matches = confirmed && saved?.topK === topK && saved.revision === previous.revision + 1
      && settings.value?.topK === saved.topK && settings.value.revision === saved.revision
    if (matches) {
      draftTopK.value = String(topK)
      notice.value = '已保存并回读确认；后续该知识库检索将读取此设置。'
    } else notice.value = confirmed ? '保存后设置又发生变化。已展示当前服务端值，请比较草稿。' : '保存已返回，但回读失败；生效值待确认，请重新读取。'
    return !!matches
  }
  function canStartWrite(kind: PendingWrite['kind']) {
    return authenticated.value && !accessBlocked.value && !!space.value?.canAsk && space.value.status === 'AVAILABLE' && !busy.write && !busy.messages && !validatingWrite.value
      && (kind === 'question' ? !!sessionId.value : !busy.sessions)
  }
  const intentId = (kind: PendingWrite['kind'], kb: string, session: string) => JSON.stringify([kind, kb, session])
  function releaseIntent(intent: PendingWrite) {
    const scope = intentId(intent.kind, intent.kbId, intent.sessionId)
    if (unresolved.get(scope)?.key === intent.key) unresolved.delete(scope)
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
    if (!(error instanceof ApiError) || error.status !== 429 || error.code !== 'CAPACITY_LIMIT' || !error.retryAt || intent.kind !== 'question') return
    const scope = intentId(intent.kind, intent.kbId, intent.sessionId)
    const signature = await fingerprint.sign(scope, intent.question)
    if (!signature || started !== epoch.value || accessBlocked.value || pending.value?.key !== intent.key || unresolved.get(scope)?.key !== intent.key) return
    const earlier = temporaryRefusals.get(scope)
    const fingerprints = new Set(earlier?.fingerprints ?? [])
    fingerprints.add(signature)
    temporaryRefusals.set(scope, { until: Math.max(earlier?.until ?? 0, error.retryAt), fingerprints })
    releaseIntent(intent); intent.question = ''; question.value = ''; pendingWriteState.value = 'temporary'; scheduleCooldown()
  }
  async function sendPending() {
    const intent = pending.value
    if (!intent || !canStartWrite(intent.kind)) return false
    invalidate('messages'); delete errors.messages
    const needsHistory = intent.kind === 'question' && messages.value.items.length > 0
    const started = epoch.value
    messages.value = emptyPage()
    unresolved.set(intentId(intent.kind, intent.kbId, intent.sessionId), { key: intent.key, reason: 'unknown' })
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
      messageCursor.value = null; messageBack.value = []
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
  async function createSession() {
    if (!canCreateSession.value) return false
    pendingWriteState.value = 'unknown'
    pending.value = { kind: 'session', key: crypto.randomUUID(), kbId: kbId.value, sessionId: '', question: '', retries: 0, historyChecked: false, notSubmittedConfirmed: false }
    return sendPending()
  }
  async function ask() {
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
    pendingWriteState.value = 'unknown'
    pending.value = { kind: 'question', key: crypto.randomUUID(), kbId: kbId.value, sessionId: sessionId.value, question: normalized, retries: 0, historyChecked: false, notSubmittedConfirmed: false }
    notice.value = ''
    return sendPending()
  }
  async function checkPendingHistory() {
    const intent = pending.value
    if (!intent) return false
    const channel = intent.kind === 'question' ? 'messages' : 'sessions'
    const ok = errors[channel] ? await retryRead(channel) : intent.kind === 'question' ? await loadMessages() : await loadSessions()
    if (pending.value === intent && ok) { intent.historyChecked = true; notice.value = '已读取历史；记录或空页均不能独自确认原请求是否提交。未获独立核实前保持待确认。' }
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
    return !!intent && intent.kbId === kbId.value && (intent.kind === 'session' || intent.sessionId === sessionId.value) && canStartWrite(intent.kind) && !!error && intent.retries < 1 && intent.historyChecked && intent.notSubmittedConfirmed && independentlyVerified.value && now >= error.retryAt
      && ['UPSTREAM_TIMEOUT', 'NETWORK_ERROR', 'REQUEST_IN_PROGRESS', 'CAPACITY_LIMIT'].includes(error.code)
      && (error.code !== 'CAPACITY_LIMIT' || error.retryAt > 0)
  }
  async function retryWrite(sameRunConfirmed: boolean) {
    if (!sameRunConfirmed || !canRetryWrite(Date.now()) || !pending.value) return false
    pending.value.retries++; pending.value.historyChecked = false; pending.value.notSubmittedConfirmed = false
    return sendPending()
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
  function canRetryRead(channel: ReadChannel, now = Date.now()) {
    const error = errors[channel]
    return authenticated.value && !accessBlocked.value && !busy[channel] && !!error
      && !['UNAUTHENTICATED', 'FORBIDDEN', 'NOT_FOUND', 'BAD_REQUEST', 'PARAM_INVALID'].includes(error.code)
      && (readRetries[channel] ?? 0) < 1 && now >= error.retryAt
      && (!['messages', 'sessions'].includes(channel) || !busy.write)
      && (channel !== 'messages' || !!sessionId.value)
      && (error.code !== 'CAPACITY_LIMIT' || error.retryAt > 0)
  }
  async function retryRead(channel: ReadChannel) {
    if (!canRetryRead(channel)) return false
    readRetries[channel] = (readRetries[channel] ?? 0) + 1
    retryLedger.set(retryScope(channel), readRetries[channel]!)
    delete errors[channel]
    return ({ spaces: () => loadSpaces(failedMore.spaces), detail: loadDetail, sessions: () => loadSessions(failedMore.sessions), messages: () => loadMessagePage(failedMessageCursor, failedMessageMove), settings: () => loadSettings(true) })[channel]()
  }
  return { authenticated, spacesLoaded, authError, accessBlocked, canAskQuestion, canCreateSession, epoch, kbId, sessionId, spaces, space, sessions, messages, settings, draftTopK, question,
    pending, pendingWriteState, writePauseMessage, questionWaiting, validatingWrite, questionWriteUnresolved, sessionWriteUnresolved, settingsNeedsRead, settingsWriteFailed, messageBack, notice, traceId, busy, errors, readRetries, dirtySettings,
    login, logout, context, loadSpaces, loadDetail, loadSessions, loadMessages, previousMessages, loadSettings, saveSettings,
    createSession, ask, checkPendingHistory, confirmPendingNotSubmitted, canRetryWrite, retryWrite, dismissPending, canRetryRead, retryRead }
})
