import { createRouter, createWebHashHistory, type RouteRecordRaw } from 'vue-router'
import { useAdmin } from '@/stores/admin'
import { pages, visiblePages } from './pages'

function pageComponent(key: string) {
  if (['plans','tenants'].includes(key)) return () => import('@/views/Tenancy.vue')
  if (['mail','sms'].includes(key)) return () => import('@/views/Channels.vue')
  if (key === 'smsLogs') return () => import('@/views/SmsLogs.vue')
  if (key === 'analytics') return () => import('@/views/Analytics.vue')
  if (key === 'clients') return () => import('@/views/Clients.vue')
  if (key === 'accountPolicy') return () => import('@/views/AccountPolicy.vue')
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
