export interface FileItem {
  id: string
  name: string
  parentId: string
  folder: boolean
  deleted: boolean
  size: number
  updatedAt: string
}

export interface FileView {
  items: FileItem[]
  usedBytes: number
  quotaBytes: number
  maxFileBytes: number
  uploadEnabled: boolean
  folderCount: number
  fileCount: number
  trashCount: number
}

export interface Attachment {
  name: string
  content: string
  preview: 'none' | 'text' | 'png' | 'jpeg' | 'pdf' | 'office' | 'wav' | 'mp4'
  officeText?: string
}

export interface StorageSettings {
  uploadEnabled: boolean
  maxFileKiB: number
  quotaKiB: number
}

export interface Profile {
  nickname: string
  email: string
  phone: string
  avatar: string
}

export interface NoticeForm {
  title: string
  content: string
  allUsers: boolean
  userIds: string[]
  published: boolean
  publishAt: string
  pinned: boolean
  popup: boolean
}

export interface Notice extends NoticeForm { id: string }

export interface InboxMessage extends Omit<Notice, 'allUsers' | 'userIds' | 'published'> {
  read: boolean
}

export type Schedule = 'draft' | 'now' | 'later'

export function formatSize(bytes: number) {
  return bytes < 1024 ? bytes + ' B' : (bytes / 1024).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + ' KiB'
}

export function listItems(items: FileItem[], folder: string, trash: boolean, keyword: string) {
  const term = keyword.trim().toLowerCase()
  return items.filter(item =>
    item.deleted === trash && (trash || item.parentId === folder) && item.name.toLowerCase().includes(term),
  ).sort((a, b) => Number(b.folder) - Number(a.folder) || a.name.localeCompare(b.name, 'zh-CN', { numeric: true }))
}

export function validName(name: string) {
  const key = name.normalize('NFKC')
  return !!key && Array.from(name).length <= 120 && key === key.trim() &&
    !key.endsWith('.') && !/[\\/:*?"<>|\p{Cc}\p{Cf}\u2028\u2029]/u.test(key) &&
    !/^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$/i.test(key)
}

export function uploadError(file: Pick<File, 'size' | 'name'>, files: FileView) {
  if (!files.uploadEnabled) return '管理员已暂停文件上传'
  if (!validName(file.name)) return '文件名不符合要求，请重命名后再上传'
  if (!file.size) return '不能上传空文件'
  if (file.size > files.maxFileBytes) return '文件超过单文件大小上限'
  if (file.size > files.quotaBytes - files.usedBytes) return '剩余空间不足，请先清理回收站'
  return ''
}

// 每块字节数是 3 的倍数，避免中间块产生 Base64 填充或一次展开大文件导致栈溢出。
export function encodeFile(bytes: Uint8Array) {
  const step = 3 * 4096
  let encoded = ''
  for (let i = 0; i < bytes.length; i += step) {
    encoded += btoa(String.fromCharCode(...bytes.subarray(i, i + step)))
  }
  return encoded
}

export function decodeFile(content: string) {
  return Uint8Array.from(atob(content), ch => ch.charCodeAt(0))
}

export function validStorage({ maxFileKiB: max, quotaKiB: quota }: StorageSettings) {
  return Number.isInteger(max) && Number.isInteger(quota) && max >= 1 && max <= 320 && quota >= max && quota <= 512
}

export function profileError({ email, phone }: Profile) {
  if (email && (email.length > 100 || email.includes('..') || !/^[a-z0-9_+.-]+@[a-z0-9.-]+\.[a-z]{2,24}$/i.test(email))) {
    return '请填写有效的邮箱地址'
  }
  if (phone && !/^\+?[0-9]{6,20}$/.test(phone)) return '电话应为 6 至 20 位数字，可带加号前缀'
  return ''
}

export function formatTime(iso: string) {
  return iso ? new Date(iso).toLocaleString('zh-CN', {
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
  }) : '—'
}

export function localInput(iso: string) {
  if (!iso) return ''
  const date = new Date(iso)
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}

export function noticePhase(row: NoticeForm, now = Date.now()) {
  if (!row.published) return '草稿'
  return Date.parse(row.publishAt) > now ? '待发布' : '已发布'
}

export function newNotice(row?: Notice): NoticeForm {
  return {
    title: row?.title ?? '', content: row?.content ?? '', allUsers: row?.allUsers ?? true,
    userIds: row ? [...row.userIds] : [], published: row?.published ?? false,
    publishAt: row?.publishAt ?? '', pinned: row?.pinned ?? false, popup: row?.popup ?? false,
  }
}

export function noticePayload(source: NoticeForm, mode: Schedule, local: string, now = Date.now()): NoticeForm {
  const title = source.title.trim()
  const content = source.content.replace(/\r\n?/g, '\n').trim()
  const userIds = source.allUsers ? [] : [...source.userIds]
  if (!title || !content) throw new Error('请填写公告标题和正文')
  if (!source.allUsers && !userIds.length) throw new Error('请至少选择一名接收人')
  let publishAt = ''
  if (mode === 'later') {
    // 保留原始时间精度。只改置顶、弹窗时不能重排投递时间、清空历史已读回执。
    const when = new Date(local === localInput(source.publishAt) ? source.publishAt : local)
    if (!(when.getTime() > now)) throw new Error('定时发布请选择未来时间')
    publishAt = local === localInput(source.publishAt) ? source.publishAt : when.toISOString()
  } else if (mode === 'now' && noticePhase(source, now) === '已发布') {
    publishAt = source.publishAt
  }
  return { title, content, allUsers: source.allUsers, userIds, published: mode !== 'draft', publishAt,
    pinned: source.pinned, popup: source.popup }
}
