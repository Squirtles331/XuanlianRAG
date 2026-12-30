import type { WorkspaceScope } from './auth'
import { emptyPage, unique } from './state'

export function createSessionActions({ state, client, run, pagination }: WorkspaceScope) {
  const { kbId, sessions, pending, accessBlocked, busy, errors, traceId } = state

  async function loadSessions(more = false) {
    if (accessBlocked.value || busy.write || busy.sessions) return false
    if (more && (errors.sessions || !sessions.value.nextCursor)) return false
    pagination.moreSessions = more
    const cursor = more ? sessions.value.nextCursor : null
    if (!more) sessions.value = emptyPage()
    return run('sessions', () => client.sessions(kbId.value, cursor), result => {
      const items = more ? [...sessions.value.items, ...result.data.items] : result.data.items
      sessions.value = { ...result.data, items: unique(items, item => item.sessionId) }
      if (pending.value?.kind === 'session') pending.value.historyChecked = true
      traceId.value = result.traceId
    })
  }

  return { loadSessions }
}
