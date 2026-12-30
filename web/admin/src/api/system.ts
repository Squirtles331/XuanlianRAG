import type { FileView, StorageSettings, Notice as Announcement } from '@/views/content/model'
import type { Application, Job, Batch } from '@/views/dev/operations'
import type { Plan } from '@/views/dev/plans'
import type { Directory, Entry } from '@/views/org/model'

import type { TenancyView } from '@/views/tenancy/model'
import type { ChannelsView, SmsLogState } from '@/views/channels/model'
import type { ClientPolicy } from '@/views/insights/model'
import type { ObjectStoreProfile } from '@/views/content/objectStore'
import type { AccountView, RoleRule } from '@/views/access/model'

export type Change = 'POST' | 'PUT' | 'DELETE'
export interface Menu extends Entry { parentId: string; target: string; sort: number }
export interface Notice { id: string; title: string; content: string; read: boolean; popup: boolean; pinned: boolean; publishAt: string }
export interface EventLog { http?: {status:number; json:boolean; versioned:boolean; noStore:boolean; nosniff:boolean}; actor: string; decision: string; method: string; resource: string; elapsedMs: number; time: string; traceId: string }
export interface Online { client: string; actor: string; publicId: string; loginAt: string; lastActiveAt: string; expiresAt: string; current: boolean }
export interface Snapshot extends Directory {
  admin: boolean
  tenant?: { id: string; name: string; planName: string; members: number; maxUsers: number; features: string[]; expiresAt: string } | null
  tenancy: TenancyView | null
  channels: ChannelsView | null
  clients: ClientPolicy[] | null
  smsLogs: SmsLogState | null
  images: Record<'avatar' | 'logo' | 'favicon', string>
  objectStore: ObjectStoreProfile | null
  account: AccountView
  roleAccess: Record<string, RoleRule>
  actions: string[]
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
  constructor(message: string, readonly status: number, readonly uncertain = false, readonly code?: string) {
    super(message)
  }
}

export async function systemRequest(path: string, method: Change | 'GET', body: unknown,
  auth: { token: string; session: string; rotation?: string }, signal: AbortSignal, revision?: number) {
  if ((path && !/^\/[a-zA-Z0-9_/-]+$/.test(path)) || path.includes('//')) throw new Error('无效的管理路径')
  const headers: Record<string, string> = { Authorization: 'Bearer ' + auth.token }
  if (path === '/captcha') delete headers.Authorization
  else if (path === '/refresh') headers['X-System-Refresh'] = auth.rotation ?? ''
  else if (path !== '/login') headers['X-System-Session'] = auth.session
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
  return { data: result.data, session: response.headers.get('X-System-Session'), rotation: response.headers.get('X-System-Refresh') }
}
