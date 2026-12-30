import { describe, expect, it } from 'vitest'
import { availableGroups, draftAccess, grantedAccess, passwordError, validPolicy } from '@/views/access'

describe('账号设置', () => {
  const options = { owner: true, requireCurrent: false, minLength: 12 }
  const sample = '本机测试' + '7'.repeat(9)
  const form = { username: 'admin', current: '', replacement: sample, confirm: sample }

  it('管理员首次设置密码和成员重置密码的账号规则不同', () => {
    expect(passwordError(form, options)).toBe('')
    expect(passwordError(form, { ...options, owner: false })).toBeTruthy()
    expect(passwordError({ ...form, username: 'member.1-test_q' }, { ...options, owner: false })).toBe('')
    for (const username of ['', 'ab', 'user ', '98a', 'AAa', 'a'.repeat(33)]) {
      expect(passwordError({ ...form, username }, options)).toBeTruthy()
    }
  })
  it('要求验证当前密码，确认密码必须一致，并检查位数、字母、数字和空白', () => {
    expect(passwordError(form, { ...options, requireCurrent: true })).toBeTruthy()
    expect(passwordError({ ...form, current: 'previous' }, { ...options, requireCurrent: true })).toBe('')
    expect(passwordError({ ...form, confirm: sample + '2' }, options)).toBeTruthy()
    for (const replacement of ['hello1', sample + '\n', 'A'.repeat(12), '2'.repeat(12), 'A' + '2'.repeat(128)]) {
      expect(passwordError({ ...form, replacement, confirm: replacement }, options)).toBeTruthy()
    }
  })
  it('策略边界与服务端一致', () => {
    const policy = { captcha: false, minLength: 10, validityDays: 1, history: 1, maxFailures: 3, lockSeconds: 10 }
    expect(validPolicy(policy)).toBe(true)
    expect(validPolicy({ captcha: true, minLength: 64, validityDays: 365, history: 5, maxFailures: 10, lockSeconds: 900 })).toBe(true)
    expect(validPolicy({ ...policy, history: 1.5 })).toBe(false)
    expect(validPolicy({ ...policy, maxFailures: 11 })).toBe(false)
    expect(validPolicy({ ...policy, lockSeconds: 9 })).toBe(false)
  })
})

describe('角色范围与按钮权限', () => {
  const menus = ['dictionaries', 'settings', 'users'].map(target => ({
    id: 'page_' + target, name: target, target, enabled: true, sort: 0, parentId: '',
  }))
  const menuIds = menus.map(menu => menu.id)
  it('仅提交同时勾选页面及编辑权限的操作', () => {
    const groups = availableGroups(menus, { menuIds, writeMenuIds: ['page_settings', 'page_users'] })
    expect(grantedAccess(draftAccess(), groups)).toEqual({
      scope: 'ALL', departments: [], actions: ['settings.edit', 'settings.reset', 'branding.edit', 'branding.reset'],
    })
    expect(availableGroups(menus, { menuIds: [], writeMenuIds: menuIds })).toEqual([])
    expect(availableGroups(menus, { menuIds, writeMenuIds: [] })).toEqual([])
  })
  it('取消自定义范围后不携带旧部门，编辑草稿不会修改原有权限', () => {
    const saved = { scope: 'CUSTOM', departments: ['qa'], actions: ['dictionaries.edit'] }
    const draft = draftAccess(saved)
    const groups = availableGroups(menus, { menuIds, writeMenuIds: menuIds })
    expect(grantedAccess(draft, groups)).toEqual(saved)
    draft.departments.push('service')
    draft.actions.pop()
    draft.scope = 'SELF'
    expect(grantedAccess(draft, groups)).toEqual({ scope: 'SELF', departments: [], actions: [] })
    expect(saved.departments).toEqual(['qa'])
    expect(saved.actions).toEqual(['dictionaries.edit'])
  })
})
