export const features = {
  organization: '组织权限', dictionaries: '字典', settings: '站点配置', notices: '通知公告',
  files: '文件管理', applications: '应用管理', tasks: '任务调度', generator: '代码生成', sms: '短信', mail: '邮件',
}
export type Feature = keyof typeof features
export interface Plan {
  id: string; name: string; enabled: boolean; features: Feature[]; maxUsers: number; description: string
}
export interface Tenant {
  id: string; name: string; enabled: boolean; planId: string; adminId: string
  contact: string; phone: string; expiresAt: string; members: number
}
export interface Tenancy { plans: Plan[]; tenants: Tenant[] }
export interface ClientPolicy { id: 'web' | 'mobile' | 'terminal'; enabled: boolean; idleMinutes: number; sessionMinutes: number }
export interface ObjectStore {
  endpoint: string; region: string; bucket: string; prefix: string; pathStyle: boolean; accessKeyRef: string; secretRef: string
}

export function tenantStatus(row: Tenant, plan: Plan | undefined, now: number) {
  if (!row.enabled) return '已停用'
  if (!plan?.enabled) return '套餐停用'
  return Date.parse(row.expiresAt) > now ? '正常' : '已到期'
}

function validDomain(host: string) {
  return host.split('.').every(part => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part))
}

export function objectPath(profile: ObjectStore) {
  const { endpoint, bucket, prefix, pathStyle } = profile
  if (endpoint.length > 261 || !/^https:\/\/.+\.[a-z]{2,63}$/.test(endpoint) || !validDomain(endpoint.slice(8))
    || bucket.length < 3 || bucket.length > 63 || !validDomain(bucket) || /^\d+(?:\.\d+){3}$/.test(bucket)
    || (!pathStyle && bucket.includes('.')) || prefix.length > 160
    || (prefix && prefix.split('/').some(p => !/^[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,62}$/.test(p)))) return ''
  return (pathStyle ? endpoint + '/' + bucket : 'https://' + bucket + '.' + endpoint.slice(8))
    + '/' + (prefix ? prefix + '/' : '') + 'example.txt'
}
