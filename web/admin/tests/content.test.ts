import { describe, expect, it } from 'vitest'
import {
  encodeFile, decodeFile, formatSize, listItems, localInput, newNotice, noticePayload,
  noticePhase, profileError, uploadError, validName, validStorage,
  type FileItem, type FileView, type Notice,
} from '../src/views/content/model'

describe('个人文件与存储边界', () => {
  const directory: FileItem = {
    id: 'folder', parentId: '', folder: true, name: '研发', deleted: false, updatedAt: '', size: 100,
  }
  const report = { ...directory, id: 'report', name: '2026.txt', folder: false }
  const nested = { ...report, id: 'nested', parentId: directory.id, name: 'A.txt' }
  const trash = { ...report, id: 'trash', parentId: directory.id, name: 'deleted.txt', deleted: true }
  const files: FileView = {
    items: [report, nested, trash, directory], usedBytes: 300, quotaBytes: 512, maxFileBytes: 256,
    uploadEnabled: true, fileCount: 2, folderCount: 1, trashCount: 1,
  }
  it('仅列出当前层级，文件夹排在文件前，不改写原快照', () => {
    expect(listItems(files.items, '', false, '')).toEqual([directory, report])
    expect(files.items[0]).toBe(report)
    expect(listItems(files.items, directory.id, false, ' a.TXT ')).toEqual([nested])
    expect(listItems(files.items, '', true, '')).toEqual([trash])
    expect(listItems(files.items, '', false, 'deleted')).toEqual([])
  })
  it.each(['', '../abc', 'AUX.csv', 'nul', 'con', 'com1.txt', 'A\u202etxt', ' 研发', 'x.', 'a／b', 'a'.repeat(121)])(
    '拒绝非法名称 %s', name => expect(validName(name)).toBe(false),
  )
  it('明确区分容量、上传策略和单文件限制', () => {
    const file = { name: '工作记录.txt', size: 212 }
    expect(uploadError(file, files)).toBe('')
    expect(uploadError({ ...file, size: 0 }, files)).toContain('空文件')
    expect(uploadError({ ...file, size: 213 }, files)).toContain('剩余')
    expect(uploadError({ ...file, size: 257 }, files)).toContain('单文件')
    expect(uploadError(file, { ...files, uploadEnabled: false })).toContain('暂停')
    expect(formatSize(1023)).toBe('1023 B')
    expect(formatSize(1536)).toBe('1.5 KiB')
  })
  it('分块 Base64 编码在块边界和最大上传长度保持原始字节', () => {
    for (const length of [1, 12287, 12288, 12289, 320 * 1024]) {
      const bytes = Uint8Array.from({ length }, (_, i) => i % 256)
      const base64 = encodeFile(bytes)
      expect(base64).toBe(Buffer.from(bytes).toString('base64'))
      expect(Buffer.from(decodeFile(base64)).equals(bytes)).toBe(true)
    }
  })
  it('配额上限和单文件上限与存储配置一致', () => {
    const settings = { uploadEnabled: true, maxFileKiB: 320, quotaKiB: 512 }
    expect(validStorage(settings)).toBe(true)
    expect(validStorage({ ...settings, quotaKiB: 319 })).toBe(false)
    expect(validStorage({ ...settings, maxFileKiB: 0 })).toBe(false)
    expect(validStorage({ ...settings, quotaKiB: 513 })).toBe(false)
    expect(validStorage({ ...settings, maxFileKiB: 1.5 })).toBe(false)
  })
})

describe('通知公告与消息回执', () => {
  const now = Date.parse('2026-03-01T00:00:00Z')
  const row: Notice = {
    id: 'notice', title: ' 提示 ', content: '甲\r\n乙', published: true, publishAt: '2026-06-10T11:12:13.123456789Z',
    allUsers: false, userIds: ['user'], pinned: false, popup: true,
  }
  it('定时公告修改置顶时保留纳秒时间，且仅传递表单字段', () => {
    const draft = newNotice(row)
    draft.pinned = true
    const body = noticePayload(draft, 'later', localInput(row.publishAt), now)
    expect(body).not.toHaveProperty('id')
    expect(body.publishAt).toBe(row.publishAt)
    expect(body.title).toBe('提示')
    expect(body.content).toBe('甲\n乙')
    expect(noticePhase(body, now)).toBe('待发布')
    expect(noticePhase(body, Date.parse(row.publishAt))).toBe('已发布')
    expect(noticePayload(body, 'now', '', Date.parse(row.publishAt) + 1).publishAt).toBe(row.publishAt)
  })
  it('撤回后取消时间，立即发布使用服务器时间', () => {
    const body = noticePayload(row, 'draft', '', now)
    expect(body.publishAt).toBe('')
    expect(noticePhase(body, now)).toBe('草稿')
    expect(noticePayload(body, 'now', '', now)).toMatchObject({ published: true, publishAt: '' })
    expect(noticePayload(row, 'now', '', now)).toMatchObject({ published: true, publishAt: '' })
  })
  it('排期拒绝非法或过去时间，改期使用 UTC', () => {
    for (const local of ['', 'invalid', '2025-11-15T06:30']) {
      expect(() => noticePayload(row, 'later', local, now)).toThrow('未来时间')
    }
    const date = '2026-08-10T10:05'
    expect(noticePayload(row, 'later', date, now).publishAt).toBe(new Date(date).toISOString())
  })
  it('指定用户为空时不会扩大为全员，切换到全员时清理接收人名单', () => {
    const draft = newNotice(row)
    draft.userIds.pop()
    expect(row.userIds).toEqual(['user'])
    expect(() => noticePayload(draft, 'now', '', now)).toThrow('接收人')
    expect(noticePayload({ ...row, allUsers: true }, 'now', '', now).userIds).toEqual([])
    expect(() => noticePayload(newNotice(), 'draft', '', now)).toThrow('标题')
  })
})

it('联系方式允许留空，验证邮箱和国际电话长度', () => {
  const profile = { nickname: '', avatar: 'blue', email: '', phone: '' }
  expect(profileError(profile)).toBe('')
  expect(profileError({ ...profile, phone: '+123456', email: 'demo+user@example.com' })).toBe('')
  expect(profileError({ ...profile, email: 'a..b@example.com' })).toContain('邮箱')
  expect(profileError({ ...profile, phone: '+12345' })).toContain('电话')
})
