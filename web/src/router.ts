import { createRouter, createWebHistory } from 'vue-router'
import type { RouterHistory, RouteLocationNormalized } from 'vue-router'
import type { Pinia } from 'pinia'
import { useWorkspace } from './stores/workspace'
import { isUuid } from './api/contracts'

/**
 * 目的：统一保护新路由与旧书签。
 * 约束：仅接受 UUID 与白名单查询；登录统一落列表。
 * 边界：无效资源不请求；导航不创建会话。
 */
export function safeDestination(to: RouteLocationNormalized, authenticated: boolean) {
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
export function createWorkspaceRouter(history: RouterHistory = createWebHistory(), pinia?: Pinia) {
  const router = createRouter({
    history,
    routes: [
      { path: '/login', name: 'login', component: () => import('./views/LoginView.vue') },
      { path: '/spaces', name: 'spaces', component: () => import('./views/SpacesView.vue') },
      { path: '/spaces/:kbId', name: 'detail', component: () => import('./views/SpaceDetailView.vue') },
      { path: '/spaces/:kbId/chat', name: 'chat', component: () => import('./views/WorkspaceView.vue') },
      { path: '/spaces/:kbId/history', name: 'history', component: () => import('./views/HistoryView.vue') },
      { path: '/spaces/:kbId/settings', name: 'settings', component: () => import('./views/SettingsView.vue') },
      ...['/', '/knowledge', '/knowledge/:kbId', '/knowledge/:kbId/sessions/:sessionId', '/settings', '/settings/:kbId']
        .map(path => ({ path, component: () => import('./views/SpacesView.vue') })),
      { path: '/:pathMatch(.*)*', redirect: '/spaces' },
    ],
    scrollBehavior: () => ({ top: 0 }),
  })
  router.beforeEach(to => safeDestination(to, useWorkspace(pinia).authenticated))
  return router
}
