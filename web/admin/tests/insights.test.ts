import { describe, expect, it, vi } from 'vitest'
import { createSSRApp } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ArcoVue from '@arco-design/web-vue'
import ArcoIcons from '@arco-design/web-vue/es/icon'
import type { Snapshot } from '@/api/system'
import Insights from '@/views/insights/index.vue'
import { currentResources, effectiveLimits, periodFilter, policyError, requestStats, requestTrend } from '@/views/insights/model'

const admin = vi.hoisted(() => ({ view: {} as Snapshot, stale: false, busy: false }))
vi.mock('@/stores/admin', () => ({ useAdmin: () => admin }))

async function render(page: 'analytics' | 'clients', authorized: boolean) {
  const time = new Date().toISOString()
  admin.view = {
    admin: authorized, menus: [], writable: [], security: { idleMinutes: 5, sessionMinutes: 60 },
    clients: [{ id: 'web', enabled: true, idleMinutes: 480, sessionMinutes: 480 }],
    monitor: {
      sessions: [{ client: 'web', current: true, actor: '虚构用户' }],
      logs: [{ time, resource: 'login', decision: 'FORBIDDEN', elapsedMs: 0 }],
    },
  } as unknown as Snapshot
  const app = createSSRApp(Insights, { page }).use(ArcoVue).use(ArcoIcons)
  app.component('RouterLink', (_, { slots }) => slots.default?.())
  return renderToString(app)
}

describe('授权与渲染', () => {
  it.each(['clients', 'analytics'] as const)('%s 拒绝普通成员', async page => {
    expect(await render(page, false)).toContain('无权访问该页面')
  })
  it('过期快照禁止编辑且浏览器没有停用操作', async () => {
    admin.stale = true
    try {
      const html = await render('clients', true)
      expect(html).toContain('当前登录')
      expect(html).toMatch(/class="idle"[^>]*>5<\/strong>/)
      expect(html).toMatch(/class="total"[^>]*>60<\/strong>/)
      expect(html).not.toContain('停用')
      expect(html).toMatch(/<button[^>]+disabled[^>]*>(?:<!--.*?-->)*编辑/)
    } finally {
      admin.stale = false
    }
  })
  it('趋势聚合展示原因和选中区间，不显示请求者身份', async () => {
    const html = await render('analytics', true)
    expect(html).toContain('无访问权限')
    expect(html).toContain('成功 0 · 失败 1')
    expect(html).toContain('aria-pressed="true"')
    expect(html).not.toContain('虚构用户')
  })
})

describe('客户端策略', () => {
  const row = { id: 'mobile', enabled: true, idleMinutes: 30, sessionMinutes: 480 } as const
  it('分别采用安全策略和客户端策略中更短的时限', () => {
    expect(policyError(row)).toBe('')
    expect(effectiveLimits(row, { idleMinutes: 60, sessionMinutes: 240 })).toEqual({ idle: 30, total: 240 })
  })
  it('禁止空闲时间过长、非整数及越界输入', () => {
    expect(policyError({ ...row, sessionMinutes: 29 })).toContain('不能超过')
    for (const value of [0, 1.1, 481, NaN]) expect(policyError({ ...row, idleMinutes: value })).toContain('整数')
  })
})

describe('数据分析', () => {
  const now = new Date(2024, 2, 2, 12)
  const sample = { resource: 'login', time: now.toISOString(), decision: 'OK', elapsedMs: 0 }
  it('按本地自然日统计，跨月时包含起始日和结束日', () => {
    const range = periodFilter('7', now)!
    expect(range('2024-02-24T23:59:59')).toBe(false)
    expect(range('2024-02-25T00:00:00')).toBe(true)
    expect(range('2024-03-02T23:59:59')).toBe(true)
    expect(range('2024-03-03T00:00:00')).toBe(false)
    expect(periodFilter('today', now)!('2024-03-01T23:59:59')).toBe(false)
    expect(periodFilter('30', now)!('2024-02-02T12:30:00')).toBe(true)
    expect(periodFilter('all', now)!('bad')).toBe(false)
    expect(periodFilter('custom', now, '2024-02-29', '2024-02-29')!('2024-02-29T01:00:00')).toBe(true)
    for (const day of ['', '2024-02-30', '2024-03-02']) expect(periodFilter('custom', now, day, '2024-03-01')).toBeNull()
  })
  it('最近秩 P95 保留零耗时，失败原因比例以所有请求为分母', () => {
    expect(requestStats([])).toMatchObject({ p95: undefined, rate: '—' })
    expect(requestStats([{ ...sample, elapsedMs: NaN }]).p95).toBeUndefined()
    expect(requestStats([sample])).toMatchObject({ p95: 0, rate: '100.0%' })
    const rows = Array.from({ length: 20 }, (_, elapsedMs) => ({
      ...sample, elapsedMs, decision: elapsedMs === 0 ? 'UNKNOWN' : elapsedMs < 3 ? 'FORBIDDEN' : 'OK',
    }))
    expect(requestStats(rows.reverse())).toMatchObject({
      success: 17, failed: 3, logins: 20, rate: '85.0%', p95: 18, slowest: 19,
      reasons: [{ label: '无访问权限', count: 2, share: .1 }, { label: '其他', count: 1, share: .05 }],
    })
  })
  it('按快照覆盖范围等分，乱序、同时及端点记录各计一次', () => {
    expect(requestTrend([])).toEqual([])
    const unordered = [7000, 0, 5800, 500].map(offset => ({
      time: new Date(now.getTime() + offset).toISOString(), decision: offset ? 'OK' : 'FORBIDDEN',
    }))
    const sparse = requestTrend(unordered)
    expect(sparse).toHaveLength(6)
    expect(sparse[0]).toMatchObject({ total: 2, failed: 1 })
    expect(sparse.at(-1)?.total).toBe(1)
    expect(sparse.reduce((sum, item) => sum + item.total, 0)).toBe(4)
    expect(requestTrend([sample, sample])).toMatchObject([{ total: 2 }])
    const rows = Array.from({ length: 7 }, (_, i) => ({
      time: new Date(now.getTime() + i * 1000).toISOString(), decision: i ? 'OK' : 'FORBIDDEN',
    }))
    const bins = requestTrend(rows.reverse())
    expect(bins.map(row => row.total)).toEqual([2, 1, 1, 1, 1, 1])
    expect(bins[0].failed).toBe(1)
  })
  it('资源列表受页面授权限制，停用套餐和过期租户不计入可用数量', () => {
    const expiresAt = new Date(now.getTime() + 86400000).toISOString()
    const view = {
      tenancy: {
        plans: [{ id: 'a', enabled: true }, { id: 'b', enabled: false }],
        tenants: [{ enabled: true, planId: 'a', expiresAt }, { enabled: true, planId: 'b', expiresAt },
          { enabled: true, planId: 'a', expiresAt: now.toISOString() }],
      }, channels: { sms: [{ primary: true, enabled: false }] }, tenant: { members: 5, maxUsers: 5 },
    } as unknown as Snapshot
    expect(currentResources(view, new Set(['tenants', 'sms']), +now)).toMatchObject([
      { key: 'tenants', value: '1 / 3', warn: true, detail: '7 天内到期 1 个' },
      { key: 'sms', value: '0 / 1', warn: true },
    ])
    expect(currentResources(view, new Set(), +now)).toEqual([])
    expect(currentResources(view, new Set(['users']), +now)).toMatchObject([{ key: 'users', warn: true, value: '5 / 5' }])
  })
})
