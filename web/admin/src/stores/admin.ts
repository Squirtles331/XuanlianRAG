import { ref, shallowRef, computed } from 'vue'
import { defineStore } from 'pinia'
import { Message } from '@arco-design/web-vue'
import { ServiceError, systemRequest, type Change, type LoginInput, type Snapshot } from '@/api/system'

export const useAdmin = defineStore('admin', () => {
  const snapshot = shallowRef<Snapshot | null>(null)
  const busy = ref(false)
  const stale = ref(false)
  const error = ref('')
  const passwordExpired = ref(false)
  const generation = ref(0)
  const loggedIn = computed(() => snapshot.value !== null)
  // 受保护的视图只在认证成功时挂载。会话和一次性密钥不能进入可枚举的 Pinia 状态。
  const view = computed(() => snapshot.value as Snapshot)
  let token = '', session = '', refreshToken = ''
  let owner: AbortController | undefined
  let issued: unknown

  function clear(reason = '') {
    owner?.abort()
    owner = undefined
    token = session = refreshToken = ''
    passwordExpired.value = false
    issued = undefined
    snapshot.value = null
    busy.value = stale.value = false
    error.value = reason
    generation.value++
  }

  async function send(path: string, method: Change | 'GET', body?: unknown, content = false) {
    const login = path === '/login'
    const rotating = path === '/refresh'
    if (owner || (!login && !session)) return null
    const writing = !login && !rotating && method !== 'GET' && !path.startsWith('/online/')
    if (method !== 'GET' && stale.value) return null
    const revision = writing ? snapshot.value?.revision : undefined
    const controller = new AbortController()
    owner = controller
    busy.value = true
    issued = undefined
    error.value = ''
    const timer = setTimeout(() => controller.abort(), 15000)
    try {
      const result = await systemRequest(path, method, body, { token, session, refresh: refreshToken }, controller.signal, revision)
      if (owner !== controller) return null
      if (content) return result.data
      const data = result.data
      if (writing && data?.signedOut && data.revision === Number(revision) + 1) {
        clear('设置已保存，当前会话已结束。请重新登录。')
        return null
      }
      if (!data?.settings || !Array.isArray(data.writable) || !Number.isSafeInteger(data.revision)
        || (writing && data.revision !== Number(revision) + 1) || ((login || rotating) && !result.session) || (rotating && !result.refresh)) {
        throw new Error('无效的管理快照')
      }
      if (login || rotating) {
        session = result.session!
        refreshToken = result.refresh || ''
        passwordExpired.value = false
      }
      const { issued: secret, ...next } = data
      issued = secret
      snapshot.value = next
      if (stale.value || method === 'GET') generation.value++
      stale.value = false
      return true
    } catch (cause) {
      if (owner !== controller) return null
      const failure = cause instanceof ServiceError ? cause : null
      const message = failure?.message || '请求未完成，请检查服务并重新读取数据。'
      if (login || rotating || failure?.status === 401 || failure?.status === 403) {
        clear(message)
        passwordExpired.value = login && failure?.code === 'PASSWORD_EXPIRED'
        return null
      }
      if (writing && (!failure || failure.uncertain || [412, 428].includes(failure.status))) stale.value = true
      error.value = message
      Message.error(stale.value ? message + ' 请关闭编辑框并重新读取。' : message)
      return null
    } finally {
      clearTimeout(timer)
      if (owner === controller) {
        owner = undefined
        busy.value = false
      }
    }
  }

  async function login(input: string | LoginInput) {
    if (loggedIn.value || busy.value) return false
    const attempt: LoginInput = typeof input === 'string' ? { token: input } : input
    // 列出允许的字段，避免在账号登录时沿用凭据，或将本机凭据写入 JSON。
    const body: Record<string, string> = {}
    token = ''
    if ('token' in attempt) {
      if (!attempt.token.trim()) return false
      token = attempt.token.trim()
    } else {
      if (!attempt.username.trim() || !attempt.password) return false
      body.username = attempt.username.trim()
      body.tenantId = attempt.tenantId.trim()
    }
    if (attempt.password) body.password = attempt.password
    if (attempt.replacement) body.replacement = attempt.replacement
    if (attempt.captchaId && attempt.captcha) {
      body.captchaId = attempt.captchaId
      body.captcha = attempt.captcha
    }
    return !!(await send('/login', 'POST', body))
  }
  async function rotateSession() {
    if (!refreshToken || busy.value || stale.value) return false
    return !!(await send('/refresh', 'POST', {}))
  }
  async function transfer<T>(path: string, method: Change, body?: unknown): Promise<T | null> {
    if (!/^\/uploads(?:\/[\w-]+)?$/.test(path)) throw new Error('无效的上传路径')
    return send(path, method, body, true)
  }
  async function logout() {
    const previous = { token, session }
    clear()
    if (!previous.session) return
    try {
      await systemRequest('/logout', 'DELETE', undefined, previous, AbortSignal.timeout(10000))
    } catch {
      if (!loggedIn.value) error.value = '已清空本机登录状态，未能确认服务端退出结果。'
    }
  }
  async function write(path: string, method: Change, body?: unknown, success = '操作成功') {
    const saved = await send(path, method, body)
    if (saved && success) Message.success(success)
    return !!saved
  }
  async function read<T>(path: string): Promise<T | null> { return send(path, 'GET', undefined, true) }
  function takeIssued<T>(): T | null {
    const secret = issued
    issued = undefined
    return (secret as T) ?? null
  }
  const canEdit = (key: string) => !!snapshot.value?.writable.includes(key)
  const refresh = async () => !!(await send('', 'GET'))
  return { view, busy, stale, error, passwordExpired, loggedIn, generation, login, logout, rotateSession,
    write, read, transfer, refresh, takeIssued, canEdit }
})
