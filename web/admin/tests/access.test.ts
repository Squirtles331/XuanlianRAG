import { describe, expect, it } from 'vitest'
import { draft, payload } from '@/views/org/model'
import { draftAccess, editableActions, passwordError, hiddenActions, roleAccess, validPassword, validPolicy } from '@/views/access/model'

describe('登录与角色授权', () => {
  it('保留因租户套餐暂时隐藏的原有授权，拒绝追加不可见菜单', () => {
    const role = { id: 'demo', name: '操作员', enabled: true, menuIds: ['off'], writeMenuIds: ['off'] }
    const entry = draft(role)
    entry.menuIds.push('unknown')
    entry.writeMenuIds.push('unknown')
    expect(payload('roles', entry, [], role)).toEqual(role)
    const existing = { scope: 'SELF' as const, departments: [], actions: ['settings.reset'] }
    const kept = hiddenActions(role.writeMenuIds, [], ['organization','dictionaries'], existing)
    expect(roleAccess({ ...existing, actions: ['settings.edit'] }, [], kept)).toEqual(existing)
    expect(hiddenActions(role.writeMenuIds, [{id:'off'}], [], existing)).toEqual([])
  })
  it('校验密码规则和长度边界', () => {
    const policy = { minLength: 10, validityDays: 365, history: 5, maxFailures: 3, lockSeconds: 900, captcha: false }
    expect(validPolicy(policy)).toBe(true)
    for (const value of [0, 9, 10.5, 65, NaN]) expect(validPolicy({ ...policy, minLength: value })).toBe(false)
    expect(validPassword('模拟示例一二三四五6', 10)).toBe(true)
    for (const value of ['1234567890', 'ABCDEFGHIJ', 'A1234567 89', 'A123456789\n', 'A1', 'A1'.repeat(65)]) {
      expect(validPassword(value, 10)).toBe(false)
    }
  })
  it('撤销页面权限后清理失效操作，限制角色不会自动补回额外写权限', () => {
    const menus = [{ id:'a',target:'dictionaries' }, { id:'b',target:'settings' }]
    const groups = editableActions(menus, { menuIds: ['a'], writeMenuIds: ['a','b'] })
    const old = { scope:'CUSTOM' as const, departments:['demo'], actions:['dictionaries.create','settings.edit'] }
    expect(roleAccess(old, groups)).toEqual({...old,actions:['dictionaries.create']})
    expect(roleAccess({...old,scope:'SELF'}, [])).toEqual({scope:'SELF', departments:[],actions:[]})
    expect(editableActions(menus,{menuIds:['b'],writeMenuIds:[]})).toEqual([])
  })
})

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
    const groups = editableActions(menus, { menuIds, writeMenuIds: ['page_settings', 'page_users'] })
    expect(roleAccess(draftAccess(), groups)).toEqual({
      scope: 'ALL', departments: [], actions: ['settings.edit', 'settings.reset', 'branding.edit', 'branding.reset'],
    })
    expect(editableActions(menus, { menuIds: [], writeMenuIds: menuIds })).toEqual([])
    expect(editableActions(menus, { menuIds, writeMenuIds: [] })).toEqual([])
  })
  it('取消自定义范围后不携带旧部门，编辑草稿不会修改原有权限', () => {
    const saved = { scope: 'CUSTOM' as const, departments: ['qa'], actions: ['dictionaries.edit'] }
    const draft = draftAccess(saved)
    const groups = editableActions(menus, { menuIds, writeMenuIds: menuIds })
    expect(roleAccess(draft, groups)).toEqual(saved)
    draft.departments.push('service')
    draft.actions.pop()
    draft.scope = 'SELF'
    expect(roleAccess(draft, groups)).toEqual({ scope: 'SELF', departments: [], actions: [] })
    expect(saved.departments).toEqual(['qa'])
    expect(saved.actions).toEqual(['dictionaries.edit'])
  })
})
