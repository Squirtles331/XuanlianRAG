import type { FileItem } from './model'

export const categories = ['文件夹', '图片', '文档', '音视频', '其他'] as const
type Category = typeof categories[number]

export function fileType(item: Pick<FileItem, 'folder' | 'name'>): Category {
  if (item.folder) return '文件夹'
  const ext = item.name.toLowerCase().split('.').at(-1)!
  if (['png', 'jpeg', 'jpg', 'gif', 'webp'].includes(ext)) return '图片'
  if (['wav', 'mp3', 'mp4', 'webm'].includes(ext)) return '音视频'
  if (['txt', 'md', 'csv', 'tsv', 'pdf', 'log', 'json', 'yaml', 'yml', 'docx', 'xlsx', 'pptx'].includes(ext)) return '文档'
  return '其他'
}

// 目录项的 size 已包含递归统计，逐个文件累加，避免重复计算子目录容量。
export function folderStats(items: FileItem[], folderId: string) {
  const children = new Map<string, FileItem[]>()
  for (const item of items) {
    if (item.deleted) continue
    const rows = children.get(item.parentId) ?? []
    rows.push(item)
    children.set(item.parentId, rows)
  }
  const summary = new Map(categories.map(label => [label, { label, count: 0, bytes: 0 }]))
  const folders = new Set([folderId])
  for (const id of folders) {
    for (const row of children.get(id) ?? []) {
      const group = summary.get(fileType(row))!
      group.count++
      if (row.folder) folders.add(row.id)
      else group.bytes += row.size
    }
  }
  return Array.from(summary.values())
}

export interface UploadProgress {
  id: string
  partSize: number
  totalParts: number
  received: number[]
  receivedBytes: number
  expiresAt: string
}

export const directLimit = 12 * 1024

export function missingParts(info: UploadProgress, size: number) {
  if (info.partSize !== directLimit || info.totalParts !== Math.ceil(size / info.partSize)) throw new Error('分片大小不匹配')
  return Array.from({ length: info.totalParts }, (_, index) => index).filter(index => !info.received.includes(index))
}

export async function fileDigest(data: ArrayBuffer) {
  const hash = await crypto.subtle.digest('SHA-256', data)
  return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('')
}
