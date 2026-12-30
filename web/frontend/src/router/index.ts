import { createRouter, createWebHistory } from 'vue-router'
import type { RouterHistory } from 'vue-router'
import type { Pinia } from 'pinia'
import { useWorkspace } from '@/stores/modules/workspace'
import { safeDestination } from './guards'
import { workbenchRoutes } from './routes/workbench'
import { knowledgeRoutes } from './routes/knowledge'

export function createWorkspaceRouter(history: RouterHistory = createWebHistory(), pinia?: Pinia) {
  const router = createRouter({
    history,
    routes: [
      { path: '/login', name: 'login', component: () => import('@/views/login/index.vue') },
      ...knowledgeRoutes,
      ...workbenchRoutes,
      { path: '/:pathMatch(.*)*', redirect: '/spaces' },
    ],
    scrollBehavior: () => ({ top: 0 }),
  })
  router.beforeEach(to => safeDestination(to, useWorkspace(pinia).authenticated))
  return router
}
