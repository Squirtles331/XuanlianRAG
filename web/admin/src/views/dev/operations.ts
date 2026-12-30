export function displayTime(value: string) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—'
}

export interface Application {
  id: string
  name: string
  accessKey: string
  enabled: boolean
  scopes: string[]
  dictionaryIds: string[]
  expiresAt: string
  createdAt: string
  rotatedAt: string
}

export const states = { active: '已启用', disabled: '已停用', expired: '已过期' }

export function appStatus(app: Application, now = Date.now()) {
  return Date.parse(app.expiresAt) <= now ? 'expired' : app.enabled ? 'active' : 'disabled'
}

export function appDraft(app?: Application) {
  return {
    name: app?.name ?? '',
    expiry: app ? Date.parse(app.expiresAt) : Date.now() + 30 * 86400000,
    enabled: app?.enabled ?? true,
    service: app?.scopes.includes('status') ?? true,
    dictionaryIds: app?.dictionaryIds.slice() ?? [],
  }
}

export function appPayload(draft: ReturnType<typeof appDraft>, original?: Application) {
  const { expiry, enabled, dictionaryIds, service } = draft
  const name = draft.name.trim()
  if (!name) throw new Error('请填写应用名称')
  if (!Number.isFinite(expiry) || expiry <= Date.now()) throw new Error('有效期须晚于当前时间')
  if (!service && !dictionaryIds.length) throw new Error('请至少授权一项只读接口')
  if (dictionaryIds.length > 32) throw new Error('最多可授权 32 个字典')
  const scopes = service ? ['status'] : []
  if (dictionaryIds.length) scopes.push('dictionaries')
  // 编辑名称或授权时保留原始的亚毫秒精度。
  const expiresAt = original && Date.parse(original.expiresAt) === expiry
    ? original.expiresAt : new Date(expiry).toISOString()
  return { name, enabled, expiresAt, scopes, dictionaryIds }
}

export const handlers = {
  inventory: '管理对象统计',
  storage: '存储容量巡检',
  audit: '数据关联校验',
}
export const triggers = { MANUAL: '手动执行', SCHEDULED: '计划执行', RETRY: '重试' }
export const statuses = { PENDING: '待执行', SUCCESS: '成功', FAILED: '失败', STOPPED: '已停止' }

export interface Job {
  id: string
  name: string
  handler: keyof typeof handlers
  schedule: 'fixed' | 'cron'
  expression: string
  enabled: boolean
  nextRunAt: string
}

export interface Batch {
  id: string
  taskId: string
  name: string
  handler: Job['handler']
  trigger: keyof typeof triggers
  status: keyof typeof statuses
  summary: string
  retryOf: string
  queuedAt: string
  runAt: string
  finishedAt: string
}

export function retryBlock(batch: Batch, jobs: Job[], logs: Batch[]) {
  const job = jobs.find(item => item.id === batch.taskId)
  if (!job) return '原任务已删除'
  if (!['STOPPED', 'FAILED'].includes(batch.status)) return '仅失败或已停止的批次可重试'
  if (logs.some(item => item.retryOf === batch.id)) return '此批次已重试'
  if (!job.enabled) return '请先启用任务'
  if (job.handler !== batch.handler) return '处理器已变更'
  if (logs.some(item => item.taskId === job.id && item.status === 'PENDING')) return '已有待执行批次'
  return ''
}

export const presets = { custom: '手动输入', hour: '每小时', day: '每天', week: '每周一', work: '周一至周五' }
export function taskDraft(job?: Job) {
  return {
    name: job?.name ?? '',
    handler: job?.handler ?? 'inventory',
    enabled: job?.enabled ?? true,
    schedule: job?.schedule ?? 'fixed',
    interval: job?.schedule === 'fixed' ? Number(job.expression) : 60,
    cron: job?.schedule === 'cron' ? job.expression : '0 0 8 * * *',
    preset: 'custom' as keyof typeof presets,
    hour: 8, minute: 0,
  }
}

export function cronValue(draft: ReturnType<typeof taskDraft>) {
  const { preset, hour, minute } = draft
  if (preset === 'custom') return draft.cron.trim()
  const weekday = preset === 'week' ? 'MON' : preset === 'work' ? 'MON-FRI' : '*'
  return ['0', minute, preset === 'hour' ? '*' : hour, '*', '*', weekday].join(' ')
}

// 六段 Cron 的日历语义由服务端 Spring 校验。这里只校验结构与表单范围。
export function taskPayload(draft: ReturnType<typeof taskDraft>, editing: boolean) {
  const { interval, schedule, handler, enabled, preset, hour, minute } = draft
  const name = draft.name.trim()
  if (!name) throw new Error('请填写任务名称')
  const expression = schedule === 'fixed' ? String(interval) : cronValue(draft)
  if (schedule === 'fixed') {
    if (!Number.isInteger(interval) || interval < 10 || interval > 86400) throw new Error('请填写 10 至 86400 的整数秒数')
  } else {
    if (preset !== 'custom' && (!Number.isInteger(minute) || minute < 0 || minute > 59 ||
      (preset !== 'hour' && (!Number.isInteger(hour) || hour < 0 || hour > 23)))) throw new Error('请核对 UTC 时、分')
    if (expression.length > 100 || expression.split(' ').length !== 6 || !expression.split(' ').every(s => /^[a-zA-Z0-9*,?/#-]+$/.test(s))) {
      throw new Error('请按秒、分、时、日、月、星期填写六段 Cron')
    }
  }
  return { ...(editing ? { action: 'edit' } : {}), name, handler, enabled, schedule, expression }
}
