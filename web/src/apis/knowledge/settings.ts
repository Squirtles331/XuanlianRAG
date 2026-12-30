import type { HttpRequest } from '@/utils/http'
import { validSettings } from '@/utils/validation'
import { spacePath } from './paths'

const settingsPath = (kb: string) => `${spacePath(kb)}/retrieval-settings`

export function createSettingsApi(request: HttpRequest) {
  return {
    settings: (kb: string) => request(settingsPath(kb), value => validSettings(value, kb)),
    saveSettings: (kb: string, topK: number, expectedRevision: number) =>
      request(settingsPath(kb), value => validSettings(value, kb), 'PUT', { topK, expectedRevision }),
  }
}
