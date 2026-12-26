import { createRouter, createWebHistory } from 'vue-router'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/knowledge' },
    { path: '/knowledge', component: () => import('./views/SpacesView.vue') },
    { path: '/knowledge/:kbId', component: () => import('./views/WorkspaceView.vue') },
    { path: '/knowledge/:kbId/sessions/:sessionId', component: () => import('./views/WorkspaceView.vue') },
    { path: '/settings', component: () => import('./views/SettingsView.vue') },
    { path: '/settings/:kbId', component: () => import('./views/SettingsView.vue') },
    { path: '/:pathMatch(.*)*', redirect: '/knowledge' },
  ],
  scrollBehavior: () => ({ top: 0 }),
})
