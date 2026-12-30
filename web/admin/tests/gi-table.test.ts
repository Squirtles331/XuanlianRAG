import type { TableColumnData } from '@arco-design/web-vue'
import { describe, expect, it } from 'vitest'
import { transformColumns, visibleColumnsFor, type ColumnPreference } from '@/components/GiTable/src/columns'

const columns: TableColumnData[] = [
  { title: '账号', dataIndex: 'name', width: 178 },
  { title: '部门', slotName: 'dept', minWidth: 160 },
  { title: '状态', dataIndex: 'status', width: 80 },
  { title: '操作', slotName: 'actions', fixed: 'right', width: 180 },
]

describe('GiTable 列偏好', () => {
  it('按当前权限恢复，忽略已撤销操作、重复项、伪造标题和渲染属性', () => {
    const saved = [
      { key: 'actions', show: true }, { key: 'dept', title: '过期名称', show: true, slotName: 'actions', width: 999 },
      { key: 'dept', show: true, title: '伪造名称' }, { key: 'status', show: false },
    ]
    const visible = visibleColumnsFor(columns.slice(0, 3), saved, [], 800)
    expect(visible.map(col => col.title)).toEqual(['部门', '账号'])
    expect(visible[0].slotName).toBe('dept')
    expect(visible[0].width).toBeUndefined()
    expect(visibleColumnsFor(columns, saved, [], 800).at(-1)?.fixed).toBe('right')
  })

  it('显隐、拖拽和重新固定按左中右归组，锁定列保持可见', () => {
    const saved: ColumnPreference[] = [
      { key: 'actions', fixed: 'left', show: false }, { key: 'status', show: true },
      { key: 'dept', fixed: 'left', show: true }, { key: 'name', show: false },
    ]
    const visible = visibleColumnsFor(columns, saved, ['name'], 900)
    expect(visible.map(c => c.title)).toEqual(['部门', '状态', '账号', '操作'])
    expect(visible[0]).toMatchObject({ width: 160, fixed: 'left' })
    expect(visible[3].fixed).toBe('right')
  })

  it('窄屏解除固定后恢复，保持源列和偏好不变', () => {
    const saved: ColumnPreference[] = [{ key: 'name', show: true, fixed: 'left' }]
    expect(visibleColumnsFor(columns, saved, [], 375).every(col => !col.fixed)).toBe(true)
    expect(visibleColumnsFor(columns, saved, [], 1920)[0].fixed).toBe('left')
    expect(columns[0].fixed).toBeUndefined()
    expect(columns[3].fixed).toBe('right')
  })

  it('损坏的偏好采用默认配置，全部隐藏时保留一列', () => {
    const defaults = transformColumns(columns, [], [])
    expect(transformColumns(columns, { rows: [] }, [])).toEqual(defaults)
    expect(transformColumns(columns, [null, {key: 'dept', show: false, fixed: 'bad'}], [])).toEqual(defaults)
    const subset = columns.slice(0, 2)
    const items = transformColumns(subset, [{key: 'name', show: false}, {key: 'dept', show: false}], [])
    expect(items.filter(col => col.show).map(col => col.key)).toEqual(['name'])
  })
})
