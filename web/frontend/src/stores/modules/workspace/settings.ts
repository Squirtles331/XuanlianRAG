import { computed } from 'vue'
import type { Settings } from '@/types/knowledge'
import { parseTopK } from '@/utils/validation'
import type { WorkspaceScope } from './auth'

export function createSettingsActions({ state, client, run }: WorkspaceScope) {
  const {
    accessBlocked, busy, epoch, errors, kbId, space, settings, draftTopK,
    settingsNeedsRead, settingsWriteFailed, notice, traceId,
  } = state

  async function loadSettings(preserveDraft = false) {
    if (accessBlocked.value || busy.settings) return false
    const started = epoch.value
    notice.value = ''
    settingsNeedsRead.value = true
    settings.value = null
    const ok = await run('settings', () => client.settings(kbId.value), result => {
      settings.value = result.data
      if (!preserveDraft) draftTopK.value = String(result.data.topK)
      settingsNeedsRead.value = false; traceId.value = result.traceId
      notice.value = `已读取当前已保存值：Top K ${result.data.topK}，设置版本 ${result.data.revision}。`
        + (draftTopK.value !== String(result.data.topK) ? '草稿已保留，请比较后决定是否保存。' : '')
    })
    if (!ok && started === epoch.value) notice.value = accessBlocked.value
      ? '当前设置值未确认，请返回授权列表重新选择。'
      : '当前设置值未确认。草稿已保留，请重新读取。'
    return ok
  }
  const dirtySettings = computed(() =>
    draftTopK.value !== '' && (!settings.value || draftTopK.value !== String(settings.value.topK)),
  )

  /** 成功回执与重新读取的值、版本都匹配后，才允许页面离开。 */
  async function saveSettings() {
    const topK = parseTopK(draftTopK.value)
    if (accessBlocked.value || !space.value?.canConfigure || space.value.status !== 'AVAILABLE') return false
    if (topK === null || !settings.value || settingsNeedsRead.value || !dirtySettings.value || busy.settings) return false
    const started = epoch.value
    const previous = settings.value
    notice.value = ''; settingsWriteFailed.value = false
    let receipt: Settings | null = null
    const ok = await run('settings', () => client.saveSettings(kbId.value, topK, previous.revision), result => {
      receipt = result.data; traceId.value = result.traceId
    }, true)
    if (started !== epoch.value) return false
    if (!ok) {
      settingsWriteFailed.value = true
      settingsNeedsRead.value = true
      if (errors.settings?.code === 'REVISION_CONFLICT') notice.value = '草稿已保留，请先重新读取当前值，再比较并决定是否保存。'
      else notice.value = '保存结果待确认，请先重新读取；不会自动重复写入。'
      return false
    }
    settingsNeedsRead.value = true
    const confirmed = await loadSettings(true)
    if (started !== epoch.value) return false
    const saved = receipt as Settings | null
    const matches = confirmed && saved?.topK === topK && saved.revision === previous.revision + 1
      && settings.value?.topK === saved.topK && settings.value.revision === saved.revision
    if (matches) {
      draftTopK.value = String(topK)
      notice.value = '已保存并回读确认；后续该知识库检索将读取此设置。'
    } else notice.value = confirmed ? '保存后设置又发生变化。已展示当前服务端值，请比较草稿。' : '保存已返回，但回读失败；生效值待确认，请重新读取。'
    return !!matches
  }

  return { loadSettings, saveSettings, dirtySettings }
}
