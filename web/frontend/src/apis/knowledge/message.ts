import type { HttpRequest } from '@/utils/http'
import { pageOf, validMessage } from '@/utils/validation'
import { id, page, sessionsPath } from './paths'

const messagesPath = (kb: string, session: string) => `${sessionsPath(kb)}/${id(session)}/messages`

export function createMessageApi(request: HttpRequest) {
  return {
    messages: (kb: string, session: string, cursor?: string | null) =>
      request(messagesPath(kb, session) + page(cursor), pageOf(value => validMessage(value, kb, session))),
    ask: (kb: string, session: string, question: string, key: string) =>
      request(messagesPath(kb, session), value => validMessage(value, kb, session), 'POST', { question }, id(key)),
  }
}
