import type { Attachment, FileItem } from './model'

export type Preview = Omit<Attachment, 'preview'> & {
  preview: Attachment['preview'] | 'jpeg' | 'office' | 'wav' | 'mp4' | 'pdf'
  officeText?: string
}

export interface Progress {
  id: string
  partSize: number
  totalParts: number
  received: number[]
  receivedBytes: number
  expiresAt: string
}

export const directLimit = 12 * 1024
export const categories = ['文件夹', '文档', '图片', '音视频', '其他'] as const

export function category(row: FileItem) {
  if (row.folder) return '文件夹'
  const ext = row.name.toLowerCase().split('.').at(-1) || ''
  if (['png', 'jpeg', 'jpg', 'gif', 'webp'].includes(ext)) return '图片'
  if (['wav', 'mp3', 'mp4', 'webm'].includes(ext)) return '音视频'
  if (['txt', 'md', 'csv', 'tsv', 'pdf', 'log', 'json', 'yaml', 'yml', 'docx', 'xlsx', 'pptx'].includes(ext)) return '文档'
  return '其他'
}

// 只从当前授权快照计算目录小计，忽略回收站和搜索条件。
export function folderStats(items: FileItem[], id: string) {
  const rows = categories.map(label => ({ label, count: 0, bytes: 0 }))
  const groups = new Map(rows.map(item => [item.label, item]))
  const children = new Map<string, FileItem[]>()
  for (const item of items) {
    if (item.deleted) continue
    const list = children.get(item.parentId) || []
    list.push(item)
    children.set(item.parentId, list)
  }
  const pending = new Set([id])
  for (const parent of pending) {
    for (const child of children.get(parent) || []) {
      const group = groups.get(category(child))!
      group.count++
      if (child.folder) pending.add(child.id)
      else group.bytes += child.size
    }
  }
  return rows
}

export async function digest(bytes: Uint8Array<ArrayBuffer>) {
  const hash = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('')
}
