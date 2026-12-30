import type { RouteRecordRaw } from 'vue-router'
import { workspacePages } from '@/config/workbench'

const workspace = () => import('@/views/workbench/index.vue')
const access = () => import('@/views/login/AccessHelp.vue')

// 从固定业务清单生成静态路径。未知子页和非法参数仍由原有守卫处理。
export const workbenchRoutes: RouteRecordRaw[] = workspacePages.map(page => ({
  path: page.path, strict: true, sensitive: true,
  name: page.group + '-' + page.slug,
  component: page.kind === 'guest' ? access : workspace,
  meta: { guestHelp: page.kind === 'guest', title: page.title },
}))
