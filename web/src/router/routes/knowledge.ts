import type { RouteRecordRaw } from 'vue-router'

const spaces = () => import('@/views/knowledge/spaces/index.vue')
const legacyPaths = ['/', '/knowledge', '/knowledge/:kbId', '/knowledge/:kbId/sessions/:sessionId', '/settings', '/settings/:kbId']

export const knowledgeRoutes: RouteRecordRaw[] = [
  { path: '/spaces', name: 'spaces', component: spaces },
  { path: '/spaces/:kbId', name: 'detail', component: () => import('@/views/knowledge/detail/index.vue') },
  { path: '/spaces/:kbId/chat', name: 'chat', component: () => import('@/views/knowledge/chat/index.vue') },
  { path: '/spaces/:kbId/history', name: 'history', component: () => import('@/views/knowledge/history/index.vue') },
  { path: '/spaces/:kbId/settings', name: 'settings', component: () => import('@/views/knowledge/settings/index.vue') },
  // 旧书签同样先经过身份守卫，再将地址替换为规范路由。
  ...legacyPaths.map(path => ({ path, component: spaces })),
]
