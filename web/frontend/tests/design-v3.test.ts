import { describe, expect, test } from 'vitest'
import manifest from '../acceptance/manifest.json'
import { scenes } from '../acceptance/catalog'
import { approvals, destination, journeys, roles } from '../acceptance/journeys'
import type { DesignNode } from '../acceptance/types'

const ids = new Set(manifest.map(frame => frame.id))
const valid = (id: string) => expect(ids.has(id), id).toBe(true)

describe('定稿验收目录', () => {
  test('263 张定稿界面绑定独立节点，每张都能解析到界面', () => {
    expect(manifest).toHaveLength(263)
    expect(ids.size).toBe(manifest.length)
    expect(new Set(manifest.map(frame => frame.nodeId)).size).toBe(ids.size)
    expect(manifest.filter(frame => frame.id.startsWith('A01.'))).toHaveLength(27)
    for (const { id, title, nodeId } of manifest) {
      expect(nodeId).toMatch(/^\d+:\d+$/)
      expect(title.trim()).toBeTruthy()
      expect(scenes[id]?.nodes.length, id).toBeGreaterThan(0)
    }
    for (const id of Object.keys(scenes)) valid(id)
  })

  test('八条业务流程、七个角色、十条审批路径均可定位，启用和退回分开', () => {
    for (const [paths, count] of [[journeys, 8], [roles, 7], [approvals, 10]] as const) {
      expect(Object.keys(paths)).toHaveLength(count)
      for (const path of Object.values(paths)) {
        expect(path.length).toBeGreaterThan(1)
        expect(new Set(path).size).toBe(path.length)
        for (const id of path) valid(id)
      }
    }
    for (const group of Object.values(approvals)) expect(group).toHaveLength(6)
  })

  test('复合状态卡片保留标题、说明和操作', () => {
    // 定稿的 24 张复合卡片嵌在面板中，按原始控件树顺序依次为操作、标题、说明。
    const cards: DesignNode[] = []
    function collect(node: DesignNode) {
      if (node.name?.startsWith('状态 /') && node.kind === 'group') cards.push(node)
      node.children?.forEach(collect)
    }
    for (const scene of Object.values(scenes)) scene.nodes.forEach(collect)
    expect(cards).toHaveLength(24)
    for (const card of cards) {
      expect(card.children?.map(child => child.kind), card.id).toEqual(['action', 'text', 'text'])
      for (const child of card.children ?? []) expect(child.text?.trim(), child.id).toBeTruthy()
    }
  })

  test('本地操作只允许跳转到清单内的画框', () => {
    for (const [id, scene] of Object.entries(scenes)) {
      function check(node: DesignNode) {
        expect(node.box.every(Number.isFinite), id + ' ' + node.id).toBe(true)
        const link = destination(id, node.text ?? '')
        if (link) valid(link)
        node.children?.forEach(check)
      }
      scene.nodes.forEach(check)
    }
  })

  test('条数草稿与申请复核使用各自的目标状态', () => {
    expect(destination('B02.17', '保存 12 条')).toBe('B02.15')
    expect(destination('B04.17', '退回并说明原因')).toBe('B04.19')
    expect(destination('B04.17', '确认通过申请')).toBe('B04.18')
    expect(destination('B04.18', '确认授予只读权限')).toBe('B04.20')
    expect(destination('B04.18', '确认后')).toBeUndefined()
  })
})
