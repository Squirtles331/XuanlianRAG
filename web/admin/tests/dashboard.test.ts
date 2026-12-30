import { describe, expect, it } from 'vitest'
import type { Snapshot } from '@/api/system'
import { batchCounts, periodFilter, requestStats, resourceStats, trend } from '@/views/statistics'
import { clientDefaults, clientLimits } from '@/views/clientLimits'
import type { ClientPolicy } from '@/views/tenant'

const now = new Date('2026-04-04T12:00:00').getTime()
const time = (offset: number) => new Date(now + offset).toISOString()
const sample = (offset: number, decision = 'OK') => ({
  time: time(offset), decision, elapsedMs: offset, resource: 'login',
})
const base: Partial<Snapshot> = { admin: true, menus: [], writable: ['users'] }

describe('分析页时间和指标', () => {
  it('首尾日期均包含，拒绝不存在或反向日期，全部时段也跳过无效时间', () => {
    const accepts = periodFilter('custom', now, '2026-02-28', '2026-03-01')!
    expect(accepts('2026-02-28T00:00:00')).toBe(true)
    expect(accepts('2026-03-01T23:59:59.999')).toBe(true)
    expect(accepts('2026-03-02T00:00:00')).toBe(false)
    expect(periodFilter('custom', now, '2026-02-29', '2026-03-01')).toBeNull()
    expect(periodFilter('custom', now, '2026-03-02', '2026-03-01')).toBeNull()
    expect(periodFilter('custom', now, '', '')).toBeNull()
    expect(periodFilter('all', now, '', '')!('')).toBe(false)
    expect(periodFilter('all', now, '', '')!('2020-01-01T00:00:00')).toBe(true)
  })

  it.each([['today', '2026-04-04'], ['7', '2026-03-29'], ['30', '2026-03-06']] as const)('按本地日期统计 %s', (period, day) => {
    const accepts = periodFilter(period, now, '', '')!
    expect(accepts(day + 'T00:00:00')).toBe(true)
    expect(accepts(new Date(Date.parse(day + 'T00:00:00') - 1).toISOString())).toBe(false)
    expect(accepts('2026-04-04T23:59:59')).toBe(true)
    expect(accepts('2026-04-05T00:00:00')).toBe(false)
  })

  it('P95 用最近秩，失败按原因聚合，未知样本与零值分开显示', () => {
    const logs = Array.from({ length: 20 }, (_, i) => sample(i + 1, i < 2 ? 'CAPTCHA_REQUIRED' : i === 2 ? 'UNKNOWN' : 'OK'))
    const stats = requestStats(logs.reverse())
    expect(stats.metrics.map(item => item.value)).toEqual([20, '85.0%', '19 ms'])
    expect(stats.errors).toEqual([['图形校验未通过', 2], ['其他', 1]])
    expect(requestStats([]).metrics.map(item => item.value)).toEqual([0, '—', '—'])
    expect(requestStats([sample(0)]).metrics[2].value).toBe('0 ms')
    expect(requestStats([{ ...sample(0), elapsedMs: NaN }]).metrics[2].value).toBe('—')
  })

  it('同毫秒聚合至同一柱，跨时段乱序记录无遗漏，最大值和末端均保留', () => {
    expect(trend([])).toEqual([])
    expect(trend([sample(0), sample(0, 'FORBIDDEN')])).toMatchObject([{ total: 2, success: 1, failed: 1 }])
    const bars = trend([sample(7000), sample(0), sample(5800), sample(500, 'CONFLICT')])
    expect(bars).toHaveLength(6)
    expect(bars[0]).toMatchObject({ total: 2, failed: 1, peak: 2 })
    expect(bars.at(-1)?.success).toBe(1)
    expect(bars.reduce((count, row) => count + row.total, 0)).toBe(4)
  })

  it('按入队日期筛选任务，再统计当前状态', () => {
    const counts = batchCounts([
      { status: 'PENDING', queuedAt: time(0) }, { status: 'STOPPED', queuedAt: time(-86400000) },
    ], periodFilter('today', now, '', '')!)
    expect(counts.find(item => item.key === 'PENDING')?.count).toBe(1)
    expect(counts.find(item => item.key === 'STOPPED')?.count).toBe(0)
  })
})

describe('分析页实时资源', () => {
  const tenancy = {
    plans: [{ id: 'on', enabled: true }, { id: 'off', enabled: false }],
    tenants: [
      { enabled: true, planId: 'on', expiresAt: time(7 * 86400000) },
      { enabled: true, planId: 'on', expiresAt: time(0) },
      { enabled: true, planId: 'off', expiresAt: time(86400000) },
    ],
  }
  it('平台按套餐状态和有效期计算租户，只有启用的默认通道可用', () => {
    const view = { ...base, tenancy, channels: { sms: [{ enabled: false, primary: true }, { enabled: true, primary: false }] } }
    const cards = resourceStats(view as Snapshot, now)
    expect(cards).toContainEqual(expect.objectContaining({ key: 'tenants', value: '1 / 3', hint: '7 天内到期 1 个', warn: true }))
    expect(cards).toContainEqual(expect.objectContaining({ key: 'plans', value: '1 / 2' }))
    expect(cards).toContainEqual(expect.objectContaining({ key: 'sms', value: '1 / 2', warn: true }))
  })
  it('租户内不出现平台信息，用户菜单被移除后不展示成员名额', () => {
    const view = { ...base, tenancy, tenant: { id: 'demo', name: '示例', planName: '标准', members: 3, maxUsers: 3 } } as Snapshot
    expect(resourceStats(view, now)).toMatchObject([{ key: 'users', warn: true, value: '3 / 3' }])
    expect(resourceStats({ ...view, writable: [] }, now)).toEqual([])
  })
})

describe('客户端时限', () => {
  const security = { idleMinutes: 25, sessionMinutes: 100 }
  const mobile: ClientPolicy = { id: 'mobile', enabled: false, ...clientDefaults.mobile }
  it('两个生效时限分别按更严格的配置取值，不修改原策略', () => {
    expect(clientLimits({ ...mobile, idleMinutes: 15 }, security)).toEqual({ idle: 15, total: 100 })
    expect(clientLimits({ ...mobile, sessionMinutes: 60 }, security)).toEqual({ idle: 25, total: 60 })
    expect(mobile.idleMinutes).toBe(30)
  })
  it.each([[0, 1], [1, 481], [1.5, 2], [20, 10], [NaN, 1]])('拒绝非法时限 %d / %d', (idleMinutes, sessionMinutes) => {
    expect(clientLimits({ ...mobile, idleMinutes, sessionMinutes }, security).error).toBeTruthy()
  })
})
