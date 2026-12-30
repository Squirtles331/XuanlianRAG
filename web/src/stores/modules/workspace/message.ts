import type { WorkspaceScope } from './auth'
import { emptyPage, unique } from './state'

export function createMessageActions({ state, client, run, pagination }: WorkspaceScope) {
  const { kbId, sessionId, messages, messageBack, accessBlocked, busy, errors, traceId } = state

  /**
   * 目的：分页每次仅发布当前服务端重新授权的消息页，撤权后不拼接旧来源。
   * 约束：只缓存不透明前页游标；旧正文在新请求发出前清除，失败不回填。
   * 边界：前后页、刷新、未知写入核查共用一次读取重试预算。
   */
  async function loadMessagePage(cursor: string | null, move: 'first' | 'next' | 'previous') {
    if (accessBlocked.value || !sessionId.value || busy.write || busy.messages) return false
    const previousCursor = pagination.cursor
    pagination.failedCursor = cursor; pagination.failedMove = move
    messages.value = emptyPage()
    return run('messages', () => client.messages(kbId.value, sessionId.value, cursor), result => {
      messages.value = { ...result.data, items: unique(result.data.items, item => item.messageId) }
      if (move === 'first') messageBack.value = []
      else if (move === 'next') messageBack.value.push(previousCursor)
      else messageBack.value.pop()
      pagination.cursor = cursor; traceId.value = result.traceId
    })
  }
  async function loadMessages(more = false) {
    if (more && (errors.messages || !messages.value.nextCursor)) return false
    return loadMessagePage(more ? messages.value.nextCursor : null, more ? 'next' : 'first')
  }
  async function previousMessages() {
    if (errors.messages || !messageBack.value.length) return false
    return loadMessagePage(messageBack.value[messageBack.value.length - 1] ?? null, 'previous')
  }

  return { loadMessages, previousMessages, loadMessagePage }
}
