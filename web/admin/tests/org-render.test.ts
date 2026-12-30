import { createSSRApp } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ArcoVue from '@arco-design/web-vue'
import ArcoIcons from '@arco-design/web-vue/es/icon'
import { describe, expect, it, vi } from 'vitest'
import PanelTable from '../src/components/PanelTable.vue'
import Organization from '../src/views/org/index.vue'
import type { Directory } from '../src/views/org/model'

const admin = vi.hoisted(() => ({
  view: {} as Directory & { settings: { pageSize: number }; admin: boolean; writable: string[]; actions: string[]; usernames: Record<string,string>; roleAccess: object },
  canEdit: (key: string): boolean => admin.view.writable.includes(key),
  busy: false, stale: false,
}))
vi.mock('@/stores/admin', () => ({ useAdmin: () => admin }))

async function render(page: string, writable: boolean, hasDepartments = true,
  actions = ['dictionaries.create', 'dictionaries.edit', 'dictionaries.delete']) {
  admin.view = {
    actions: writable ? actions : [], usernames: {}, roleAccess: {},
    admin: writable, writable: writable ? [page] : [], settings: { pageSize: 10 },
    departments: hasDepartments ? [{ id: 'rd', name: '技术研发部', enabled: true, parentId: '', sort: 10 }] : [],
    users: [{ id: '00000000-0000-4000-a000-000000000001', name: '测试员工', departmentId: 'rd', enabled: true, roleIds: ['editor'] }],
    roles: [{ id: 'editor', name: '字典编辑员', enabled: true, menuIds: ['codes'], writeMenuIds: ['codes'] }],
    menus: [{ id: 'codes', name: '维护标签', parentId: '', target: 'dictionaries', sort: 10, enabled: true }],
    dictionaries: [{ id: 'machine', name: '设备种类', enabled: true, items: [
      { value: 'mill', label: '铣床', enabled: true, color: 'blue', sort: 10 },
    ] }],
  }
  const app = createSSRApp(Organization, { page }).use(ArcoVue).use(ArcoIcons).component('PanelTable', PanelTable)
  return renderToString(app)
}

describe('组织页面渲染和权限', () => {
  it.each([
    ['users', '用户'], ['roles', '角色'], ['departments', '部门'], ['menus', '菜单'],
  ])('%s 提供名称和状态筛选，仅用户页显示部门侧栏', async (page, title) => {
    const html = await render(page, false)
    expect(html).toContain('placeholder="搜索' + title + '名称或标识"')
    expect(html).toContain('筛选状态')
    expect(html).toContain('重置')
    expect(html.includes('aria-label="收起部门列表"')).toBe(page === 'users')
  })

  it('无可见部门的普通用户不显示空侧栏，字典侧栏独立折叠', async () => {
    const html = await render('users', false, false)
    expect(html).not.toContain('部门列表')
    expect(html).not.toContain('搜索部门')
    expect(await render('dictionaries', false)).toContain('aria-label="收起字典列表"')
  })

  it('按授权分别控制新增、编辑与删除字典入口，字典项随编辑授权', async () => {
    const onlyCreate = await render('dictionaries', true, true, ['dictionaries.create'])
    expect(onlyCreate).toContain('新增字典')
    expect(onlyCreate).not.toContain('新增字典项')
    expect(onlyCreate).not.toContain('编辑字典')
    expect(onlyCreate).not.toContain('删除字典')
    const onlyEdit = await render('dictionaries', true, true, ['dictionaries.edit'])
    expect(onlyEdit).toContain('编辑字典')
    expect(onlyEdit).toContain('新增字典项')
    expect(onlyEdit).not.toContain('删除字典')
    const onlyRemove = await render('dictionaries', true, true, ['dictionaries.delete'])
    expect(onlyRemove).toContain('删除字典')
    expect(onlyRemove).not.toContain('新增字典')
    expect(onlyRemove).not.toContain('编辑字典')
  })

  it('用户页面仅允许管理员重置密码', async () => {
    const full = await render('users', true)
    expect(full).toContain('重置密码')
    expect(full).toContain('登录账号')
    expect(full.indexOf('所属部门')).toBeLessThan(full.indexOf('登录账号'))
    const member = await render('users', false)
    expect(member).not.toContain('重置密码')
    expect(member).not.toContain('登录账号')
  })

  it.each([
    ['users', '测试员工', '新增用户'],
    ['roles', '字典编辑员', '批量授权'],
    ['departments', '技术研发部', '新增部门'],
    ['menus', '维护标签', '新增菜单'],
    ['dictionaries', '铣床', '新增字典项'],
  ])('%s 渲染授权数据，仅可写用户获得操作入口', async (page, text, command) => {
    const editable = await render(page, true)
    expect(editable).toContain(text)
    expect(editable).toContain(command)
    const readonly = await render(page, false)
    expect(readonly).toContain(text)
    expect(readonly).toContain('只读')
    expect(readonly).not.toContain(command)
    expect(readonly).not.toContain('删除')
  })
})
