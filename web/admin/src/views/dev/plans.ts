export const types = {
  BIGINT: 'Long', INTEGER: 'Integer', VARCHAR: 'String (255)', TEXT: 'String',
  BOOLEAN: 'Boolean', DECIMAL: 'BigDecimal (18,4)', TIMESTAMP: 'LocalDateTime',
}
export interface Column {
  name: string
  property: string
  type: keyof typeof types
  nullable: boolean
}
export interface Plan {
  id: string
  name: string
  table: string
  className: string
  packageName: string
  client: boolean
  columns: Column[]
}

export type Draft = Omit<Plan, 'id'>
export type Source = { path: string; content: string }
const id: Column = { name: 'id', property: 'id', type: 'BIGINT', nullable: false }
export const examples = [
  {
    name: '设备台账', table: 'asset_device', className: 'Device',
    columns: [
      id, { name: 'device_name', property: 'deviceName', type: 'VARCHAR', nullable: false },
      { name: 'enabled', property: 'enabled', type: 'BOOLEAN', nullable: false },
      { name: 'checked_at', property: 'checkedAt', type: 'TIMESTAMP', nullable: true },
    ],
  },
  {
    name: '备件库存', table: 'stock_part', className: 'Part',
    columns: [
      id, { name: 'part_code', property: 'partCode', type: 'VARCHAR', nullable: false },
      { name: 'quantity', property: 'quantity', type: 'INTEGER', nullable: false },
      { name: 'unit_price', property: 'unitPrice', type: 'DECIMAL', nullable: true },
    ],
  },
  {
    name: '', table: '', className: '',
    columns: [id, { name: '', property: '', type: 'VARCHAR', nullable: false }],
  },
] satisfies Pick<Draft, 'name' | 'table' | 'className' | 'columns'>[]

export function planDraft(plan?: Plan, index = 0): Draft {
  const { name, table, className, columns } = plan ?? examples[index]
  return {
    name, table, className, packageName: plan?.packageName ?? 'com.example.asset',
    client: plan?.client ?? true, columns: columns.map(col => ({ ...col })),
  }
}

export function camel(column: string) {
  return column.replace(/_([a-z0-9])/g, (_, next: string) => next.toUpperCase())
}
export function rename(col: Column, name: string) {
  if (!col.property || col.property === camel(col.name.trim())) col.property = camel(name.trim())
  col.name = name
}

export function structure(draft: Draft) {
  const columns = draft.columns.map(({ name, type, nullable }) => ({ name: name.trim(), type, nullable }))
  return JSON.stringify({ table: draft.table.trim(), columns }, null, 2)
}

function sqlName(input: unknown): input is string {
  return typeof input === 'string' && input.length <= 48 && /^[a-z][a-z0-9]*(_[a-z0-9]+)*$/.test(input)
}

function exact(value: unknown, keys: string): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).sort().join(',') === keys
}

function knownType(key: unknown): key is Column['type'] {
  return typeof key === 'string' && Object.hasOwn(types, key)
}

// 只接收离线结构元数据，不传入 SQL、路径或生成模板。全部校验成功后才替换草稿。
export function synchronize(text: string, previous: Column[]) {
  const data: unknown = JSON.parse(text)
  if (!exact(data, 'columns,table') || !sqlName(data.table) || !Array.isArray(data.columns)
      || data.columns.length < 2 || data.columns.length > 32) throw new Error('表结构格式错误')
  const bindings = new Map(previous.map(col => [col.name.trim(), col.property.trim()]))
  const seen = new Set<string>()
  const columns = data.columns.map((col: unknown, i): Column => {
    if (!exact(col, 'name,nullable,type') || !sqlName(col.name) || seen.has(col.name)
      || !knownType(col.type) || typeof col.nullable !== 'boolean'
      || (!i && (col.name !== 'id' || col.type !== 'BIGINT' || col.nullable))) {
      throw new Error('第 ' + (i + 1) + ' 列格式错误')
    }
    seen.add(col.name)
    return { name: col.name, type: col.type, nullable: col.nullable, property: bindings.get(col.name) || camel(col.name) }
  })
  return { table: data.table, columns, kept: columns.filter(col => bindings.has(col.name)).length }
}

export function planPayload(draft: Draft): Draft {
  const name = draft.name.trim()
  const className = draft.className.trim()
  const packageName = draft.packageName.trim()
  if (!name) throw new Error('请填写方案名称')
  if (!/^[A-Z][A-Za-z0-9]{0,39}$/.test(className)) throw new Error('实体类名须以大写字母开头')
  if (!/^[a-z][a-z0-9]{0,23}(\.[a-z][a-z0-9]{0,23}){1,5}$/.test(packageName) || packageName.length > 90) {
    throw new Error('Java 包名须为 2 至 6 段小写字母和数字')
  }
  const { table, columns } = synchronize(structure(draft), [])
  const properties = new Set<string>()
  columns.forEach((col, i) => {
    const property = draft.columns[i].property.trim()
    const key = property.toLowerCase()
    if ((!i && property !== 'id') || !/^[a-z][A-Za-z0-9]{0,47}$/.test(property) || properties.has(key)) {
      throw new Error('请核对第 ' + (i + 1) + ' 列的属性名，须以小写字母开头且不能重复')
    }
    properties.add(key)
    col.property = property
  })
  return { name, table, packageName, className, columns, client: draft.client }
}
