'use strict'

// 仅向独立虚构管理实例提交已脱敏的本机事件样例，不向任何服务商发送请求。
const fs = require('node:fs')
const assert = require('node:assert/strict')

module.exports = async function checkSmsLogs({ page, mode, check, nav, request, submit, field, button, shot }) {
  const entries = Array.from({ length: 11 }, (_, i) => ({
    provider: i === 10 ? 'TENCENT' : 'ALIYUN',
    reference: 'SMS-LOGS' + String(Math.max(1, i)).padStart(4, '0'),
    recipient: '*******1234',
    status: i === 0 ? 'SENT' : i === 10 ? 'FAILED' : 'DELIVERED',
    reason: i === 10 ? 'REJECTED' : 'NONE',
    eventAt: '2026-01-' + String(i + 1).padStart(2, '0') + 'T00:00:00Z',
  }))
  const rows = page.locator('.sl-row')
  const close = async () => page.locator('#cancel-editor').click()
  const pick = async rows => field('选择脱敏日志').setInputFiles({
    name: 'events.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify({ rows })),
  })
  const download = async name => {
    const [item] = await Promise.all([page.waitForEvent('download'), button(name).click()])
    try {
      return fs.readFileSync(await item.path(), 'utf8')
    } finally {
      await item.delete()
    }
  }

  check('sms-log-import')
  await nav('短信日志')
  if (mode === 'main') {
    assert.equal(await rows.count(), 0)
    await button('导入日志').click()
    const template = JSON.parse(await download('下载 JSON 模板'))
    assert.equal(template.rows[0].recipient, '*******1234')
    await pick([{ ...entries[0], body: '虚构示例' }])
    await page.locator('#fields .error').filter({ hasText: '脱敏号码' }).waitFor()
    assert.equal(await page.locator('.sl-preview strong').count(), 0)
    await pick(entries)
    await page.locator('.sl-preview strong').filter({ hasText: '11 条' }).waitFor()
    await submit('POST')
    await button('导入日志').click()
    await pick(entries)
    await page.locator('.sl-preview strong').waitFor()
    await request('POST', () => page.locator('#submit-editor').click(), '/smsLogs', 409)
    await close()
  }

  check('sms-log-filter-and-export')
  assert.equal(await rows.count(), 10)
  assert.equal(await page.locator('.sl-results .total').textContent(), '共 11 条')
  assert.ok((await rows.first().textContent()).includes('SMS-LOGS0010'))
  await shot('sms-logs')
  const size = page.viewportSize()
  try {
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await shot('sms-logs-mobile')
  } finally {
    await page.setViewportSize(size)
  }
  await field('全选本页').check()
  await button('下一页').click()
  assert.equal(await rows.count(), 1)
  assert.ok(await button('批量删除').isDisabled())
  await field('搜索引用编号或号码尾号').fill('logs0001')
  assert.equal(await rows.count(), 2)
  await field('事件开始日期').fill('2026-01-02')
  assert.equal(await rows.count(), 1)
  await field('事件结束日期').fill('2026-01-01')
  assert.ok(await button('导出').isDisabled())
  await button('重置', page.locator('.sl-tools')).click()
  await field('筛选短信厂商').selectOption('TENCENT')
  await field('筛选短信状态').selectOption('FAILED')
  assert.equal(await rows.count(), 1)
  await button('详情', rows.first()).click()
  assert.match(await page.locator('.sl-detail').innerText(), /拒收/)
  assert.match(await page.locator('.sl-detail').innerText(), /手动导入/)
  await close()
  await button('导出').click()
  const csv = await download('下载 CSV')
  assert.equal(csv.trim().split(/\r?\n/).length, 2)
  assert.match(csv, /SMS-LOGS0010/)
  assert.match(csv, /\*{7}1234/)
  assert.doesNotMatch(csv, /SMS-LOGS0001/)
  await page.locator('#editor').waitFor({ state: 'hidden' })
  await button('重置', page.locator('.sl-tools')).click()

  if (mode === 'reopen') {
    check('sms-log-delete')
    await button('删除', rows.first()).click()
    await submit('DELETE')
    assert.equal(await rows.count(), 10)
    await field('全选本页').check()
    await button('批量删除').click()
    await submit('POST')
    assert.equal(await rows.count(), 0)
    assert.ok(await button('导出').isDisabled())
  }
}
