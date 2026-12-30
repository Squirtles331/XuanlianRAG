import { describe, expect, it } from 'vitest'
import { planDraft, planPayload, rename, structure, synchronize, type Plan } from '../src/views/dev/plans'

const primary = { name: 'id', type: 'BIGINT', nullable: false }
const field = { name: 'device_name', type: 'VARCHAR', nullable: false }

describe('离线表结构与生成方案', () => {
  it('同名字段保留自定义属性，删去离线结构未提供的列，新增列按驼峰绑定', () => {
    const plan = planDraft()
    plan.columns[1].property = 'equipmentName'
    const text = JSON.stringify({
      table: 'new_table', columns: [primary, field, { name: 'equipment_desc', nullable: true, type: 'TEXT' }],
    })
    const sync = synchronize(text, plan.columns)
    expect(sync.table).toBe('new_table')
    expect(sync.kept).toBe(2)
    expect(sync.columns.map(col => col.property)).toEqual(['id', 'equipmentName', 'equipmentDesc'])
    expect(plan.columns).toHaveLength(4)
    expect(planDraft().columns[1].property).toBe('deviceName')
  })
  it('自动更新未修改的属性名，保留人工覆盖值', () => {
    const col = planDraft().columns[1]
    rename(col, 'new_device_name')
    expect(col.property).toBe('newDeviceName')
    col.property = 'equipmentName'
    rename(col, 'serial_number')
    expect(col.property).toBe('equipmentName')
  })
  it('导出不包含绑定和模板信息，保存编辑时不把 id 发到正文', () => {
    const plan: Plan = { ...planDraft(undefined, 1), id: 'stock' }
    expect(synchronize(structure(plan), plan.columns).columns).toEqual(plan.columns)
    expect(structure(plan)).not.toContain('property')
    expect(structure(plan)).not.toContain('packageName')
    expect(planPayload(plan)).not.toHaveProperty('id')
  })
  it('离线输入须为纯结构元数据，拒绝额外字段、无效类型与重复列', () => {
    for (const data of [
      { table: 'assets', columns: [primary, field], template: 'anything' },
      { table: 'device;comment', columns: [primary, field] },
      { table: 'assets', columns: [primary, { ...field, sql: 'default' }] },
      { table: 'assets', columns: [primary, { ...field, type: 'constructor' }] },
      { table: 'assets', columns: [primary, { ...field, nullable: 'true' }] },
      { table: 'assets', columns: [primary, field, field] },
      { table: 'assets', columns: [primary, { ...field, name: 'A' }] },
    ]) expect(() => synchronize(JSON.stringify(data), [])).toThrow()
    expect(() => synchronize('{', [])).toThrow()
  })
  it('固定不可空的 BIGINT id 主键，列数为 2 至 32', () => {
    for (const columns of [[field, primary], [primary], [{ ...primary, nullable: true }, field], [{ ...primary, type: 'INTEGER' }, field]]) {
      expect(() => synchronize(JSON.stringify({ table: 'assets', columns }), [])).toThrow()
    }
    const columns = [primary, ...Array.from({ length: 31 }, (_, i) => ({ ...field, name: 'item' + i }))]
    expect(synchronize(JSON.stringify({ table: 'assets', columns }), []).columns).toHaveLength(32)
    expect(() => synchronize(JSON.stringify({ table: 'assets', columns: [...columns, field] }), [])).toThrow()
  })
  it('拒绝重复或无效的 Java 名称', () => {
    const draft = planDraft()
    expect(() => planPayload({ ...draft, name: ' ' })).toThrow('名称')
    expect(() => planPayload({ ...draft, className: 'myClass' })).toThrow('实体类')
    expect(() => planPayload({ ...draft, packageName: '../demo' })).toThrow('包名')
    draft.columns[2].property = 'devicename'
    expect(() => planPayload(draft)).toThrow('属性名')
  })
})
