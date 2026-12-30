import { ApiError } from '@/utils/http'
import { isUuid } from '@/utils/validation'

export const ROOT = '/api/v1/kb/knowledge-spaces'

export function id(value: string) {
  if (!isUuid(value)) throw new ApiError('BAD_REQUEST')
  return value
}

export const spacePath = (kb: string) => `${ROOT}/${id(kb)}`
export const sessionsPath = (kb: string) => `${spacePath(kb)}/sessions`
export const page = (cursor?: string | null) => `?limit=20${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`
