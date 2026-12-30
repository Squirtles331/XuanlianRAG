// 从 ContiNew Admin UI v4.2.0 ColumnSetting 提取，Apache-2.0。
// 浏览器偏好仅包含列键、顺序、可见性和固定方向。标题、宽度、渲染函数永远取当前页面。
import type { TableColumnData } from '@arco-design/web-vue'

export interface ColumnPreference {
  key: string
  show: boolean
  fixed?: 'left' | 'right'
}

export function columnKey(column: TableColumnData) {
  return column.dataIndex || column.slotName || String(column.title)
}

export function transformColumns(columns: TableColumnData[], saved: unknown, disabledKeys: string[]) {
  const order = new Map<string, ColumnPreference>()
  if (Array.isArray(saved)) {
    for (const item of saved) {
      if (typeof item?.key !== 'string' || typeof item.show !== 'boolean') continue
      if (item.fixed !== undefined && item.fixed !== 'left' && item.fixed !== 'right') continue
      order.set(item.key, item)
    }
  }
  const positions = new Map([...order.keys()].map((key, i) => [key, i]))
  const items = columns.map((column) => {
    const key = columnKey(column)
    const disabled = disabledKeys.includes(key) || !!column.fixed
    const preference = disabled ? undefined : order.get(key)
    const show = preference?.show ?? true
    return {
      key, title: typeof column.title === 'string' ? column.title : key, disabled, show,
      fixed: show ? column.fixed ?? preference?.fixed : undefined,
    }
  })
  if (items.length && items.every(item => !item.show)) items[0].show = true

  // 同侧固定列必须保持原始相对顺序。中间列按拖拽顺序排列，新列追加到中间区末尾。
  const center = items.filter(item => !item.fixed)
  center.sort((a, b) => (positions.get(a.key) ?? Infinity) - (positions.get(b.key) ?? Infinity))
  return [...items.filter(item => item.fixed === 'left'), ...center, ...items.filter(item => item.fixed === 'right')]
}

export function visibleColumnsFor(columns: TableColumnData[], saved: ColumnPreference[], disabledKeys: string[], available: number) {
  const settings = transformColumns(columns, saved, disabledKeys).filter(item => item.show)
  const originals = new Map(columns.map(column => [columnKey(column), column]))
  const visible = settings.map(({ key, fixed }) => {
    const column = originals.get(key)!
    return { ...column, fixed, width: column.width ?? (fixed ? column.minWidth ?? 150 : undefined) }
  })
  // 避免固定列占满小屏，导致无法查看或操作中间列。放宽视口后自动恢复。
  const fixedWidth = visible.reduce((sum, col) => sum + (col.fixed ? col.width! : 0), 0)
  if (available && fixedWidth + 140 > available) {
    for (const col of visible) col.fixed = undefined
  }
  return visible
}
