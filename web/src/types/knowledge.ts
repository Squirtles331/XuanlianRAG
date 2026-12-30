export type { Page, Result } from './common'

export interface Space { kbId: string; name: string; status: 'AVAILABLE' | 'UNAVAILABLE'; canAsk: boolean; canConfigure: boolean }
export interface Session { sessionId: string; kbId: string; createdAt: string }
export interface Settings { kbId: string; topK: number; revision: number }
export interface Source { documentId: string; documentVersion: number; chunkId: string; locator: string }
export interface Segment { text: string; source: Source }
export interface Message {
  messageId: string; sessionId: string; kbId: string; createdAt: string; question: string
  answerMode: 'EXTRACTIVE'; resultStatus: 'ANSWERED' | 'NO_RESULTS'
  appliedTopK: number; settingsRevision: number; segments: Segment[]
}
