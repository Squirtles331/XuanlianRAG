import { createSSRApp } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { describe, expect, it } from 'vitest'
import AnswerRecord from '@/views/knowledge/chat/components/AnswerRecord.vue'
import { message } from './fixtures'

describe('回答组件的真实 Vue 渲染', () => {
  it('来源原文按文本转义，逐段引用不混合，版本快照可见', async () => {
    const record = { ...message, segments: [{ ...message.segments[0]!, text: '<img src=x onerror=alert(1)>' }, { ...message.segments[0]!, text: '第二段原文' }] }
    const html = await renderToString(createSSRApp(AnswerRecord, { message: record }))
    expect(html).toContain('&lt;img'); expect(html).not.toContain('<img src=x')
    expect(html).toContain('查看片段 1 的来源'); expect(html).toContain('查看片段 2 的来源')
    expect(html.indexOf('&lt;img')).toBeLessThan(html.indexOf('第二段原文'))
    expect(html).toContain('非模型生成'); expect(html).toContain('设置版本 1')
  })
  it('NO_RESULTS 不制造答案或引用入口', async () => {
    const html = await renderToString(createSSRApp(AnswerRecord, { message: { ...message, resultStatus: 'NO_RESULTS', segments: [] } }))
    expect(html).toContain('未找到相关内容'); expect(html).toContain('0 个片段 · 0 条引用')
    expect(html).not.toContain('查看来源'); expect(html).not.toContain('answer-segment')
  })
})
