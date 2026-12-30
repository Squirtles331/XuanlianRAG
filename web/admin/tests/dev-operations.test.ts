import { describe, expect, it } from 'vitest'
import {
  appDraft, appPayload, appStatus, cronValue, retryBlock, taskDraft, taskPayload,
  type Application, type Batch, type Job,
} from '../src/views/dev/operations'

const application: Application = {
  id: 'fixture', name: '设备只读端', enabled: true, scopes: ['status', 'dictionaries'],
  dictionaryIds: ['category'], accessKey: '', expiresAt: '2099-07-20T17:36:40.926456Z', createdAt: '', rotatedAt: '',
}

describe('应用授权', () => {
  it('过期时间临界时刻优先于启用和停用状态', () => {
    const end = Date.parse(application.expiresAt)
    expect(appStatus(application, end - 1)).toBe('active')
    expect(appStatus({ ...application, enabled: false }, end - 1)).toBe('disabled')
    expect(appStatus(application, end)).toBe('expired')
    expect(appStatus({ ...application, enabled: false }, end)).toBe('expired')
  })
  it('编辑保留时间精度，提交时排除标识和签发信息', () => {
    const draft = appDraft(application)
    draft.name = '  字典只读端 '
    draft.service = false
    draft.dictionaryIds.push('type')
    expect(application.dictionaryIds).toEqual(['category'])
    expect(appPayload(draft, application)).toEqual({
      name: '字典只读端', enabled: true, scopes: ['dictionaries'],
      expiresAt: application.expiresAt, dictionaryIds: ['category', 'type'],
    })
    draft.expiry = Date.parse('2099-01-01T00:00:00Z')
    draft.service = true
    draft.dictionaryIds = []
    expect(appPayload(draft, application)).toMatchObject({ scopes: ['status'], expiresAt: '2099-01-01T00:00:00.000Z' })
  })
  it('禁止空权限、过期日期和超过上限的字典', () => {
    const draft = appDraft(application)
    expect(() => appPayload({ ...draft, dictionaryIds: [], service: false })).toThrow('至少授权')
    expect(() => appPayload({ ...draft, expiry: 0 })).toThrow('有效期')
    expect(() => appPayload({ ...draft, expiry: Number.NaN })).toThrow('有效期')
    const ids = Array.from({ length: 32 }, (_, i) => 'book' + i)
    expect(appPayload({ ...draft, dictionaryIds: ids }).dictionaryIds).toHaveLength(32)
    expect(() => appPayload({ ...draft, dictionaryIds: [...ids, 'more'] })).toThrow('32')
    expect(() => appPayload(appDraft())).toThrow('名称')
  })
})

const job: Job = {
  id: 'inventory', name: '设备巡检', handler: 'inventory', schedule: 'fixed',
  expression: '60', enabled: true, nextRunAt: '',
}
const batch: Batch = {
  id: 'run-1', taskId: job.id, name: job.name, handler: job.handler, trigger: 'MANUAL', status: 'FAILED',
  summary: '文件超出个人配额', retryOf: '', queuedAt: '', runAt: '', finishedAt: '',
}

describe('任务调度和批次', () => {
  it('固定频率按秒下发字符串，编辑请求仅额外携带 edit 动作', () => {
    const form = { name: job.name, handler: 'inventory', schedule: 'fixed', expression: '60', enabled: true }
    expect(taskPayload(taskDraft(job), false)).toEqual(form)
    expect(taskPayload(taskDraft(job), true)).toEqual({ ...form, action: 'edit' })
    for (const interval of [10, 86400]) {
      expect(taskPayload({ ...taskDraft(job), interval }, false).expression).toBe(String(interval))
    }
    for (const interval of [9, 10.4, 86401, Number.NaN]) {
      expect(() => taskPayload({ ...taskDraft(job), interval }, false)).toThrow('整数')
    }
  })
  it('UTC 时间按小时、每天、每周和工作日生成六段 Cron', () => {
    const form = { ...taskDraft(job), hour: 18, minute: 25 }
    expect(cronValue({ ...form, preset: 'hour' })).toBe('0 25 * * * *')
    expect(cronValue({ ...form, preset: 'day' })).toBe('0 25 18 * * *')
    expect(cronValue({ ...form, preset: 'week' })).toBe('0 25 18 * * MON')
    expect(cronValue({ ...form, preset: 'work' })).toBe('0 25 18 * * MON-FRI')
  })
  it('编辑保留自定义表达式，校验字段数和时间边界', () => {
    const form = taskDraft({ ...job, schedule: 'cron', expression: '0 0/5 9-17 ? * MON-FRI' })
    expect(taskPayload(form, true).expression).toBe('0 0/5 9-17 ? * MON-FRI')
    expect(() => taskPayload({ ...form, preset: 'hour', minute: 60 }, false)).toThrow('UTC')
    expect(() => taskPayload({ ...form, preset: 'week', hour: 24 }, false)).toThrow('UTC')
    for (const cron of ['* * * * *', '0  0 * * *', '0 0 8 * * * *', '0 1 8 * * !']) {
      expect(() => taskPayload({ ...form, cron }, false)).toThrow('Cron')
    }
  })
  it('仅失败或已停止的批次可重试，且原任务、处理器和队列必须可用', () => {
    expect(retryBlock(batch, [job], [batch])).toBe('')
    expect(retryBlock({ ...batch, status: 'STOPPED' }, [job], [batch])).toBe('')
    expect(retryBlock({ ...batch, status: 'SUCCESS' }, [job], [batch])).toContain('仅失败')
    expect(retryBlock(batch, [], [batch])).toContain('删除')
    expect(retryBlock(batch, [{ ...job, enabled: false }], [batch])).toContain('启用')
    expect(retryBlock(batch, [{ ...job, handler: 'audit' }], [batch])).toContain('处理器')
    expect(retryBlock(batch, [job], [{ ...batch, retryOf: batch.id }])).toContain('已重试')
    expect(retryBlock(batch, [job], [{ ...batch, status: 'PENDING' }])).toContain('待执行')
    expect(retryBlock(batch, [job], [{ ...batch, taskId: 'other', status: 'PENDING' }])).toBe('')
  })
})
