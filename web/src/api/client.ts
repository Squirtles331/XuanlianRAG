import { isUuid, pageOf, validMessage, validSession, validSettings, validSpace } from './contracts'
import type { Result } from './contracts'

const ROOT = '/api/v1/kb/knowledge-spaces'
const messages: Record<string, string> = {
  BAD_REQUEST: '请求参数无效，请重新打开页面。', UNAUTHENTICATED: '凭据已失效，请重新认证。',
  FORBIDDEN: '当前账号无权执行此操作。', NOT_FOUND: '资源不存在或当前账号不可访问。',
  SPACE_UNAVAILABLE: '此知识库当前不可问，请返回列表选择可用库。',
  REVISION_CONFLICT: '设置已被其他操作更新。已保存值未被覆盖。',
  IDEMPOTENCY_CONFLICT: '该提交标识已用于其他内容，请先核查历史。', REQUEST_IN_PROGRESS: '原请求仍在处理中，请先查看历史。',
  PARAM_INVALID: '输入不符合要求，请检查字段。', CAPACITY_LIMIT: '本轮容量或并发已满，请按提示等待或联系开发操作者。',
  UPSTREAM_ERROR: '检索服务返回的数据不符合契约。', UPSTREAM_UNAVAILABLE: '检索服务暂不可用，请检查本机服务及授权配置。',
  UPSTREAM_TIMEOUT: '请求超时，写入结果尚未确认。', INTERNAL_ERROR: '请求未完成，请使用追踪 ID 排查。',
  NETWORK_ERROR: '连接未完成，写入结果尚未确认。', INVALID_RESPONSE: '响应不符合契约，未展示业务内容。',
}
export class ApiError extends Error {
  readonly code: string
  readonly traceId: string
  readonly retryAt: number
  readonly status: number
  readonly retryAfterState: 'absent' | 'valid' | 'invalid'
  constructor(code: string, traceId = '', retryAt = 0, status = 0, retryAfterState: 'absent' | 'valid' | 'invalid' = 'absent') {
    super(messages[code] ?? '请求未完成，请使用追踪 ID 排查。')
    this.name = 'ApiError'; this.code = code; this.traceId = traceId; this.retryAt = retryAt; this.status = status; this.retryAfterState = retryAfterState
  }
}
export const asApiError = (error: unknown) => error instanceof ApiError ? error : new ApiError('NETWORK_ERROR')
export const isAbort = (error: unknown) => error instanceof Error && error.name === 'AbortError'

/**
 * 目的：封装同源认证、8 秒超时与严格响应验证。
 * 约束：凭据仅存实例闭包；不记录原始错误/请求，不持久化、不自动重试。
 * 边界：401 仅在原身份仍有效时清理会话；取消及迟到结果绝不能影响新身份。
 */
export function createClient(onUnauthorized: (error: ApiError) => void, transport: typeof fetch = (...args) => fetch(...args), onInvalidated?: () => void, onDenied?: (error: ApiError, path: string, method: string, final: boolean, requestKey?: string) => void) {
  let credential = ''
  let generation = 0
  const requests = new Set<AbortController>()
  function cancel() { generation++; for (const request of requests) request.abort(); requests.clear() }
  function authenticate(value: string) { cancel(); credential = value }
  function clear() { authenticate('') }
  async function request<T>(path: string, guard: (value: unknown) => value is T, method = 'GET', body?: object, key?: string): Promise<Result<T>> {
    const epoch = generation
    if (!credential) throw new ApiError('UNAUTHENTICATED')
    const controller = new AbortController()
    requests.add(controller)
    let timedOut = false
    const timer = setTimeout(() => { timedOut = true; controller.abort() }, 8000)
    const assertCurrent = () => { if (epoch !== generation) throw new DOMException('已取消', 'AbortError') }
    try {
      const headers: Record<string, string> = { Authorization: `Bearer ${credential}`, Accept: 'application/json' }
      if (body) headers['Content-Type'] = 'application/json'
      if (key) headers['Idempotency-Key'] = key
      const response = await transport(path, { method, headers, body: body ? JSON.stringify(body) : undefined,
        signal: controller.signal, cache: 'no-store', credentials: 'omit', redirect: 'error', mode: 'same-origin' })
      assertCurrent()
      if (response.status === 401) {
        if (onInvalidated) { clear(); onInvalidated() }
        const deniedGeneration = generation
        let safeTrace = ''
        try {
          const denied: unknown = await response.json()
          if (denied !== null && typeof denied === 'object' && 'code' in denied && denied.code === 'UNAUTHENTICATED'
            && 'data' in denied && denied.data === null && 'message' in denied && typeof denied.message === 'string'
            && 'traceId' in denied && isUuid(denied.traceId)) safeTrace = denied.traceId
        } catch {
          // 非 JSON 或读取超时的 401 仍须失效；只保留本地提示，不回显原始响应。
          safeTrace = ''
        }
        if (deniedGeneration !== generation) throw new DOMException('已取消', 'AbortError')
        const error = new ApiError('UNAUTHENTICATED', safeTrace)
        if (!onInvalidated) clear()
        onUnauthorized(error); throw error
      }
      if (response.status === 403 || response.status === 404) {
        const code = response.status === 403 ? 'FORBIDDEN' : 'NOT_FOUND'
        onDenied?.(new ApiError(code), path, method, false, key)
        const deniedGeneration = generation
        let safeTrace = ''
        try {
          const denied: unknown = await response.json()
          if (denied !== null && typeof denied === 'object' && 'traceId' in denied && isUuid(denied.traceId)) safeTrace = denied.traceId
        } catch { safeTrace = '' }
        if (deniedGeneration !== generation) throw new DOMException('已取消', 'AbortError')
        const error = new ApiError(code, safeTrace)
        onDenied?.(error, path, method, true, key)
        throw error
      }
      const payload: unknown = await response.json()
      assertCurrent()
      if (timedOut) throw new ApiError('UPSTREAM_TIMEOUT')
      if (payload === null || typeof payload !== 'object' || !('traceId' in payload) || !isUuid(payload.traceId)
        || !('code' in payload) || !('data' in payload)) throw new ApiError('INVALID_RESPONSE')
      if (!response.ok) {
        const seconds = response.headers.get('Retry-After')
        const delay = seconds && /^\d+$/.test(seconds) ? Number(seconds) * 1000 : NaN
        const deadline = Date.now() + delay
        const retryAt = Number.isSafeInteger(delay) && delay >= 0 && Number.isSafeInteger(deadline) ? deadline : 0
        if (payload.data !== null || typeof payload.code !== 'string' || !('message' in payload) || typeof payload.message !== 'string') throw new ApiError('INVALID_RESPONSE', payload.traceId)
        if ((response.status === 429 && payload.code !== 'CAPACITY_LIMIT') || (payload.code === 'CAPACITY_LIMIT' && response.status !== 429)
          || (response.status === 422 && payload.code !== 'PARAM_INVALID')) throw new ApiError('INVALID_RESPONSE', payload.traceId)
        throw new ApiError(payload.code, payload.traceId, retryAt, response.status, seconds === null ? 'absent' : retryAt > 0 ? 'valid' : 'invalid')
      }
      if (response.status !== (method === 'POST' ? 201 : 200) || payload.code !== 'OK' || !('message' in payload)
        || payload.message !== 'success' || !guard(payload.data)) throw new ApiError('INVALID_RESPONSE', payload.traceId)
      return { data: payload.data, traceId: payload.traceId }
    } catch (error) {
      if (error instanceof ApiError && ['UNAUTHENTICATED', 'FORBIDDEN', 'NOT_FOUND'].includes(error.code)) throw error
      assertCurrent()
      if (timedOut) throw new ApiError('UPSTREAM_TIMEOUT')
      if (error instanceof ApiError || isAbort(error)) throw error
      throw new ApiError('NETWORK_ERROR')
    } finally { clearTimeout(timer); requests.delete(controller) }
  }
  function id(value: string) { if (!isUuid(value)) throw new ApiError('BAD_REQUEST'); return value }
  const spacePath = (kb: string) => `${ROOT}/${id(kb)}`
  const sessionPath = (kb: string, session: string) => `${spacePath(kb)}/sessions/${id(session)}/messages`
  const page = (cursor?: string | null) => `?limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`
  return {
    authenticate, clear, cancel,
    spaces: (cursor?: string | null) => request(ROOT + page(cursor), pageOf(validSpace)),
    space: (kb: string) => request(spacePath(kb), (v): v is import('./contracts').Space => validSpace(v) && v.kbId === kb),
    sessions: (kb: string, cursor?: string | null) => request(`${spacePath(kb)}/sessions${page(cursor)}`, pageOf(v => validSession(v, kb))),
    createSession: (kb: string, key: string) => request(`${spacePath(kb)}/sessions`, v => validSession(v, kb), 'POST', {}, id(key)),
    messages: (kb: string, session: string, cursor?: string | null) => request(sessionPath(kb, session) + page(cursor), pageOf(v => validMessage(v, kb, session))),
    ask: (kb: string, session: string, question: string, key: string) => request(sessionPath(kb, session), v => validMessage(v, kb, session), 'POST', { question }, id(key)),
    settings: (kb: string) => request(`${spacePath(kb)}/retrieval-settings`, v => validSettings(v, kb)),
    saveSettings: (kb: string, topK: number, expectedRevision: number) => request(`${spacePath(kb)}/retrieval-settings`, v => validSettings(v, kb), 'PUT', { topK, expectedRevision }),
  }
}
