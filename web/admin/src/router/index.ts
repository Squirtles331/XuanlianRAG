import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { useAdmin } from '@/stores/admin'
import { pages, visiblePages } from './pages'

function pageComponent(key: string) {
  if (key === 'accountPolicy') return () => import('@/views/access/AccountPolicy.vue')
  if (key === 'analytics' || key === 'clients') return () => import('@/views/insights/index.vue')
  if (key === 'tenants' || key === 'plans') return () => import('@/views/tenancy/index.vue')
  if (['sms','mail','smsLogs'].includes(key)) return () => import('@/views/channels/index.vue')
  if (key === 'home') return () => import('@/views/Dashboard.vue')
  if (['settings','security'].includes(key)) return () => import('@/views/Configuration.vue')
  if (['online','logs'].includes(key)) return () => import('@/views/Monitor.vue')
  if (['users','roles','departments','menus','dictionaries'].includes(key)) return () => import('@/views/org/index.vue')
  if (['applications','tasks','taskLogs','generator'].includes(key)) return () => import('@/views/dev/index.vue')
  return () => import('@/views/content/index.vue')
}

const business: RouteRecordRaw[] = pages.map(([key, title]) => ({
  path: '/' + key, name: key, meta: { title }, component: pageComponent(key), props: { page: key },
}))
export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('@/views/Login.vue') },
    ...business, { path: '/:rest(.*)*', redirect: '/home' },
  ],
})
router.beforeEach(async (to, from) => {
  const admin = useAdmin()
  if (!admin.loggedIn) return to.name === 'login' && to.fullPath === '/login' ? true : '/login'
  if (to.name === 'login') return '/home'
  if (to.fullPath !== to.path) return to.path
  // 当前页权限已被刚返回的快照撤回。直接离开该页，避免重读触发重复导航。
  if (to.name === 'home' && !visiblePages(admin.view).some(([key]) => key === from.name)) return true
  if (from.name && from.name !== 'login' && to.name !== from.name && !await admin.refresh()) {
    return admin.loggedIn ? false : '/login'
  }
  return visiblePages(admin.view).some(([id]) => to.name === id) ? true : '/home'
})
