import { createSSRApp, h, type VNode } from 'vue'
import { renderToString } from '@vue/server-renderer'
import ArcoVue from '@arco-design/web-vue'
import ArcoIcons from '@arco-design/web-vue/es/icon'
import { describe, expect, it } from 'vitest'
import GiCellAvatar from '../src/components/GiCell/GiCellAvatar.vue'
import GiCellStatus from '../src/components/GiCell/GiCellStatus.vue'
import GiCellTag from '../src/components/GiCell/GiCellTag.vue'
import GiCellTags from '../src/components/GiCell/GiCellTags.vue'

function render(cell: VNode) {
  return renderToString(createSSRApp({ render: () => cell }).use(ArcoVue).use(ArcoIcons))
}

describe('ContiNew 表格单元格', () => {
  it.each([
    ['验证成员', '成员'],
    ['王𠮷', '王𠮷'],
    ['Test  User', 'TU'],
  ])('头像以本地姓名 %s 取字，详情入口保留用户标识', async (name, initials) => {
    const html = await render(h(GiCellAvatar, { name, isLink: true, identifier: 'member_01' }))
    expect(html).toContain('>' + initials + '<')
    expect(html).toContain('<button')
    expect(html).toContain(name)
    expect(html).toContain('member_01')
    expect(html).not.toContain('<img')
  })

  it('停用用户或选项不会显示为启用', async () => {
    const html = await render(h(GiCellStatus, { status: 2 }))
    expect(html).toContain('停用')
    expect(html).not.toContain('启用')
    expect(await render(h(GiCellStatus, { status: 1 }))).toContain('启用')
  })

  it('按字典显示过期标签，未命中时保留原值', async () => {
    const dict = [{ value: 'expired', label: '已过期', extra: 'error' }] as const
    const html = await render(h(GiCellTag, { dict, value: 'expired' }))
    expect(html).toContain('已过期')
    expect(html).toContain('arco-tag-red')
    expect(await render(h(GiCellTag, { dict, value: 'pending' }))).toContain('pending')
  })

  it('保留权限列表的顺序、颜色和同名标签', async () => {
    const html = await render(h(GiCellTags, { data: ['字典', '角色', '字典'], color: 'green' }))
    expect(html).toContain('arco-overflow-list')
    expect(html.match(/arco-tag-green/g)).toHaveLength(3)
    expect(html.match(/字典|角色/g)).toEqual(['字典', '角色', '字典'])
  })
})
