export interface Policy {
  minLength: number
  validityDays: number
  history: number
  maxFailures: number
  lockSeconds: number
  captcha: boolean
}
export interface AccountView {
  username: string
  configured: boolean
  expiresAt: string
  minLength: number
  history: number
  policy: Policy | null
}

export const limits = [
  ['minLength', '最短密码长度', 10, 64, '位', '须同时包含字母和数字'],
  ['validityDays', '密码有效期', 1, 365, '天', '到期后，登录时需设置新密码'],
  ['history', '禁止重复次数', 1, 5, '次', '包含当前使用的密码'],
  ['maxFailures', '连续密码错误次数', 3, 10, '次', '达到上限后暂时锁定账号'],
  ['lockSeconds', '账号锁定时长', 10, 900, '秒', '仅影响连续输错密码的账号'],
] as const

export function validPolicy(form: Policy) {
  return limits.every(([key, , min, max]) => Number.isInteger(form[key]) && form[key] >= min && form[key] <= max)
}

export function validPassword(value: string, minLength: number) {
  return [...value].length >= minLength && value.length <= 128 && !/[\s\p{Cc}]/u.test(value)
    && /\p{L}/u.test(value) && /\p{Nd}/u.test(value)
}

export const usernameHint = '3 至 32 位，以小写字母开头，可使用小写字母、数字、点、短横线和下划线。'
export function passwordError(input: { username: string; current: string; replacement: string; confirm: string },
  options: { owner: boolean; requireCurrent: boolean; minLength: number }) {
  const { username, current, replacement, confirm } = input
  if (!/^[a-z][a-z0-9_.-]{2,31}$/.test(username)) return usernameHint
  if (!options.owner && username === 'admin') return 'admin 仅供管理员使用。'
  if (options.requireCurrent && !current) return '请填写当前密码。'
  if (!validPassword(replacement, options.minLength)) {
    return '密码长度为 ' + options.minLength + ' 至 128 位，须同时包含字母和数字，不能含空白或控制字符。'
  }
  return replacement === confirm ? '' : '两次输入的密码不一致。'
}

export const scopes = {
  ALL: '全部数据', SELF: '仅本人', DEPARTMENT: '本部门', TREE: '本部门及下级', CUSTOM: '自定义部门',
}
export interface RoleRule {
  scope: keyof typeof scopes
  departments: string[]
  actions: string[]
}

export const actionGroups = [
  { target: 'dictionaries', label: '字典操作', choices: [
    ['dictionaries.create', '新增字典'], ['dictionaries.edit', '编辑字典'], ['dictionaries.delete', '删除字典'],
  ] },
  { target: 'settings', label: '站点操作', choices: [
    ['settings.edit', '编辑配置'], ['settings.reset', '恢复配置'], ['branding.edit', '编辑外观'], ['branding.reset', '恢复外观'],
  ] },
]

export function draftAccess(previousRule?: RoleRule): RoleRule {
  return {
    scope: previousRule?.scope ?? 'ALL',
    departments: [...(previousRule?.departments ?? [])],
    actions: previousRule ? [...previousRule.actions] : actionGroups.flatMap(group => group.choices.map(([key]) => key)),
  }
}

export function editableActions(menus: { id: string; target: string }[], entry: { menuIds: string[]; writeMenuIds: string[] }) {
  return actionGroups.filter(group => menus.some(menu => menu.target === group.target
    && entry.menuIds.includes(menu.id) && entry.writeMenuIds.includes(menu.id)))
}

export function roleAccess(rule: RoleRule, groups: typeof actionGroups, retained: string[] = []): RoleRule {
  const allowed = groups.flatMap(group => group.choices.map(([key]) => key))
  return {
    scope: rule.scope, departments: rule.scope === 'CUSTOM' ? rule.departments : [],
    actions: [...new Set([...rule.actions.filter(key => allowed.includes(key)), ...retained])],
  }
}

// 对套餐不可见的写菜单，编辑名称或数据范围时须原样保留它已有的细粒度操作。
export function hiddenActions(writeMenuIds: string[], visible: { id: string }[], features: string[], previous?: RoleRule) {
  if (writeMenuIds.every(id => visible.some(menu => menu.id === id))) return []
  return actionGroups.filter(group => !features.includes(group.target))
    .flatMap(group => group.choices.map(([key]) => key))
    .filter(key => !previous || previous.actions.includes(key))
}
