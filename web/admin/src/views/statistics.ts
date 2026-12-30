import type { EventLog, Snapshot } from '@/api/system'
import { visiblePages, type PageId } from '@/router/pages'
import { localDay, localTime } from './monitor'
import { statuses } from './dev/operations'

const reasons: Record<string, string> = {
  BAD_REQUEST: '请求格式错误', UNAUTHENTICATED: '身份验证失败', FORBIDDEN: '无访问权限',
  NOT_FOUND: '资源不存在', CONFLICT: '数据冲突', REVISION_REQUIRED: '缺少版本号',
  REVISION_CONFLICT: '版本已变更', PARAM_INVALID: '参数无效', UNAVAILABLE: '服务不可用',
  SESSION_EXPIRED: '会话失效', PASSWORD_INVALID: '密码错误', PASSWORD_EXPIRED: '密码待更新',
  CAPTCHA_REQUIRED: '图形校验未通过', RATE_LIMITED: '触发限流', CAPACITY_LIMIT: '容量不足',
  TOO_LARGE: '请求过大', INTERNAL_ERROR: '内部错误',
}
export const periods = { today: '今天', '7': '近 7 天', '30': '近 30 天', all: '全部保留记录', custom: '自定义日期' }
export type Period = keyof typeof periods

export function periodFilter(period: Period, now: number, start: string, end: string) {
  const valid = (day: string) => /^\d{4}-\d\d-\d\d$/.test(day) && localDay(day + 'T12:00:00') === day
  if (period === 'custom' && (!valid(start) || !valid(end) || start > end)) return null
  if (period !== 'custom' && period !== 'all') {
    // 用本地日历计算日期，跨夏令时也包含完整的首尾两天。
    const since = new Date(now)
    end = localDay(since.toISOString())
    since.setDate(since.getDate() - (period === 'today' ? 0 : Number(period) - 1))
    start = localDay(since.toISOString())
  }
  return (instant: string) => {
    if (!Number.isFinite(Date.parse(instant))) return false
    const day = localDay(instant)
    return period === 'all' || (day >= start && day <= end)
  }
}

type Sample = Pick<EventLog, 'time' | 'decision' | 'elapsedMs' | 'resource'>
export function requestStats(logs: Sample[]) {
  const total = logs.length
  const success = logs.filter(row => row.decision === 'OK').length
  const logins = logs.filter(row => row.resource === 'login').length
  // 最近秩法。无样本时与测得的 0 ms 分开显示。
  const latencies = logs.map(row => row.elapsedMs).filter(Number.isFinite).sort((a, b) => a - b)
  const p95 = latencies[Math.ceil(latencies.length * 0.95) - 1]
  const counts = new Map<string, number>()
  for (const { decision } of logs) {
    if (decision === 'OK') continue
    const reason = Object.hasOwn(reasons, decision) ? reasons[decision] : '其他'
    counts.set(reason, (counts.get(reason) || 0) + 1)
  }
  return {
    total, errors: [...counts].sort((a, b) => b[1] - a[1]),
    metrics: [
      { title: '管理请求', value: total, hint: '登录 ' + logins + ' 次' },
      { title: '请求成功率', value: total ? (100 * success / total).toFixed(1) + '%' : '—', hint: '成功 ' + success + ' · 失败 ' + (total - success) },
      { title: 'P95 耗时', value: p95 == null ? '—' : p95 + ' ms', hint: latencies.length ? '最长 ' + latencies.at(-1) + ' ms' : '暂无耗时样本' },
    ],
  }
}

export function trend(logs: Sample[]) {
  if (!logs.length) return []
  const times = logs.map(row => Date.parse(row.time))
  const first = Math.min(...times)
  const span = Math.max(...times) - first + 1
  // 只将真实样本的跨度等分至多六段，避免把保留窗口以外的历史显示为零。
  const count = Math.min(6, Math.ceil(span / 1000))
  const bins = Array.from({ length: count }, () => ({ success: 0, failed: 0 }))
  logs.forEach(({ decision }, i) => {
    const bucket = Math.floor((times[i] - first) * count / span)
    bins[bucket][decision === 'OK' ? 'success' : 'failed']++
  })
  const peak = Math.max(...bins.map(item => item.success + item.failed))
  return bins.map(({ success, failed }, index) => {
    const start = new Date(first + Math.ceil(index * span / count))
    const end = new Date(first + Math.ceil((index + 1) * span / count) - 1)
    const summary = localTime(start.toISOString()) + ' 至 ' + localTime(end.toISOString()) + '　成功 ' + success + ' · 失败 ' + failed
    const label = span > 86400000 ? (start.getMonth() + 1) + '/' + start.getDate()
      : start.toTimeString().slice(0, span < 360000 ? 8 : 5)
    return { label, summary, total: success + failed, peak, success, failed }
  })
}

export function batchCounts(logs: { status: keyof typeof statuses; queuedAt: string }[], accepts: (time: string) => boolean) {
  const selected = logs.filter(row => accepts(row.queuedAt))
  return Object.entries(statuses).map(([key, label]) => ({
    key, label, count: selected.filter(row => row.status === key).length,
  }))
}

export function resourceStats(view: Snapshot, now: number) {
  const allowed = new Set(visiblePages(view).map(([key]) => key))
  const cards: { key: PageId; label: string; value: string; hint: string; warn: boolean }[] = []
  function add(key: PageId, label: string, value: string, hint: string, warn = false) {
    if (allowed.has(key)) cards.push({ key, label, value, hint, warn })
  }
  function active(rows: { enabled: boolean }[]) {
    return rows.filter(row => row.enabled).length + ' / ' + rows.length
  }
  function showExpiry(key: 'tenants' | 'applications', label: string, rows: { enabled: boolean; expiresAt: string }[], size: number) {
    const valid = rows.filter(row => row.enabled && Date.parse(row.expiresAt) > now)
    const soon = valid.filter(row => Date.parse(row.expiresAt) - now <= 7 * 86400000).length
    add(key, label, valid.length + ' / ' + size, '7 天内到期 ' + soon + ' 个', soon > 0)
  }
  const { tenancy, tenant, users, files, applications, tasks, channels } = view
  if (tenancy && !tenant) {
    const { plans, tenants } = tenancy
    const enabled = new Set(plans.filter(row => row.enabled).map(row => row.id))
    showExpiry('tenants', '可用租户', tenants.filter(row => enabled.has(row.planId)), tenants.length)
    add('plans', '已启用套餐', active(plans), new Set(tenants.map(row => row.planId)).size + ' 种套餐已分配')
  }
  if (tenant) {
    const { members, maxUsers } = tenant
    if (members != null && maxUsers != null) add('users', '成员名额', members + ' / ' + maxUsers, '含管理员及停用账号', members >= maxUsers)
  } else if (users) add('users', '已启用用户', active(users), '仅统计平台普通账号')
  if (files) {
    const { usedBytes, quotaBytes } = files
    add('files', '个人文件', quotaBytes > 0 ? Math.ceil(100 * usedBytes / quotaBytes) + '%' : '—',
      Math.ceil(usedBytes / 1024) + ' / ' + quotaBytes / 1024 + ' KiB', usedBytes >= quotaBytes)
  }
  if (applications) showExpiry('applications', '可用应用', applications.items, applications.items.length)
  if (tasks) add('tasks', '已启用任务', active(tasks.jobs), tasks.logs.filter(row => row.status === 'PENDING').length + ' 个待执行批次')
  for (const key of ['sms', 'mail'] as const) {
    const rows = channels?.[key]
    if (!rows) continue
    const hasDefault = rows.some(row => row.enabled && row.primary)
    add(key, key === 'sms' ? '短信配置' : '邮件配置', active(rows), hasDefault ? '已启用默认配置' : '无可用默认配置', !hasDefault && !!rows.length)
  }
  return cards
}
