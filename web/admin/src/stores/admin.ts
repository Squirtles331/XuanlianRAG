import { ref, shallowRef, computed } from 'vue'
import { defineStore } from 'pinia'
import { Message } from '@arco-design/web-vue'
import { ServiceError, systemRequest, type Change, type Snapshot } from '@/api/system'

export const useAdmin = defineStore('admin', () => {
  const snapshot = shallowRef<Snapshot | null>(null)
  const busy = ref(false)
  const stale = ref(false)
  const error = ref('')
  const generation = ref(0)
  const loggedIn = computed(() => snapshot.value !== null)
  // 受保护的视图只在认证成功时挂载。会话和一次性密钥不能进入可枚举的 Pinia 状态。
  const view = computed(() => snapshot.value as Snapshot)
  const needsRenewal = ref(false)
  let token = '', session = '', rotation = ''
  let owner: AbortController | undefined
  let issued: unknown

  function clear(reason = '') {
    owner?.abort()
    owner = undefined
    token = session = rotation = ''
    needsRenewal.value = false
    issued = undefined
    snapshot.value = null
    busy.value = stale.value = false
    error.value = reason
    generation.value++
  }

  async function send(path: string, method: Change | 'GET', body?: unknown, content = false) {
    if (owner || !token) return null
    const login = path === '/login'
    const rotating = path === '/refresh'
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
      const result = await systemRequest(path, method, body, { token, session, rotation }, controller.signal, revision)
      if (owner !== controller) return null
      if (content) return result.data
      const data = result.data
      if (writing && data?.signedOut && data.revision === Number(revision) + 1) {
        clear('设置已保存，当前会话已结束。请重新登录。')
        return null
      }
      if (!data?.settings || !Array.isArray(data.writable) || !Number.isSafeInteger(data.revision)
        || (writing && data.revision !== Number(revision) + 1) || ((login || rotating) && (!result.session || !result.rotation))) {
        throw new Error('无效的管理快照')
      }
      if (login || rotating) {
        session = result.session!
        rotation = result.rotation!
      }
      const { issued: secret, ...next } = data
      issued = secret
      if (stale.value || method === 'GET' || (rotating && snapshot.value?.revision !== next.revision)) generation.value++
      snapshot.value = next
      stale.value = false
      return true
    } catch (cause) {
      if (owner !== controller) return null
      const failure = cause instanceof ServiceError ? cause : null
      const message = failure?.message || '请求未完成，请检查服务并重新读取数据。'
      // 修改密码时，旧密码不匹配不代表当前会话失效。登录与真正的身份失效仍清空状态。
      const wrongPassword = path === '/password' && failure?.code === 'PASSWORD_INVALID'
      if (login || rotating || (failure?.status === 401 && !wrongPassword) || failure?.status === 403) {
        const expired = failure?.code === 'PASSWORD_EXPIRED' || (login && needsRenewal.value)
        clear(message)
        needsRenewal.value = expired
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

  async function login(input: string, fields: { password?: string; replacement?: string; captchaId?: string; captcha?: string } = {}) {
    if (loggedIn.value || busy.value || !input.trim()) return false
    token = input.trim()
    const ok = !!(await send('/login', 'POST', fields))
    if (ok) needsRenewal.value = false
    return ok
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
  async function upload<T>(path: string, method: Change, body?: unknown): Promise<T | null> {
    if (!/^\/uploads(?:\/[a-zA-Z0-9_-]+)?$/.test(path)) throw new Error('无效的分片上传路径')
    return send(path, method, body, true)
  }
  async function read<T>(path: string): Promise<T | null> { return send(path, 'GET', undefined, true) }
  function takeIssued<T>(): T | null {
    const secret = issued
    issued = undefined
    return (secret as T) ?? null
  }
  const canEdit = (key: string) => !!snapshot.value?.writable.includes(key)
  const canAction = (action: string) => !!snapshot.value?.actions?.includes(action)
  const rotateSession = () => write('/refresh', 'POST', {}, '会话已刷新')
  const refresh = async () => !!(await send('', 'GET'))
  return { view, busy, stale, error, loggedIn, generation, login, logout, write, read, upload, refresh, takeIssued, canEdit, canAction, rotateSession, needsRenewal }
})
