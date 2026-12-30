export const labels = {
  users: '用户', roles: '角色', departments: '部门', menus: '菜单', dictionaries: '字典',
}
export type Section = keyof typeof labels
export const targets: Record<string, string> = {
  users: '用户管理', roles: '角色管理', departments: '部门管理',
  menus: '菜单管理', dictionaries: '字典管理', settings: '系统配置',
}
export const colors = { blue: '蓝色', green: '绿色', purple: '紫色', orange: '橙色', red: '红色', gray: '灰色' }

export interface Entry { id: string; name: string; enabled: boolean }
export interface Branch extends Entry { parentId: string; sort: number; target?: string }
export interface Member extends Entry { departmentId: string; roleIds: string[] }
export interface Role extends Entry { menuIds: string[]; writeMenuIds: string[] }
export interface Option { value: string; label: string; color: string; sort: number; enabled: boolean }
export interface Dictionary extends Entry { items: Option[] }
export interface Directory {
  users: Member[]
  roles: Role[]
  departments: Branch[]
  menus: Branch[]
  dictionaries: Dictionary[]
}

export interface TreeRow extends Branch {
  key: string
  title: string
  depth: number
  path: string
  children: TreeRow[]
}

// 服务端按排序号、标识返回每层记录，前端只补齐父子关系。
export function tree(rows: Branch[], excluded?: string): TreeRow[] {
  function branch(id: string, prefix: string, depth: number): TreeRow[] {
    return rows.filter(item => item.parentId === id && item.id !== excluded).map(item => {
      const title = item.name + (item.enabled ? '' : '（已停用）')
      const path = prefix + title
      return { ...item, key: item.id, title, depth, path, children: branch(item.id, path + ' / ', depth + 1) }
    })
  }
  return branch('', '', 0)
}
export function flatten(nodes: TreeRow[], folded = new Set<string>()): TreeRow[] {
  return nodes.flatMap(node => [node, ...(!folded.has(node.id) ? flatten(node.children, folded) : [])])
}

export function filterTree(nodes: TreeRow[], keyword: string): TreeRow[] {
  const search = keyword.trim().toLowerCase()
  return nodes.flatMap(node => {
    if (!search || (node.title + node.id).toLowerCase().includes(search)) return [node]
    const children = filterTree(node.children, keyword)
    return children.length ? [{ ...node, children }] : []
  })
}

export function assignable(menu: Branch) {
  return menu.target === 'settings' || menu.target === 'dictionaries'
}

export const keyPattern = /^[a-z][a-z0-9_-]{0,31}$/
const userPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
export const keyHint = '以小写字母开头，仅含小写字母、数字、短横线或下划线，最多 32 位。'
export const userHint = '请填写登记用户的规范小写 UUID。'
export function checkIdentity(section: Section, row: Entry) {
  if (section === 'users' && !userPattern.test(row.id)) return userHint
  if (section !== 'users' && !keyPattern.test(row.id)) return keyHint
  if (!row.name.trim() || row.name.trim().length > 48) return '名称长度须为 1 到 48 个字符。'
  return ''
}

export function draft(entry?: Entry) {
  const row = entry as Partial<Branch & Role & Member & Dictionary> | undefined
  return {
    id: row?.id ?? '', name: row?.name ?? '', enabled: row?.enabled ?? true,
    parentId: row?.parentId ?? '', sort: row?.sort ?? 10, target: row?.target ?? '',
    departmentId: row?.departmentId ?? '', roleIds: [...(row?.roleIds ?? [])],
    menuIds: [...(row?.menuIds ?? [])], writeMenuIds: [...(row?.writeMenuIds ?? [])],
    items: row?.items?.map(item => ({ ...item })) ?? [],
  }
}

// 只提交各类型在 Java 合同中声明的字段，剔除树表、筛选和展示用数据。
export function payload(section: Section, row: ReturnType<typeof draft>, menus: Branch[], originalRole?: Role) {
  const base = { id: row.id, name: row.name.trim(), enabled: row.enabled }
  switch (section) {
    case 'users': return { ...base, departmentId: row.departmentId, roleIds: row.roleIds }
    case 'roles': {
      // 套餐变更可暂时隐藏菜单。只保留角色原有的隐藏授权，不接受草稿新增的未知标识。
      const hidden = originalRole?.menuIds.filter(id => !menus.some(menu => menu.id === id)) ?? []
      const selected = menus.filter(item => item.target && row.menuIds.includes(item.id))
      return {
        ...base,
        menuIds: [...selected.map(item => item.id), ...hidden],
        writeMenuIds: [
          ...selected.filter(item => assignable(item) && row.writeMenuIds.includes(item.id)).map(item => item.id),
          ...hidden.filter(id => originalRole?.writeMenuIds.includes(id)),
        ],
      }
    }
    case 'departments': return { ...base, parentId: row.parentId, sort: row.sort }
    case 'menus': return { ...base, parentId: row.parentId, sort: row.sort, target: row.target }
    case 'dictionaries': return { ...base, items: row.items.map(item => ({ ...item, label: item.label.trim() })) }
  }
}

export function checkSort(sort: number) {
  return Number.isInteger(sort) && sort >= 0 && sort <= 9999
}

export const maxOptions = 100
export function newOption(count: number): Option {
  return { label: '', value: '', sort: (count + 1) * 10, enabled: true, color: 'blue' }
}

export function checkInitialOptions(items: Option[]) {
  if (items.length > maxOptions) return '单个字典最多 ' + maxOptions + ' 项。'
  for (const [index, item] of items.entries()) {
    const problem = checkOption(item, items.slice(0, index))
    if (problem) return '第 ' + (index + 1) + ' 项，' + problem
  }
  return ''
}

export function checkOption(option: Option, items: Option[], previous?: string) {
  if (!option.label.trim() || option.label.trim().length > 48) return '选项名称须为 1 到 48 个字符。'
  if (!keyPattern.test(option.value)) return keyHint
  if (!checkSort(option.sort)) return '排序须为 0 到 9999 的整数。'
  if (items.some(item => item.value === option.value && item.value !== previous)) return '当前字典已存在该编码。'
  return ''
}

export function previewImport(raw: string, section: 'users' | 'departments'): Entry[] {
  const { rows } = JSON.parse(raw)
  if (!Array.isArray(rows) || !rows.length || rows.length > 256) throw new Error('记录数须为 1 至 256')
  for (const row of rows) {
    if (typeof row?.id !== 'string' || typeof row.name !== 'string' || typeof row.enabled !== 'boolean'
      || checkIdentity(section, row)) throw new Error('记录字段无效')
    if (section === 'users' && (typeof row.departmentId !== 'string' || !Array.isArray(row.roleIds)
      || row.roleIds.some((role: unknown) => typeof role !== 'string'))) throw new Error('部门或角色无效')
    if (section === 'departments' && (typeof row.parentId !== 'string' || !checkSort(row.sort))) throw new Error('部门字段无效')
  }
  return rows
}
