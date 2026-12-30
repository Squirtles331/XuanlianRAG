import { createClient } from '@/apis/knowledge'
import { ApiError } from '@/utils/http'
import { createRequestRunner } from './request'
import { emptyPage, type Channel, type ReadChannel, type WorkspaceState } from './state'
import { createWriteProtection } from './writeProtection'

const readChannels: ReadChannel[] = ['spaces', 'detail', 'sessions', 'messages', 'settings']

/** 身份、页面和 HTTP 请求共享同一生命周期。仅身份失效时释放尚无确认的写入保护。 */
export function createWorkspaceScope(state: WorkspaceState) {
  const {
    authenticated, authError, accessBlocked, epoch, kbId, sessionId,
    spaces, spacesLoaded, space, sessions, messages, messageBack, settings, draftTopK,
    settingsNeedsRead, settingsWriteFailed, question, pending, notice, traceId, busy, errors, readRetries,
  } = state
  const protection = createWriteProtection(state)
  const { run, invalidate } = createRequestRunner(state, handleFailure)
  const retryLedger = new Map<string, number>()
  const pagination = {
    cursor: null as string | null,
    failedCursor: null as string | null,
    failedMove: 'first' as 'first' | 'next' | 'previous',
    moreSpaces: false,
    moreSessions: false,
  }
  const client = createClient(
    error => { authError.value = error },
    undefined,
    () => { reset(true); authError.value = new ApiError('UNAUTHENTICATED') },
    handleDenied,
  )

  function revokeSettingsWrite() {
    draftTopK.value = ''
    settingsNeedsRead.value = true
    if (space.value) space.value = { ...space.value, canConfigure: false }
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
      if (method === 'POST' && requestKey) protection.deny(requestKey)
      if (method === 'PUT' && error.code === 'FORBIDDEN') revokeSettingsWrite()
      else blockAccess()
    }
    errors[channel] = error
  }

  function handleFailure(channel: Channel, error: ApiError, settingsWrite: boolean) {
    if (channel === 'write') protection.reject(error)
    if (['FORBIDDEN', 'NOT_FOUND'].includes(error.code)) {
      if (channel === 'settings' && settingsWrite && error.code === 'FORBIDDEN') revokeSettingsWrite()
      else blockAccess()
    }
    if (error.code === 'SPACE_UNAVAILABLE' && space.value) {
      space.value = { ...space.value, status: 'UNAVAILABLE', canAsk: false, canConfigure: false }
    }
  }

  function clearResources() {
    client.cancel()
    protection.cancelValidation()
    space.value = null
    spaces.value = emptyPage()
    spacesLoaded.value = false
    pagination.moreSpaces = false
    messages.value = emptyPage()
    sessions.value = emptyPage()
    settings.value = null
    draftTopK.value = ''
    sessionId.value = ''
    question.value = ''
    pending.value = null
    notice.value = ''
    traceId.value = ''
    pagination.cursor = null
    messageBack.value = []
  }

  function blockAccess() {
    accessBlocked.value = true
    clearResources()
    settingsNeedsRead.value = true
    for (const channel of readChannels) invalidate(channel)
    invalidate('write')
  }

  function reset(identity = false) {
    epoch.value++
    clearResources()
    kbId.value = ''
    settingsNeedsRead.value = false
    settingsWriteFailed.value = false
    accessBlocked.value = false
    pagination.failedCursor = null
    pagination.failedMove = 'first'
    pagination.moreSessions = false
    for (const key of Object.keys(busy) as Channel[]) delete busy[key]
    for (const key of Object.keys(errors) as Channel[]) delete errors[key]
    for (const key of Object.keys(readRetries) as Channel[]) delete readRetries[key]
    if (identity) {
      protection.clearIdentity()
      retryLedger.clear()
      authenticated.value = false
      authError.value = null
      client.clear()
    }
  }

  const retryScope = (channel: ReadChannel) => JSON.stringify([
    channel, channel === 'spaces' ? '' : kbId.value, channel === 'messages' ? sessionId.value : '',
  ])
  function context(kb = '', session = '') {
    reset()
    kbId.value = kb
    sessionId.value = session
    for (const channel of readChannels) readRetries[channel] = retryLedger.get(retryScope(channel)) ?? 0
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

  function logout() { reset(true) }

  return { state, protection, client, run, invalidate, pagination, retryLedger, retryScope, auth: { login, logout, context } }
}

export type WorkspaceScope = ReturnType<typeof createWorkspaceScope>
