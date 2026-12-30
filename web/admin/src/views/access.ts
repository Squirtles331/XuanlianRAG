import type { Snapshot } from '@/api/system'
import type { Branch } from './org/model'

export type LoginPolicy = NonNullable<Snapshot['account']['policy']>
export const policyFields = [
  { key: 'minLength', label: '最短密码长度', min: 10, max: 64, unit: '位', help: '必须同时包含字母和数字' },
  { key: 'validityDays', label: '密码有效期', min: 1, max: 365, unit: '天', help: '密码过期后须先修改再登录' },
  { key: 'history', label: '禁止重复次数', min: 1, max: 5, unit: '次', help: '包括当前密码' },
  { key: 'maxFailures', label: '连续密码错误次数', min: 3, max: 10, unit: '次', help: '达到上限时锁定该账号' },
  { key: 'lockSeconds', label: '账号锁定时长', min: 10, max: 900, unit: '秒', help: '时限结束后可重新登录' },
] as const

export function validPolicy(policy: LoginPolicy) {
  return policyFields.every(({ key, min, max }) =>
    Number.isInteger(policy[key]) && policy[key] >= min && policy[key] <= max)
}

export const usernameHint = '3 至 32 位，以小写字母开头，可使用小写字母、数字、点、短横线和下划线。'
export function passwordError(input: { username: string; current: string; replacement: string; confirm: string },
  options: { owner: boolean; requireCurrent: boolean; minLength: number }) {
  const { username, current, replacement, confirm } = input
  if (!/^[a-z][a-z0-9_.-]{2,31}$/.test(username)) return usernameHint
  if (!options.owner && username === 'admin') return 'admin 仅供管理员使用。'
  if (options.requireCurrent && !current) return '请填写当前密码。'
  if (Array.from(replacement).length < options.minLength || replacement.length > 128 ||
    /[\s\p{Cc}]/u.test(replacement) || !/\p{L}/u.test(replacement) || !/\p{Nd}/u.test(replacement)) {
    return '密码长度为 ' + options.minLength + ' 至 128 位，须同时包含字母和数字，不能含空白或控制字符。'
  }
  return replacement === confirm ? '' : '两次输入的密码不一致。'
}

export const scopeLabels: Record<string, string> = {
  ALL: '全部数据', SELF: '仅本人', DEPARTMENT: '本部门', TREE: '本部门及下级', CUSTOM: '自定义部门',
}
const actionGroups = [
  {
    target: 'dictionaries', label: '字典操作',
    items: [['dictionaries.create', '新增字典'], ['dictionaries.edit', '编辑字典'], ['dictionaries.delete', '删除字典']],
  },
  {
    target: 'settings', label: '站点操作',
    items: [['settings.edit', '编辑配置'], ['settings.reset', '恢复配置'], ['branding.edit', '编辑外观'], ['branding.reset', '恢复外观']],
  },
] as const
type Access = Snapshot['roleAccess'][string]
export function draftAccess(saved?: Access): Access {
  return {
    scope: saved?.scope ?? 'ALL',
    departments: [...(saved?.departments ?? [])],
    actions: saved ? [...saved.actions] : actionGroups.flatMap(group => group.items.map(([key]) => key)),
  }
}
export function availableGroups(menus: Branch[], role: { menuIds: string[]; writeMenuIds: string[] }) {
  return actionGroups.filter(({ target }) => menus.some(menu =>
    menu.target === target && role.menuIds.includes(menu.id) && role.writeMenuIds.includes(menu.id)))
}

// 只提交仍获授权菜单的操作，切换范围时不带出原有的部门选择。
export function grantedAccess(rule: Access, groups: ReturnType<typeof availableGroups>): Access {
  return {
    scope: rule.scope,
    departments: rule.scope === 'CUSTOM' ? [...rule.departments] : [],
    actions: groups.flatMap(group => group.items.map(([key]) => key)).filter(key => rule.actions.includes(key)),
  }
}
