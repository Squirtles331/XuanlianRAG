import type { FileView, StorageSettings, Notice as Announcement } from '@/views/content/model'
import type { Application, Job, Batch } from '@/views/dev/operations'
import type { Plan } from '@/views/dev/plans'
import type { Directory, Entry } from '@/views/org/model'

export type Change = 'POST' | 'PUT' | 'DELETE'
export interface Menu extends Entry { parentId: string; target: string; sort: number }
export interface Notice { id: string; title: string; content: string; read: boolean; popup: boolean; pinned: boolean; publishAt: string }
export interface EventLog { http?: {status:number; json:boolean; versioned:boolean; noStore:boolean; nosniff:boolean}; actor: string; decision: string; method: string; resource: string; elapsedMs: number; time: string; traceId: string }
export interface Online { client?: string; actor: string; publicId: string; loginAt: string; lastActiveAt: string; expiresAt: string; current: boolean }
export interface Snapshot extends Directory {
  admin: boolean
  account: {
    username: string; configured: boolean; expiresAt: string; minLength: number; history: number
    policy: { minLength: number; validityDays: number; history: number; maxFailures: number; lockSeconds: number; captcha: boolean } | null
  }
  usernames: Record<string, string>
  images: { avatar: string; logo: string; favicon: string }
  roleAccess: Record<string, { scope: string; departments: string[]; actions: string[] }>
  actions: string[]
  tenant?: { id: string; name: string; planName: string; members?: number; maxUsers?: number } | null
  tenancy: import('@/views/tenant').Tenancy | null
  clients: import('@/views/tenant').ClientPolicy[] | null
  objectStore: import('@/views/tenant').ObjectStore | null
  channels: { sms?: import('@/views/channels').SmsConfig[]; mail?: import('@/views/channels').MailConfig[] } | null
  smsLogs: { rows: import('@/views/channels').SmsEntry[] } | null
  revision: number
  displayName: string
  writable: string[]
  menus: Menu[]
  profile: { nickname: string; avatar: string; phone: string; email: string }
  settings: { title: string; copyright: string; pageSize: number }
  branding: { logo: string; theme: string }
  notices: { inbox: Notice[]; unread: number; notices: Announcement[] } | null
  department: string
  grantedRoles: string[]
  files: FileView | null
  storage: StorageSettings | null
  applications: { items: Application[] } | null
  tasks: { jobs: Job[]; logs: Batch[] } | null
  monitor: { logs: EventLog[]; sessions: Online[] }
  security: Record<string, number>
  generator: { plans: Plan[] } | null
}

export class ServiceError extends Error {
  constructor(message: string, readonly status: number, readonly uncertain = false, readonly code = '') {
    super(message)
  }
}

export type Challenge = { enabled: boolean; id: string; png: string }
export type LoginInput = {
  captcha?: string
  captchaId?: string
  replacement?: string
} & ({ token: string; password?: string } | { tenantId: string; username: string; password: string })

// 登录前读取验证码时，不能带上一次会话或本机登记凭据。
export async function loginChallenge(signal: AbortSignal): Promise<Challenge> {
  const { data } = await systemRequest('/captcha', 'GET', undefined, { token: '', session: '' }, signal)
  if (data?.enabled === false) return { enabled: false, id: '', png: '' }
  if (data?.enabled !== true || typeof data.id !== 'string' || !data.id ||
      typeof data.png !== 'string' || !/^[a-zA-Z0-9+/]+={0,2}$/.test(data.png)) {
    throw new Error('无法读取图形验证码')
  }
  return { enabled: true, id: data.id, png: data.png }
}

export async function systemRequest(path: string, method: Change | 'GET', body: unknown,
  auth: { token: string; session: string; refresh?: string }, signal: AbortSignal, revision?: number) {
  if ((path && !/^\/[a-zA-Z0-9_/-]+$/.test(path)) || path.includes('//')) throw new Error('无效的管理路径')
  const headers: Record<string, string> = {}
  if (path !== '/captcha') {
    if (auth.token) headers.Authorization = 'Bearer ' + auth.token
    if (path === '/refresh') {
      if (!auth.refresh) throw new Error('缺少刷新令牌')
      headers['X-System-Refresh'] = auth.refresh
    } else if (path !== '/login') {
      if (!auth.session) throw new Error('缺少管理会话')
      headers['X-System-Session'] = auth.session
    }
  }
  if (revision !== undefined) headers['If-Match'] = '"' + revision + '"'
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const response = await fetch('/api/v1/system' + path, {
    method, signal, headers, mode: 'same-origin', credentials: 'omit', redirect: 'error', cache: 'no-store',
    body: typeof body === 'string' ? body : JSON.stringify(body),
  })
  const result = await response.json().catch(() => null)
  if (!response.ok || result?.code !== 'OK') {
    throw new ServiceError(result?.message || '操作未完成，请检查服务状态。', response.status,
      !result?.code || response.status >= 500, result?.code)
  }
  return { data: result.data, session: response.headers.get('X-System-Session'), refresh: response.headers.get('X-System-Refresh') }
}
