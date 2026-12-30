import { createPinia } from 'pinia'

/** 应用与独立宿主各自创建 Pinia，避免复用其他实例的身份或工作区状态。 */
export function createWorkspacePinia() {
  return createPinia()
}
