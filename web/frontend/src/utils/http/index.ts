import type { Result } from '@/types/common'
import { isUuid } from '@/utils/validation'
import { ApiError, isAbort } from './error'

export { ApiError, asApiError, isAbort } from './error'
export type HttpRequest = ReturnType<typeof createHttpClient>['request']

/**
 * 目的：封装同源认证、8 秒超时与严格响应验证。
 * 约束：凭据仅存实例闭包；不记录原始错误/请求，不持久化、不自动重试。
 * 边界：401 仅在原身份仍有效时清理会话；取消及迟到结果绝不能影响新身份。
 */
export function createHttpClient(
  onUnauthorized: (error: ApiError) => void,
  transport: typeof fetch = (...args) => fetch(...args),
  onInvalidated?: () => void,
  onDenied?: (error: ApiError, path: string, method: string, final: boolean, requestKey?: string) => void,
) {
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
  return { authenticate, clear, cancel, request }
}
