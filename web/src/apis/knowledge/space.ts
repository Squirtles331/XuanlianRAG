import type { Space } from '@/types/knowledge'
import type { HttpRequest } from '@/utils/http'
import { pageOf, validSpace } from '@/utils/validation'
import { page, ROOT, spacePath } from './paths'

export function createSpaceApi(request: HttpRequest) {
  return {
    spaces: (cursor?: string | null) => request(ROOT + page(cursor), pageOf(validSpace)),
    space: (kb: string) => request(spacePath(kb), (value): value is Space => validSpace(value) && value.kbId === kb),
  }
}
