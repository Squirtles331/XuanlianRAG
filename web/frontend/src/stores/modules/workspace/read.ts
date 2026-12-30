import type { WorkspaceScope } from './auth'
import type { ReadChannel } from './state'

export function createReadRetries(
  { state, retryLedger, retryScope }: WorkspaceScope,
  handlers: Record<ReadChannel, () => Promise<boolean>>,
) {
  const { authenticated, accessBlocked, busy, errors, readRetries, sessionId } = state

  function canRetryRead(channel: ReadChannel, now = Date.now()) {
    const error = errors[channel]
    return authenticated.value && !accessBlocked.value && !busy[channel] && !!error
      && !['UNAUTHENTICATED', 'FORBIDDEN', 'NOT_FOUND', 'BAD_REQUEST', 'PARAM_INVALID'].includes(error.code)
      && (readRetries[channel] ?? 0) < 1 && now >= error.retryAt
      && (!['messages', 'sessions'].includes(channel) || !busy.write)
      && (channel !== 'messages' || !!sessionId.value)
      && (error.code !== 'CAPACITY_LIMIT' || error.retryAt > 0)
  }
  async function retryRead(channel: ReadChannel) {
    if (!canRetryRead(channel)) return false
    readRetries[channel] = (readRetries[channel] ?? 0) + 1
    retryLedger.set(retryScope(channel), readRetries[channel]!)
    delete errors[channel]
    return handlers[channel]()
  }

  return { canRetryRead, retryRead }
}
