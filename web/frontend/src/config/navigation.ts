import { isUuid } from '@/utils/validation'

export interface NavigationLink {
  path: string
  label: string
  icon: string
}

/** 桌面侧栏和移动抽屉共用相同链接，非法库编号不能进入导航。 */
export function workspaceLinks(kb: unknown): NavigationLink[] {
  const spaces = { path: '/spaces', label: '知识库', icon: '▤' }
  if (!isUuid(kb)) return [spaces]
  return [
    spaces,
    { path: `/spaces/${kb}`, label: '库详情', icon: '◇' },
    { path: `/spaces/${kb}/chat`, label: '问答', icon: '↗' },
    { path: `/spaces/${kb}/history`, label: '历史', icon: '◷' },
    { path: `/spaces/${kb}/settings`, label: '检索设置', icon: '☷' },
  ]
}
