import type { WorkspaceScope } from './auth'
import { emptyPage, unique } from './state'

export function createSpaceActions({ state, client, run, pagination }: WorkspaceScope) {
  const { kbId, spaces, spacesLoaded, space, accessBlocked, busy, errors, traceId } = state

  async function loadSpaces(more = false) {
    if (accessBlocked.value || busy.spaces || (more && (errors.spaces || !spaces.value.nextCursor))) return false
    pagination.moreSpaces = more
    const cursor = more ? spaces.value.nextCursor : null
    if (!more) spaces.value = emptyPage()
    return run('spaces', () => client.spaces(cursor), result => {
      spacesLoaded.value = true
      const items = more ? [...spaces.value.items, ...result.data.items] : result.data.items
      spaces.value = { ...result.data, items: unique(items, item => item.kbId) }
      traceId.value = result.traceId
    })
  }
  async function loadDetail() {
    if (accessBlocked.value || busy.detail) return false
    space.value = null
    return run('detail', () => client.space(kbId.value), result => { space.value = result.data; traceId.value = result.traceId })
  }

  return { loadSpaces, loadDetail }
}
