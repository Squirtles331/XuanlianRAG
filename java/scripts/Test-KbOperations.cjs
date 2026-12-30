'use strict'

// 由 Test-KbSystem.cjs 调用，沿用同一受限测试实例、浏览器同源限制和凭据清理。
const assert = require('node:assert/strict')
const path = require('node:path')

module.exports = async function checkOperations({ page, api, mode, results, check, nav, request, submit, field, button, shot }) {
  const create = mode === 'main'
  const commit = () => page.locator('#submit-editor').click()
  const close = () => page.locator('#cancel-editor').click()
  const row = name => page.locator('.tc-row').filter({ hasText: name })
  async function mobile(name) {
    await page.setViewportSize({ width: 390, height: 844 })
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await shot(name + '-mobile')
    await page.setViewportSize({ width: 1380, height: 900 })
  }

  check('application-keys')
  await nav('应用管理')
  // 只在测试页的内存中取值。永不截取密钥对话框或将凭据写入检查结果。
  async function issue(method) {
    await request(method, commit)
    const ak = await page.locator('.appc-credential code').first().textContent()
    const sk = await page.locator('.appc-credential code').last().textContent()
    assert.ok(/^[a-zA-Z0-9_-]{24}$/.test(ak) && /^[a-zA-Z0-9_-]{43}$/.test(sk))
    await button('我已保存').click()
    assert.equal(await page.locator('.appc-credential').count(), 0)
    assert.ok(!(await page.locator('body').textContent()).includes(sk))
    return { ak, sk }
  }
  async function access(keys, endpoint, expected) {
    const status = await page.evaluate(async ({ ak, sk, url }) => {
      const response = await fetch(url, {
        headers: { 'X-App-Key': ak, 'X-App-Secret': sk }, mode: 'same-origin', redirect: 'error', credentials: 'omit',
      })
      const text = await response.text()
      if (text.includes(sk) || text.includes(ak) || text.includes('secretDigest')) return -1
      if (response.ok && url.endsWith('/options') && JSON.parse(text).data.items.length !== 3) return -2
      return response.status
    }, { ...keys, url: api + '/open' + endpoint })
    assert.equal(status, expected)
  }

  let previous
  if (create) {
    await button('新增应用').click()
    await field('应用名称').fill('设备状态看板')
    await page.locator('.appc-choices label').filter({ hasText: '文档状态' }).locator('input').check()
    previous = await issue('POST')
    await access(previous, '/status', 200)
  }
  assert.equal(await page.locator('.appc-name strong').textContent(), '设备状态看板')
  await button('详情').click()
  assert.equal(await page.locator('.appc-credential code').count(), 1)
  await close()
  await button('重置密钥').click()
  const current = await issue('PUT')
  if (previous) {
    assert.ok(previous.ak === current.ak && previous.sk !== current.sk)
    await access(previous, '/status', 401)
  }
  await access(current, '/status', 200)
  await access(current, '/dictionaries/document_state/options', 200)
  await access(current, '/dictionaries/other/options', 403)
  await shot('applications')
  await mobile('applications')

  check('task-dispatch')
  await nav('任务管理')
  if (create) {
    await button('新增任务').click()
    await field('任务名称').fill('管理资料统计')
    await field('间隔秒数').fill('3600')
    await submit('POST')
    await request('PUT', () => button('执行一次', row('管理资料统计')).click())
    await button('停止', row('管理资料统计')).click()
    await submit('PUT')
    await button('重试', row('管理资料统计')).click()
    await submit('PUT')
    await nav('任务管理')
    await button('新增任务').click()
    await field('任务名称').fill('定时关系检查')
    await field('内置处理器').selectOption('audit')
    await field('调度方式').selectOption('cron')
    await field('生成 Cron').selectOption('work')
    assert.match(await field('Cron 表达式').inputValue(), /MON-FRI$/)
    await field('生成 Cron').selectOption('custom')
    await field('Cron 表达式').fill('*/5 * * * * *')
    await submit('POST')
  }
  assert.equal(await page.locator('.tc-row').count(), 2)
  await shot('tasks')
  await mobile('tasks')

  check('synchronize-columns')
  await nav('代码生成')
  if (create) {
    await button('新增方案').click()
    await submit('POST')
    await button('编辑', page.locator('.cg-row')).click()
    await field('字段 2 属性名').fill('equipmentName')
    const json = field('表结构 JSON')
    const structure = JSON.parse(await json.inputValue())
    structure.columns.push({ name: 'note', type: 'TEXT', nullable: true })
    await json.fill(JSON.stringify(structure, null, 2))
    await button('同步结构').click()
    assert.equal(await field('字段 2 属性名').inputValue(), 'equipmentName')
    assert.equal(await field('字段 5 属性名').inputValue(), 'note')
    await shot('field-bindings')
    await submit('PUT')
  }
  await shot('generator')
  await mobile('generator')
  check('preview-and-download')
  await button('预览', page.locator('.cg-row')).click()
  const code = page.locator('.cg-preview pre')
  assert.match(await code.textContent(), /equipmentName/)
  assert.match(await code.textContent(), /String note/)
  assert.equal(await field('预览文件').locator('option').count(), 7)
  await field('预览文件').selectOption('5')
  assert.match(await code.textContent(), /<script setup lang="ts">/)
  assert.match(await code.textContent(), /equipmentName/)
  await field('预览文件').selectOption('3')
  assert.match(await code.textContent(), /CREATE TABLE "asset_device"/)
  assert.match(await code.textContent(), /"note" text/)
  await shot('preview-sql')
  const [download] = await Promise.all([page.waitForEvent('download'), button('下载 ZIP', page.locator('#editor')).click()])
  try {
    assert.equal(download.suggestedFilename(), 'asset_device.zip')
    await download.saveAs(path.join(results, 'asset_device.zip'))
  } finally {
    await download.delete()
  }

  check('task-execution')
  await nav('任务日志')
  // 使用实际服务时钟，轮询等待指定来源的成功批次，不用假定浏览器与任务线程同步。
  const until = Date.now() + 25000
  const completed = async (name, trigger) => row(name).filter({ hasText: trigger }).filter({ hasText: '成功' }).count()
  while (!await completed('定时关系检查', '计划执行')) {
    assert.ok(Date.now() < until)
    await page.waitForTimeout(1100)
    await nav('任务日志')
  }
  // 定时任务可能已填满第一页。按名称查询所有历史批次，分别确认停止和重试回执。
  const search = field('搜索任务、批次或结果')
  await search.fill('管理资料统计')
  while (!await completed('管理资料统计', '重试')) {
    assert.ok(Date.now() < until)
    await page.waitForTimeout(1100)
    await nav('任务日志')
    await search.fill('管理资料统计')
  }
  assert.equal(await completed('管理资料统计', '重试'), 1)
  assert.equal(await row('管理资料统计').filter({ hasText: '已停止' }).count(), 1)
  await button('详情', row('管理资料统计').filter({ hasText: '成功' })).click()
  assert.match(await page.locator('.tc-details').textContent(), /字典 1/)
  await close()
  await search.fill('')
  await shot('task-logs')
  await mobile('task-logs')
  if (!create) {
    check('delete-developer-data')
    await nav('任务管理')
    await button('停用', row('定时关系检查')).click()
    await submit('PUT')
    for (const name of ['定时关系检查', '管理资料统计']) {
      await button('删除', row(name)).click()
      await submit('DELETE')
    }
    await nav('代码生成')
    await button('删除', page.locator('.cg-row')).click()
    await submit('DELETE')
    await nav('应用管理')
    await button('删除', page.locator('.appc-results')).click()
    await submit('DELETE')
    await access(current, '/status', 401)
  }
}
