import { defineStore } from 'pinia'
import { createWorkspaceScope } from './auth'
import { createMessageActions } from './message'
import { createReadRetries } from './read'
import { createSessionActions } from './session'
import { createSettingsActions } from './settings'
import { createSpaceActions } from './space'
import { createWorkspaceState } from './state'
import { createWriteActions } from './write'

export type { PendingWrite, ReadChannel } from './state'

/**
 * 目的：协调页面作用域、真实服务端数据和有限手动恢复。
 * 约束：凭据留在 client 闭包；任何身份/库/会话切换都取消请求并清空旧视图。
 * 边界：只有响应完整校验且代次匹配才发布状态；失败不制造历史或保存成功。
 */
export const useWorkspace = defineStore('workspace', () => {
  const state = createWorkspaceState()
  const scope = createWorkspaceScope(state)
  const { auth, pagination } = scope
  const { loadSpaces, loadDetail } = createSpaceActions(scope)
  const { loadSessions } = createSessionActions(scope)
  const { loadMessages, previousMessages, loadMessagePage } = createMessageActions(scope)
  const settings = createSettingsActions(scope)
  const retries = createReadRetries(scope, {
    spaces: () => loadSpaces(pagination.moreSpaces),
    detail: loadDetail,
    sessions: () => loadSessions(pagination.moreSessions),
    messages: () => loadMessagePage(pagination.failedCursor, pagination.failedMove),
    settings: () => settings.loadSettings(true),
  })
  const writes = createWriteActions(scope, { loadMessages, loadSessions, retryRead: retries.retryRead })

  return {
    ...state, ...auth, ...settings, ...retries, ...writes,
    loadSpaces, loadDetail, loadSessions, loadMessages, previousMessages,
  }
})
