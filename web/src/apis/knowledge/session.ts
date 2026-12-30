import type { HttpRequest } from '@/utils/http'
import { pageOf, validSession } from '@/utils/validation'
import { id, page, sessionsPath } from './paths'

export function createSessionApi(request: HttpRequest) {
  return {
    sessions: (kb: string, cursor?: string | null) =>
      request(sessionsPath(kb) + page(cursor), pageOf(value => validSession(value, kb))),
    createSession: (kb: string, key: string) =>
      request(sessionsPath(kb), value => validSession(value, kb), 'POST', {}, id(key)),
  }
}
