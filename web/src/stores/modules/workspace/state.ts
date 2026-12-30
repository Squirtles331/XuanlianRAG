import { reactive, ref } from 'vue'
import type { Message, Page, Session, Settings, Space } from '@/types/knowledge'
import type { ApiError } from '@/utils/http'

export type BlockedWriteState = 'unknown' | 'capacity' | 'in-progress' | 'invalid' | 'temporary-protected'
export type Channel = 'auth' | 'spaces' | 'detail' | 'sessions' | 'messages' | 'write' | 'settings'
export type ReadChannel = Exclude<Channel, 'auth' | 'write'>
export interface PendingWrite {
  kind: 'session' | 'question'
  key: string
  kbId: string
  sessionId: string
  question: string
  retries: number
  historyChecked: boolean
  notSubmittedConfirmed: boolean
}

export const unique = <T>(items: T[], key: (item: T) => string) => [...new Map(items.map(item => [key(item), item])).values()]
export const emptyPage = <T>(): Page<T> => ({ items: [], nextCursor: null })

/** 每个工作区只创建一组响应式引用。密钥、请求控制器和私有重试记录不进入 Pinia。 */
export function createWorkspaceState() {
  return {
    authenticated: ref(false),
    authError: ref<ApiError | null>(null),
    accessBlocked: ref(false),
    epoch: ref(0),
    kbId: ref(''),
    sessionId: ref(''),

    spacesLoaded: ref(false),
    spaces: ref(emptyPage<Space>()),
    space: ref<Space | null>(null),
    sessions: ref(emptyPage<Session>()),
    messages: ref(emptyPage<Message>()),
    messageBack: ref<(string | null)[]>([]),

    settings: ref<Settings | null>(null),
    draftTopK: ref(''),
    settingsNeedsRead: ref(false),
    settingsWriteFailed: ref(false),

    question: ref(''),
    pending: ref<PendingWrite | null>(null),
    pendingWriteState: ref<BlockedWriteState | 'temporary' | 'rejected'>('unknown'),
    validatingWrite: ref(false),
    notice: ref(''),
    traceId: ref(''),
    busy: reactive<Partial<Record<Channel, boolean>>>({}),
    errors: reactive<Partial<Record<Channel, ApiError>>>({}),
    readRetries: reactive<Partial<Record<Channel, number>>>({}),
  }
}

export type WorkspaceState = ReturnType<typeof createWorkspaceState>
