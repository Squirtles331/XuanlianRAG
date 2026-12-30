import { describe, expect, it } from 'vitest'
import { draft, payload } from '@/views/org/model'
import { editableActions, hiddenActions, roleAccess, validPassword, validPolicy } from '@/views/access/model'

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
