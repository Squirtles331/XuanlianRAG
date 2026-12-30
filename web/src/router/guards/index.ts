import type { RouteLocationNormalized } from 'vue-router'
import { isUuid } from '@/utils/validation'

/**
 * 目的：统一保护新路由与旧书签。
 * 约束：仅接受 UUID 与白名单查询；登录统一落列表。
 * 边界：无效资源不请求；导航不创建会话。
 */
export function safeDestination(to: RouteLocationNormalized, authenticated: boolean) {
  // 登录帮助仅展示公开说明，禁止从链接带入邮箱、密码、验证码或跳转地址。
  if (to.meta.guestHelp) {
    if (authenticated) return { path: '/spaces', replace: true }
    return to.hash || Object.keys(to.query).length ? { path: to.path, replace: true } : true
  }
  if (!authenticated) return to.path === '/login' && !Object.keys(to.query).length && !to.hash ? true : { path: '/login', replace: true }
  const kb = to.params.kbId
  const session = to.params.sessionId ?? (to.path.startsWith('/spaces/') && to.path.endsWith('/chat') ? to.query.sessionId : undefined)
  if ((kb !== undefined && !isUuid(kb)) || (session !== undefined && !isUuid(session))) return { path: '/spaces', replace: true }
  let path = to.path
  if (['/', '/login', '/knowledge', '/settings'].includes(path)) path = '/spaces'
  else if (path.startsWith('/knowledge/')) path = `/spaces/${kb}${session ? '/chat' : ''}`
  else if (path.startsWith('/settings/')) path = `/spaces/${kb}/settings`
  const query = path.endsWith('/chat') && session ? { sessionId: String(session) } : {}
  if (path !== to.path || to.hash || JSON.stringify(to.query) !== JSON.stringify(query)) return { path, query, replace: true }
  return true
}
