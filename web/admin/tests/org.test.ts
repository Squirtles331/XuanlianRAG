import { describe, expect, it } from 'vitest'
import {
  checkIdentity, checkInitialOptions, checkOption, checkSort, draft, filterTree, flatten, maxOptions,
  newOption, payload, previewImport, tree,
  type Branch, type Dictionary, type Entry, type Option, type Role,
} from '../src/views/org/model'

const base: Entry = { id: 'qa', name: '质控', enabled: true }
const directory: Branch = { ...base, parentId: '', sort: 10, target: '' }
const dictionary: Branch = { ...directory, id: 'codes', parentId: 'qa', target: 'dictionaries', name: '编码' }
const viewUsers: Branch = { ...directory, id: 'members', parentId: 'qa', target: 'users', name: '成员' }
const setting: Branch = { ...directory, id: 'config', target: 'settings', name: '系统配置' }
const menus = [directory, dictionary, viewUsers, setting]
const option: Option = { value: 'low', label: '低', sort: 10, color: 'blue', enabled: true }
const user = { ...base, id: '19f045ad-d735-4b15-a34d-7f91732743ba', departmentId: 'qa', roleIds: ['inspector'] }

describe('组织树与范围', () => {
  it('按上级组织子项，展开、折叠和排除自身均保持独立分支', () => {
    expect(flatten(tree(menus)).map(node => node.path)).toEqual(['质控', '质控 / 编码', '质控 / 成员', '系统配置'])
    expect(flatten(tree(menus), new Set(['qa'])).map(node => node.id)).toEqual(['qa', 'config'])
    expect(flatten(tree(menus, 'qa')).map(node => node.id)).toEqual(['config'])
  })
  it('部门搜索保留命中项上级，不修改原树', () => {
    const branch = tree(menus)
    expect(flatten(filterTree(branch, '编')).map(node => node.id)).toEqual(['qa', 'codes'])
    expect(flatten(filterTree(branch, 'QA')).map(node => node.id)).toEqual(['qa', 'codes', 'members'])
    expect(flatten(filterTree(branch, '无匹配'))).toEqual([])
    expect(flatten(branch).length).toBe(4)
  })
  it('部门和菜单只提交接口声明字段，树表深度和路径不进入请求', () => {
    const node = flatten(tree(menus))[1]
    expect(payload('menus', draft(node), menus)).toEqual(dictionary)
    expect(payload('departments', draft(node), menus)).toEqual({
      id: 'codes', name: '编码', enabled: true, parentId: 'qa', sort: 10,
    })
  })
})

describe('用户与角色授权', () => {
  it('用户标识要求登记的规范小写 UUID，普通管理项使用业务编码', () => {
    expect(checkIdentity('users', user)).toBe('')
    expect(checkIdentity('users', { ...user, id: user.id.toUpperCase() })).toBeTruthy()
    expect(checkIdentity('users', base)).toBeTruthy()
    expect(checkIdentity('roles', base)).toBe('')
    expect(checkIdentity('menus', { ...base, id: '../admin' })).toBeTruthy()
    expect(checkIdentity('departments', { ...base, name: '   ' })).toBeTruthy()
  })
  it('角色草稿不改原快照，只向已选且允许委派编辑的页面授予写权限', () => {
    const role: Role = { ...base, menuIds: ['members', 'config', 'codes'], writeMenuIds: ['config'] }
    const entry = draft(role)
    entry.menuIds = ['qa', 'members', 'unknown', 'codes', 'codes']
    entry.writeMenuIds.push('qa', 'members', 'unknown', 'codes')
    expect(payload('roles', entry, menus)).toEqual({ ...base, menuIds: ['codes', 'members'], writeMenuIds: ['codes'] })
    expect(role.writeMenuIds).toEqual(['config'])
  })
  it('只保存用户标识、名称、状态、部门和角色', () => {
    const entry = draft(user)
    entry.roleIds.push('lead')
    entry.name = '  成员  '
    expect(payload('users', entry, menus)).toEqual({ ...user, roleIds: ['inspector', 'lead'], name: '成员' })
    expect(user.roleIds).toEqual(['inspector'])
  })
})

describe('字典项与排序', () => {
  it('创建字典时可不填选项，也可在同一个请求中设置多项', () => {
    const entry = draft(base)
    expect(checkInitialOptions(entry.items)).toBe('')
    entry.items.push(option, { ...newOption(1), label: ' 高 ', value: 'high', enabled: false })
    expect(checkInitialOptions(entry.items)).toBe('')
    expect(payload('dictionaries', entry, menus)).toEqual({
      ...base, items: [option, { label: '高', value: 'high', enabled: false, color: 'blue', sort: 20 }],
    })
    expect(entry.items[1].label).toBe(' 高 ')
  })
  it('逐项校验首批选项的编码、排序、名称及总数，并标明出错项', () => {
    expect(checkInitialOptions([option, option])).toContain('第 2 项')
    expect(checkInitialOptions([newOption(0)])).toContain('第 1 项')
    expect(checkInitialOptions([{ ...option, sort: -1 }])).toContain('排序')
    const items = Array.from({ length: maxOptions }, (_, i) => ({ ...option, value: 'n' + i }))
    expect(checkInitialOptions(items)).toBe('')
    expect(checkInitialOptions([...items, option])).toContain('最多')
  })
  it('允许原值覆盖，不允许新增同一编码或非法编码', () => {
    expect(checkOption(option, [option], 'low')).toBe('')
    expect(checkOption(option, [option])).toBeTruthy()
    expect(checkOption({ ...option, value: '001' }, [])).toBeTruthy()
    expect(checkOption({ ...option, label: ' ' }, [])).toBeTruthy()
  })
  it('允许首尾排序号，拒绝小数、空值和越界', () => {
    expect([0, 9999].every(checkSort)).toBe(true)
    expect([-1, 0.1, 10000, NaN].some(checkSort)).toBe(false)
  })
  it('修改项须保留整份字典，取消编辑不改原对象', () => {
    const row: Dictionary = { ...base, items: [option] }
    const entry = draft(row)
    entry.items[0].enabled = false
    expect(payload('dictionaries', entry, menus)).toEqual({ ...base, items: [{ ...option, enabled: false }] })
    expect(row.items[0].enabled).toBe(true)
  })
})

describe('批量导入预览', () => {
  it('识别用户和部门的独立格式', () => {
    expect(previewImport(JSON.stringify({ rows: [user] }), 'users')).toEqual([user])
    const department = { ...base, parentId: '', sort: 10 }
    expect(previewImport(JSON.stringify({ rows: [department] }), 'departments')).toEqual([department])
    expect(() => previewImport(JSON.stringify({ rows: [user] }), 'departments')).toThrow()
    expect(() => previewImport(JSON.stringify({ rows: [{ ...user, roleIds: [5] }] }), 'users')).toThrow()
  })
  it('拒绝非法文件、空集合和超限集合', () => {
    for (const invalid of ['{', '{}', '{"rows":[]}', JSON.stringify({ rows: Array(257).fill(user) })]) {
      expect(() => previewImport(invalid, 'users')).toThrow()
    }
  })
})
