import { describe, expect, it } from 'vitest'
import {
  day, eligiblePlans, featureChanges, matches, planPayload, tenancyStatus, tenantPayload, togglePayload,
  type Plan, type Tenant,
} from '../src/views/tenancy/model'

const now = Date.parse('2026-06-01T12:00:00Z')
const plan: Plan = {
  id: 'team', name: 'Team', enabled: true, features: ['dictionaries', 'organization'], maxUsers: 5, description: '',
}
const alt: Plan = { ...plan, id: 'docs', name: '资料', features: ['files', 'dictionaries'] }
const tenant: Tenant = {
  id: 'east', name: '东厂', planId: plan.id, adminId: '00000000-0000-4000-8000-000000000001',
  enabled: true, members: 3, expiresAt: '2026-06-08T12:00:00.000000001Z', contact: '联系人', phone: '+12345678',
}
const expiry = Date.parse(tenant.expiresAt)
const view = { plans: [plan, alt], tenants: [tenant] }

describe('套餐和租户列表', () => {
  it('区分套餐停用、租户停用和过期', () => {
    const disabled = { ...plan, enabled: false }
    expect(tenancyStatus(tenant, plan, now)).toBe('active')
    expect(tenancyStatus(tenant, disabled, now)).toBe('blocked')
    expect(tenancyStatus(tenant, disabled, expiry)).toBe('expired')
    expect(tenancyStatus({ ...tenant, enabled: false }, disabled, expiry)).toBe('disabled')
  })
  it('筛选联系人、功能名、套餐及七天内到期的租户', () => {
    expect(matches(tenant, plan, { query: ' 联系 ', status: 'soon', plan: plan.id }, now)).toBe(true)
    expect(matches(tenant, plan, { query: 'EAST', status: 'soon' }, now - 1)).toBe(false)
    expect(matches(tenant, plan, { query: '', status: 'soon' }, expiry)).toBe(false)
    expect(matches(tenant, plan, { query: '东厂', plan: alt.id }, now)).toBe(false)
    expect(matches(plan, plan, { query: '字典' }, now)).toBe(true)
  })
  it('套餐变更排除自身、名额不足和停用套餐，列出新增和收回的权限', () => {
    expect(eligiblePlans([plan, alt, { ...alt, enabled: false }, { ...alt, maxUsers: 2 }], tenant)).toEqual([alt])
    expect(featureChanges(plan.features, alt.features)).toEqual({ added: ['文件管理'], removed: ['组织与权限'] })
  })
})

describe('提交给 Java 的可写字段', () => {
  const edit = (draft: Partial<Tenant>, time = expiry) => tenantPayload({ ...tenant, ...draft }, view, time, 'edit', tenant, now)
  it('禁止重复标识、规范化重名、空功能及超额缩减', () => {
    expect(() => planPayload(plan, view)).toThrow('标识已被使用')
    expect(() => planPayload({ ...plan, id: 'new', name: 'ＴＥＡＭ' }, view)).toThrow('名称已被使用')
    expect(() => planPayload({ ...plan, features: [] }, view, plan)).toThrow('至少选择')
    expect(() => planPayload({ ...plan, maxUsers: 2 }, view, plan)).toThrow('名额')
    expect(planPayload({ ...plan, maxUsers: 3 }, view, plan).maxUsers).toBe(3)
  })
  it('不能改租户和管理员标识，不能提交无效电话和过期时间', () => {
    expect(() => edit({ id: 'west' })).toThrow('不能修改')
    expect(() => edit({ adminId: '' })).toThrow('不能修改')
    expect(() => edit({ phone: '123' })).toThrow('联系电话')
    expect(() => edit({}, now)).toThrow('有效期')
    expect(() => edit({}, NaN)).toThrow('有效期')
  })
  it('变更套餐保持到期时间原精度，启停不携带只读字段', () => {
    const next = tenantPayload({ ...tenant, planId: alt.id }, view, expiry, 'switch', tenant, now)
    expect(next).toEqual({ ...edit({}), planId: alt.id, expiresAt: tenant.expiresAt })
    expect(next).not.toHaveProperty('members')
    expect(togglePayload(tenant)).toEqual({ ...edit({}), enabled: false })
    expect(togglePayload(plan)).toEqual({ ...plan, enabled: false })
    expect(() => tenantPayload(tenant, view, expiry, 'switch', tenant, now)).toThrow('其他可用套餐')
  })
  it('不允许转到停用套餐，原套餐停用时仍可续期', () => {
    const blocked = { ...view, plans: view.plans.map(entry => ({ ...entry, enabled: false })) }
    const renew = (time: number) => tenantPayload(tenant, blocked, time, 'renew', tenant, now)
    expect(() => tenantPayload({ ...tenant, planId: alt.id }, blocked, expiry, 'switch', tenant, now)).toThrow('已启用')
    expect(() => renew(expiry)).toThrow('晚于原到期时间')
    expect(Date.parse(renew(expiry + 90 * day).expiresAt)).toBe(expiry + 90 * day)
  })
})
