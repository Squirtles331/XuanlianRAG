import { createHttpClient } from '@/utils/http'
import { createMessageApi } from './message'
import { createSessionApi } from './session'
import { createSettingsApi } from './settings'
import { createSpaceApi } from './space'

/** 八项操作共享同一凭据和请求代次，页面只能调用已定义的知识库接口。 */
export function createClient(...options: Parameters<typeof createHttpClient>) {
  const { authenticate, clear, cancel, request } = createHttpClient(...options)
  return {
    authenticate, clear, cancel,
    ...createSpaceApi(request),
    ...createSessionApi(request),
    ...createMessageApi(request),
    ...createSettingsApi(request),
  }
}
