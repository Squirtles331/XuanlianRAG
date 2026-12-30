import { createSSRApp } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ArcoVue from '@arco-design/web-vue'
import ArcoIcons from '@arco-design/web-vue/es/icon'
import { describe, expect, it, vi } from 'vitest'
import PanelTable from '../src/components/PanelTable.vue'
import Organization from '../src/views/org/index.vue'
import type { Directory } from '../src/views/org/model'

const admin = vi.hoisted(() => ({
  view: {} as Directory & { settings: { pageSize: number }; admin: boolean; writable: string[] },
  canEdit: (key: string): boolean => admin.view.writable.includes(key),
  busy: false, stale: false,
}))
vi.mock('@/stores/admin', () => ({ useAdmin: () => admin }))

async function render(page: string, writable: boolean) {
  admin.view = {
    admin: writable, writable: writable ? [page] : [], settings: { pageSize: 10 },
    departments: [{ id: 'rd', name: '技术研发部', enabled: true, parentId: '', sort: 10 }],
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
