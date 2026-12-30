import type { Snapshot } from '@/api/system'

export const groups = [
  { label: '工作空间', icon: 'home', pages: [
    ['home','工作台','dashboard'], ['analytics','分析页','bar-chart'], ['inbox','消息中心','notification'], ['files','文件管理','folder'], ['profile','个人中心','user'],
  ] },
  { label: '租户中心', icon: 'user-group', pages: [
    ['tenants','租户管理','user-group'], ['plans','租户套餐','apps'],
  ] },
  { label: '系统管理', icon: 'settings', pages: [
    ['users','用户管理','user-group'], ['roles','角色管理','safe'], ['departments','部门管理','branch'],
    ['menus','菜单管理','menu'], ['dictionaries','字典管理','book'], ['settings','系统配置','settings'],
  ] },
  { label: '内容管理', icon: 'file', pages: [
    ['notices','通知公告','notification'], ['storage','存储配置','storage'], ['sms','短信配置','message'], ['mail','邮件配置','email'],
  ] },
  { label: '系统监控', icon: 'computer', pages: [
    ['online','在线用户','desktop'], ['logs','系统日志','history'], ['security','登录安全','lock'],
    ['accountPolicy','密码与登录配置','safe'], ['clients','客户端配置','computer'], ['smsLogs','短信日志','message'],
  ] },
  { label: '开发管理', icon: 'code', pages: [
    ['applications','应用管理','apps'], ['tasks','任务管理','schedule'], ['taskLogs','任务日志','file'], ['generator','代码生成','code'],
  ] },
] as const
export const pages = groups.flatMap(group => [...group.pages])
export type PageId = typeof pages[number][0]
export function visiblePages(view: Snapshot) {
  const byId = new Map(view.menus.map(menu => [menu.id, menu]))
  const targets = new Set<string>()
  for (const menu of view.menus) {
    let current = menu
    const visited = new Set<string>()
    while (current.enabled && current.parentId && !visited.has(current.id)) {
      visited.add(current.id)
      const parent = byId.get(current.parentId)
      if (!parent) break
      current = parent
    }
    if (!current.parentId && current.enabled && menu.target) targets.add(menu.target)
  }
  // 管理员也受套餐限制。组织页按服务端授权，其他模块仅在快照提供该模块时显示。
  return pages.filter(([key]) => {
    switch (key) {
      case 'home': case 'profile': return true
      case 'inbox': return !!view.notices
      case 'files': return !!view.files
      case 'analytics': return view.admin && !!view.monitor
      case 'tenants': case 'plans': return view.admin && !view.tenant && !!view.tenancy
      case 'accountPolicy': return view.admin && !!view.account?.policy
      case 'clients': return view.admin && !!view.clients
      case 'sms': case 'mail': return view.admin && !!view.channels?.[key]
      case 'smsLogs': return view.admin && !!view.smsLogs
      case 'online': case 'logs': case 'security': return view.admin
      case 'tasks': case 'taskLogs': return view.admin && !!view.tasks
      case 'notices': case 'storage': case 'applications': case 'generator':
        return view.admin && !!view[key]
      default: return view.admin ? view.writable.includes(key) : targets.has(key)
    }
  })
}
