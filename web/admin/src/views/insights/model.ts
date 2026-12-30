import type { EventLog, Snapshot } from '@/api/system'
import type { PageId } from '@/router/pages'
import { localDay, localTime } from '../monitor'

export const clientTypes = {
  web: { name: 'Web 浏览器', idle: 480, total: 480 },
  mobile: { name: '移动端', idle: 30, total: 480 },
  terminal: { name: '终端', idle: 10, total: 120 },
}

export interface ClientPolicy {
  id: keyof typeof clientTypes
  enabled: boolean
  idleMinutes: number
  sessionMinutes: number
}

export function policyError({ idleMinutes, sessionMinutes }: ClientPolicy) {
  if (![idleMinutes, sessionMinutes].every(value => Number.isInteger(value) && value >= 1 && value <= 480)) {
    return '两项均须填写 1 至 480 的整数。'
  }
  return idleMinutes > sessionMinutes ? '空闲时限不能超过单次登录总时长。' : ''
}

export function effectiveLimits(row: ClientPolicy, security: Snapshot['security']) {
  return {
    idle: Math.min(row.idleMinutes, security.idleMinutes),
    total: Math.min(row.sessionMinutes, security.sessionMinutes),
  }
}

export const periods = [
  ['today', '今天'], ['7', '近 7 天'], ['30', '近 30 天'], ['all', '全部保留记录'], ['custom', '自定义日期'],
] as const
export type Period = typeof periods[number][0]

// 同原管理台按本机日历日筛选，首尾日期均计入。减自然日以正确跨过夏令时边界。
export function periodFilter(period: Period, now: Date, start?: string, end?: string) {
  const since = new Date(now)
  if (period === 'custom') {
    const valid = (day?: string) => !!day && /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(day)
      && !day.startsWith('0000') && localDay(day + 'T12:00:00') === day
    if (!start || !end || !valid(start) || !valid(end) || start > end) return null
  } else {
    since.setDate(now.getDate() - (Number(period) || 1) + 1)
    start = localDay(since.toISOString())
    end = localDay(now.toISOString())
  }
  const first = start
  const last = end
  return (time: string) => {
    if (!Number.isFinite(Date.parse(time))) return false
    const day = localDay(time)
    return period === 'all' || (day >= first && day <= last)
  }
}

const reasons = new Map([
  ['BAD_REQUEST', '请求格式错误'], ['UNAUTHENTICATED', '身份验证失败'], ['FORBIDDEN', '无访问权限'],
  ['NOT_FOUND', '资源不存在'], ['CONFLICT', '数据冲突'], ['REVISION_REQUIRED', '缺少版本号'],
  ['REVISION_CONFLICT', '版本已变更'], ['PARAM_INVALID', '参数无效'], ['UNAVAILABLE', '服务不可用'],
  ['SESSION_EXPIRED', '会话失效'], ['RATE_LIMITED', '触发限流'], ['CAPACITY_LIMIT', '容量不足'],
  ['PASSWORD_INVALID', '管理密码错误'], ['PASSWORD_EXPIRED', '管理密码待更新'], ['CAPTCHA_REQUIRED', '图形校验未通过'],
  ['TOO_LARGE', '请求过大'], ['INTERNAL_ERROR', '内部错误'],
])

type Sample = Pick<EventLog, 'time' | 'resource' | 'decision' | 'elapsedMs'>

export function requestStats(rows: Sample[]) {
  const counts = new Map<string, number>()
  const latencies = rows.map(row => row.elapsedMs).filter(Number.isFinite).sort((a, b) => a - b)
  let failed = 0
  for (const row of rows) {
    if (row.decision === 'OK') continue
    failed++
    const label = reasons.get(row.decision) ?? '其他'
    counts.set(label, (counts.get(label) ?? 0) + 1)
  }
  const total = rows.length
  const success = total - failed
  return {
    total, success, failed, logins: rows.filter(row => row.resource === 'login').length,
    rate: total ? (success * 100 / total).toFixed(1) + '%' : '—',
    // 按最近秩求 P95，空集合保留未知，不能将有效的零毫秒样本过滤掉。
    p95: latencies.at(Math.ceil(latencies.length * .95) - 1),
    slowest: latencies.at(-1),
    reasons: Array.from(counts, ([label, count]) => ({ label, count, share: count / total }))
      .sort((a, b) => b.count - a.count),
  }
}

// 只覆盖快照实际保留的时段，以毫秒为边界划分至多六段。每条记录恰好落入一段。
export function requestTrend(rows: Pick<Sample, 'time' | 'decision'>[]) {
  if (!rows.length) return []
  const times = rows.map(row => Date.parse(row.time))
  const first = Math.min(...times)
  const span = Math.max(...times) - first + 1
  const count = Math.min(6, Math.ceil(span / 1000))
  const boundary = (i: number) => first + Math.ceil(i * span / count)
  const bins = Array.from({ length: count }, (_, i) => {
    const date = new Date(boundary(i))
    const clock = date.toTimeString().slice(0, span < 360000 ? 8 : 5)
    const label = span > 86400000 ? (date.getMonth() + 1) + '/' + date.getDate() : clock
    const interval = localTime(date.toISOString()) + ' 至 ' + localTime(new Date(boundary(i+1)-1).toISOString())
    return { label, interval, total: 0, failed: 0 }
  })
  rows.forEach((row, i) => {
    const bin = bins[Math.floor((times[i] - first) * count / span)]
    bin.total++
    if (row.decision !== 'OK') bin.failed++
  })
  return bins
}

interface Resource {
  key: PageId
  label: string
  value: string
  detail: string
  warn?: boolean
}

export function currentResources(view: Snapshot, allowed: ReadonlySet<PageId>, now: number) {
  const result: Resource[] = []
  const enabled = (rows: { enabled: boolean }[]) => rows.filter(row => row.enabled).length
  const valid = (item: { expiresAt: string; enabled: boolean }) => item.enabled && Date.parse(item.expiresAt) > now
  const expiring = (rows: { expiresAt: string }[]) => rows.filter(item => Date.parse(item.expiresAt) <= now + 7*86400000).length
  const { tenancy, tenant, users, files, applications, tasks, channels } = view
  if (tenancy && allowed.has('tenants')) {
    const plans = new Set(tenancy.plans.filter(plan => plan.enabled).map(plan => plan.id))
    const active = tenancy.tenants.filter(item => valid(item) && plans.has(item.planId))
    const soon = expiring(active)
    result.push({ key: 'tenants', label: '可用租户', value: active.length + ' / ' + tenancy.tenants.length,
      detail: '7 天内到期 ' + soon + ' 个', warn: soon > 0 })
  }
  if (tenancy && allowed.has('plans')) {
    const used = new Set(tenancy.tenants.map(item => item.planId))
    result.push({ key: 'plans', label: '已启用套餐', value: enabled(tenancy.plans) + ' / ' + tenancy.plans.length,
      detail: used.size + ' 种套餐已分配' })
  }
  if (allowed.has('users')) {
    result.push(tenant
      ? { key: 'users', label: '成员名额', value: tenant.members + ' / ' + tenant.maxUsers,
          detail: '含管理员及停用账号', warn: tenant.members >= tenant.maxUsers }
      : { key: 'users', label: '已启用用户', value: enabled(users) + ' / ' + users.length, detail: '仅统计平台普通账号' })
  }
  if (files && allowed.has('files')) {
    result.push({ key: 'files', label: '个人文件', value: files.quotaBytes > 0 ? Math.ceil(100 * files.usedBytes / files.quotaBytes) + '%' : '—',
      detail: Math.ceil(files.usedBytes/1024) + ' / ' + files.quotaBytes/1024 + ' KiB', warn: files.usedBytes >= files.quotaBytes })
  }
  if (applications && allowed.has('applications')) {
    const active = applications.items.filter(valid)
    const soon = expiring(active)
    result.push({ key: 'applications', label: '可用应用', value: active.length + ' / ' + applications.items.length,
      detail: '7 天内到期 ' + soon + ' 个', warn: soon > 0 })
  }
  if (tasks && allowed.has('tasks')) {
    result.push({ key: 'tasks', label: '已启用任务', value: enabled(tasks.jobs) + ' / ' + tasks.jobs.length,
      detail: tasks.logs.filter(item => item.status === 'PENDING').length + ' 个待执行批次' })
  }
  for (const key of ['sms', 'mail'] as const) {
    const entries = channels?.[key]
    if (!entries || !allowed.has(key)) continue
    const primary = entries.some(item => item.enabled && item.primary)
    result.push({ key, label: key === 'sms' ? '短信配置' : '邮件配置', value: enabled(entries) + ' / ' + entries.length,
      detail: primary ? '已启用默认配置' : '无可用默认配置', warn: !primary && entries.length > 0 })
  }
  return result
}
