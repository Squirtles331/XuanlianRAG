import { asApiError, isAbort, type ApiError } from '@/utils/http'
import type { Channel, WorkspaceState } from './state'

export function createRequestRunner(
  { epoch, busy, errors }: WorkspaceState,
  onFailure: (channel: Channel, error: ApiError, settingsWrite: boolean) => void,
) {
  const sequences: Partial<Record<Channel, number>> = {}

  /**
   * 目的：同一页面内也按请求顺序提交列表结果，防止旧历史遮盖新写入。
   * 约束：读写互斥是第一层保护；独立序号使已失效响应及 finally 无权改状态。
   * 边界：权限失效统一撤销未决请求，只有重新进入并核验资源才能恢复操作。
   */
  function invalidate(channel: Channel) {
    sequences[channel] = (sequences[channel] ?? 0) + 1
    busy[channel] = false
  }

  async function run<T>(
    channel: Channel, action: () => Promise<T>, apply: (value: T) => void, settingsWrite = false,
  ): Promise<boolean> {
    if (busy[channel]) return false
    const started = epoch.value
    const sequence = (sequences[channel] ?? 0) + 1
    sequences[channel] = sequence
    const current = () => started === epoch.value && sequence === sequences[channel]
    busy[channel] = true; delete errors[channel]
    try {
      const result = await action()
      if (!current()) return false
      apply(result)
      return true
    } catch (error) {
      if (current() && !isAbort(error)) {
        const failure = asApiError(error)
        errors[channel] = failure
        onFailure(channel, failure, settingsWrite)
      }
      return false
    } finally {
      if (current()) busy[channel] = false
    }
  }
  return { run, invalidate }
}
