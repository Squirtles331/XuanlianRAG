import { describe, expect, it } from 'vitest'
import { directLimit, fileDigest, fileType, folderStats, missingParts } from '@/views/content/fileTools'

describe('文件增强', () => {
  it('类型只用于筛选，不依据后缀决定可否预览', () => {
    expect(fileType({ name: 'folder.png', folder: true })).toEqual('文件夹')
    expect(fileType({ name: 'a.JPEG', folder: false })).toEqual('图片')
    expect(fileType({ name: 'a.b.xlsX', folder: false })).toEqual('文档')
    expect(fileType({ name: 'a.webm', folder: false })).toEqual('音视频')
    expect(fileType({ name: 'a.exe', folder: false })).toEqual('其他')
  })
  it('多级目录递归统计排除回收站，不重复计算子目录容量', () => {
    const base = { name: 'a.txt', parentId: 'root', deleted: false, folder: false, updatedAt: '', size: 10 }
    const groups = folderStats([
      { ...base, id: '1' }, { ...base, id: '2', folder: true }, { ...base, id: '3', parentId: '2' },
      { ...base, id: '4', deleted: true }, { ...base, id: '5', parentId: 'outside' },
    ], 'root')
    expect(groups.find(group => group.label === '文档')).toMatchObject({ count: 2, bytes: 20 })
    expect(groups.find(group => group.label === '文件夹')).toMatchObject({ count: 1, bytes: 0 })
  })
  it('只续传缺失片，尾片按实际长度计算', () => {
    const info = { id: 'x', partSize: directLimit, totalParts: 4, received: [0, 2], receivedBytes: directLimit * 2, expiresAt: '' }
    expect(missingParts(info, directLimit * 3 + 1)).toEqual([1, 3])
    expect(missingParts({ ...info, received: [0, 1, 2, 3] }, directLimit * 4)).toEqual([])
    expect(() => missingParts(info, directLimit)).toThrow()
  })
  it('文件摘要符合 Java 分片接口要求', async () => {
    const content = new TextEncoder().encode('abc')
    expect(await fileDigest(content.buffer)).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
  })
})
