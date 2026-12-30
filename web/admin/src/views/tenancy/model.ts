export const featureLabels = {
  organization: '组织与权限', dictionaries: '字典管理', settings: '系统配置', notices: '通知公告',
  files: '文件管理', applications: '应用管理', tasks: '任务调度', generator: '代码生成',
  sms: '短信配置', mail: '邮件配置',
} as const

export type Feature = keyof typeof featureLabels
export const features = Object.keys(featureLabels) as Feature[]
export const statuses = [
  { value: 'active', label: '已启用', extra: 'success' },
  { value: 'disabled', label: '已停用', extra: 'default' },
  { value: 'expired', label: '已过期', extra: 'error' },
  { value: 'blocked', label: '套餐停用', extra: 'warning' },
] as const

export interface Plan {
  id: string
  name: string
  enabled: boolean
  features: Feature[]
  maxUsers: number
  description: string
}
export interface Tenant {
  id: string
  name: string
  enabled: boolean
  adminId: string
  contact: string
  phone: string
  planId: string
  expiresAt: string
  members: number
}
export interface TenancyView { plans: Plan[]; tenants: Tenant[] }
export interface Query { query: string; status?: string; plan?: string }
export type TenantAction = 'edit' | 'renew' | 'switch'
export const day = 86400000
export const featureNames = (plan: Plan) => plan.features.map(id => featureLabels[id])

export function tenancyStatus(row: Plan | Tenant, plan: Plan, now: number) {
  if (!row.enabled) return 'disabled'
  if ('expiresAt' in row && Date.parse(row.expiresAt) <= now) return 'expired'
  return plan.enabled ? 'active' : 'blocked'
}

export function matches(row: Plan | Tenant, plan: Plan, query: Query, now: number) {
  const term = query.query.trim().toLowerCase()
  const extra = 'planId' in row ? row.contact : featureNames(row).join('、')
  if (term && ![row.id, row.name, extra].some(field => field.toLowerCase().includes(term))) return false
  if ('planId' in row && query.plan && row.planId !== query.plan) return false
  if (query.status === 'soon' && 'expiresAt' in row) {
    const remaining = Date.parse(row.expiresAt) - now
    return remaining > 0 && remaining <= 7 * day
  }
  return !query.status || query.status === tenancyStatus(row, plan, now)
}

export function featureChanges(old: Feature[], next: Feature[]) {
  return {
    added: next.filter(key => !old.includes(key)).map(key => featureLabels[key]),
    removed: old.filter(key => !next.includes(key)).map(key => featureLabels[key]),
  }
}

function identity(row: Plan | Tenant, rows: (Plan | Tenant)[]) {
  const name = row.name.trim()
  if (!name || name.length > 48) throw new Error('名称长度应为 1 至 48 个字符')
  if (!/^[a-z][a-z0-9_-]{0,31}$/.test(row.id)) throw new Error('标识须以小写字母开头，仅限小写字母、数字、短横线和下划线，最多 32 位')
  if (rows.some(item => item.id === row.id)) throw new Error('标识已被使用')
  if (rows.some(item => item.name.normalize('NFKC').toLowerCase() === name.normalize('NFKC').toLowerCase())) {
    throw new Error('名称已被使用')
  }
  return { id: row.id, name, enabled: row.enabled }
}

export function planPayload(row: Plan, view: TenancyView, original?: Plan): Plan {
  const base = identity(row, view.plans.filter(item => item.id !== original?.id))
  if (original && original.id !== row.id) throw new Error('套餐标识不能修改')
  const minimum = Math.max(1, ...view.tenants.filter(item => item.planId === row.id).map(item => item.members))
  if (!Number.isInteger(row.maxUsers) || row.maxUsers < minimum || row.maxUsers > 256) {
    throw new Error('人数上限应为 ' + minimum + ' 至 256 的整数，须覆盖关联租户的已用名额')
  }
  const picked = features.filter(id => row.features.includes(id))
  if (!picked.length) throw new Error('请至少选择一项套餐功能')
  if (row.description.trim().length > 200) throw new Error('套餐说明最多 200 个字符')
  return { ...base, maxUsers: row.maxUsers, features: picked, description: row.description.trim() }
}

export function eligiblePlans(plans: Plan[], row?: Tenant) {
  return plans.filter(plan => plan.id !== row?.planId && plan.enabled && plan.maxUsers >= (row?.members ?? 1))
}

// 只发送可写字段。租户人数由服务端计算，切换套餐或修改资料时保留原到期时间精度。
export function tenantPayload(row: Tenant, view: TenancyView, expiry: number, action: TenantAction,
  original?: Tenant, now = Date.now()) {
  const base = identity(row, view.tenants.filter(item => item.id !== original?.id))
  if (original && (original.id !== row.id || original.adminId !== row.adminId)) throw new Error('租户标识和管理员不能修改')
  if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(row.adminId)) throw new Error('管理员标识须为规范的小写 UUID')
  if (row.phone && !/^\+?\d{6,20}$/.test(row.phone)) throw new Error('联系电话请输入 6 至 20 位数字，可带加号前缀')
  if (row.contact.trim().length > 48) throw new Error('联系人最多 48 个字符')
  const plan = view.plans.find(item => item.id === row.planId)
  const switched = plan?.id !== original?.planId
  if (!plan || (!plan.enabled && (switched || (!original?.enabled && row.enabled)))) throw new Error('请选择已启用的套餐')
  if (plan.maxUsers < (original?.members ?? 1)) throw new Error('所选套餐名额不足')
  if (action === 'switch' && !switched) throw new Error('请选择其他可用套餐')
  if (!Number.isFinite(expiry) || expiry <= now || expiry >= Date.UTC(10000, 0, 1)) throw new Error('请选择晚于当前时间的有效期')
  if (action === 'renew' && original && expiry <= Date.parse(original.expiresAt)) throw new Error('续期须晚于原到期时间')
  const expiresAt = original && Date.parse(original.expiresAt) === expiry ? original.expiresAt : new Date(expiry).toISOString()
  return { ...base, expiresAt, adminId: row.adminId, planId: row.planId, contact: row.contact.trim(), phone: row.phone }
}

export function togglePayload(row: Plan | Tenant) {
  if ('members' in row) {
    const { id, name, adminId, contact, phone, planId, expiresAt } = row
    return { id, name, adminId, contact, phone, planId, expiresAt, enabled: !row.enabled }
  }
  const { id, name, maxUsers, features, description } = row
  return { id, name, features, description, maxUsers, enabled: !row.enabled }
}
