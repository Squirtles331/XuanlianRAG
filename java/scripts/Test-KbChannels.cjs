'use strict'

// 复用 Test-KbSystem.cjs 的独立虚构实例、同源拦截与脱敏截图。只检查本机配置，不连接服务商。
const assert = require('node:assert/strict')
const fs = require('node:fs')

module.exports = async function checkChannels({ page, mode, check, nav, request, submit, field, button, shot }) {
  const create = mode === 'main'
  const first = '设备巡检提醒', second = '装配进度提醒', mail = '班次通知邮箱'
  const rows = page.locator('.channel-row')
  const row = name => rows.filter({ has: page.locator('.channel-label strong').filter({ hasText: name }) })
  const action = async (name, label) => {
    await button(label, row(name)).click()
    await submit(label === '删除' ? 'DELETE' : 'PUT')
  }
  const primary = async name => {
    assert.equal(await rows.locator('.channel-default').count(), 1)
    assert.equal(await row(name).locator('.channel-default').count(), 1)
    assert.equal(await row(name).locator('.status.on').textContent(), '已启用')
  }
  const close = async () => {
    await page.locator('#cancel-editor').click()
    assert.equal(await page.locator('#fields > *').count(), 0)
  }
  const mobile = async name => {
    const size = page.viewportSize()
    try {
      await page.setViewportSize({ width: 390, height: 844 })
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      await shot(name + '-mobile')
    } finally {
      await page.setViewportSize(size)
    }
  }
  async function preview(name, inspect) {
    // 预览只允许在当前 DOM 替换参数。须同时确认没有请求、关闭后没有保留草稿控件。
    let requests = 0
    const count = () => requests++
    page.on('request', count)
    try {
      await button('预览', row(name)).click()
      await inspect(page.locator('.channel-preview'))
      await close()
      assert.equal(requests, 0)
    } finally {
      page.off('request', count)
    }
  }

  async function importForm(kind, sample, referenceKey) {
    check(kind + '-file-import')
    const choose = raw => field('选择配置文件').setInputFiles({
      name: 'fixture.json', mimeType: 'application/json', buffer: Buffer.from(raw),
    })
    let requests = 0
    const count = () => requests++
    page.on('request', count)
    try {
      await button('导入配置').click()
      const [template] = await Promise.all([page.waitForEvent('download'), button('下载 JSON 模板').click()])
      try {
        const file = JSON.parse(fs.readFileSync(await template.path(), 'utf8'))
        assert.equal(template.suggestedFilename(), kind + '-template.json')
        assert.deepEqual(Object.keys(file).sort(), Object.keys(sample).sort())
        assert.equal(file.enabled, false)
      } finally {
        await template.delete()
      }
      const raw = JSON.stringify(sample)
      for (const value of [JSON.stringify({ ...sample, extra: 'blocked' }),
        JSON.stringify({ ...sample, [referenceKey]: 'not-a-reference' }), raw.replace('{', '{"name":"duplicate",'),
        raw.padEnd(16385)]) {
        await choose(value)
        await page.locator('#fields [role=status]').filter({ hasText: '无法导入' }).waitFor()
        await button('预览并编辑').click()
        assert.equal(await field('配置名称').count(), 0)
      }
      // 同一个 JavaScript 任务内选取文件再取消。待真实文件读取返回，原弹窗不能复活或发起保存。
      await field('选择配置文件').evaluate((input, json) => {
        const transfer = new DataTransfer()
        const file = new File([json], 'cancelled.json', { type: 'application/json' })
        transfer.items.add(file)
        input.files = transfer.files
        const read = input.onchange()
        document.querySelector('#cancel-editor').click()
        return read
      }, raw)
      assert.equal(await page.locator('#fields > *').count(), 0)
      await button('导入配置').click()
      await choose(raw)
      await page.locator('#fields [role=status]').filter({ hasText: '已读取 1 条' }).waitFor()
      await button('预览并编辑').click()
      assert.equal(await field('配置名称').inputValue(), sample.name)
      assert.equal(await page.locator('#submit-editor').textContent(), '确认保存')
      assert.equal(requests, 0)
    } finally {
      page.off('request', count)
    }
  }

  check('sms-configurations')
  await nav('短信配置')
  if (create) {
    assert.equal(await rows.count(), 0)
    await button('新增短信配置').click()
    await field('配置名称').fill(first)
    assert.equal(await field('应用编号').isVisible(), false)
    await field('短信签名').fill('虚构设备服务')
    await field('模板编号').fill('SMS_20001')
    await field('访问标识引用').fill('KB_SMS_DEMO_A_ID')
    await field('密钥引用').fill('KB_SMS_DEMO_A_SECRET')
    await submit('POST')
    await importForm('sms', { name: '虚构进度提醒', provider: 'TENCENT', appId: '10001', signature: '虚构设备服务',
      templateId: '30001', accessKeyRef: 'KB_SMS_DEMO_B_ID', secretRef: 'KB_SMS_DEMO_B_SECRET',
      enabled: true, primary: false }, 'secretRef')
    assert.equal(await field('短信厂商').inputValue(), 'TENCENT')
    assert.equal(await field('应用编号').inputValue(), '10001')
    await field('配置名称').fill(second)
    await submit('POST')
    await primary(first)
    await button('编辑', row(first)).click()
    await field('模板编号').fill('SMS_20002')
    await submit('PUT')
    await action(second, '设为默认')
    await primary(second)
    await action(second, '停用')
    await primary(first)
    assert.equal(await row(second).locator('.status').textContent(), '已停用')
    await action(second, '启用')
    await primary(first)
    await action(second, '设为默认')
  }
  assert.equal(await rows.count(), 2)
  await primary(second)
  assert.match(await row(first).textContent(), /SMS_20002/)
  await field('筛选配置状态').selectOption('default')
  assert.equal(await rows.count(), 1)
  await primary(second)
  await field('筛选配置状态').selectOption('')
  await shot('sms-configurations')
  await mobile('sms-configurations')

  check('sms-local-preview')
  await preview(first, async output => {
    await field('参数 device').fill('D01')
    assert.equal(await output.textContent(), '【虚构设备服务】设备 D01 的巡检已完成。')
  })
  await preview(second, async output => {
    await field('示例模板').fill('设备 {2}')
    assert.match(await output.textContent(), /格式有误/)
    await field('示例模板').fill('设备 {1} 的进度为 {2}')
    await field('参数 1').fill('D02')
    await field('参数 2').fill('<b>就绪</b>')
    assert.equal(await output.textContent(), '【虚构设备服务】设备 D02 的进度为 <b>就绪</b>')
    assert.equal(await output.locator('b').count(), 0)
  })

  check('mail-configuration')
  await nav('邮件配置')
  if (create) {
    assert.equal(await rows.count(), 0)
    await button('新增邮件配置').click()
    assert.equal(await field('端口').inputValue(), '465')
    await close()
    await importForm('mail', { name: '虚构通知邮箱', host: 'smtp.example.invalid', port: 465, tls: 'SSL',
      from: 'notify@example.invalid', sender: '虚构发件人', usernameRef: 'KB_MAIL_DEMO_USER',
      passwordRef: 'KB_MAIL_DEMO_PASSWORD', enabled: true, primary: true }, 'passwordRef')
    await field('配置名称').fill(mail)
    assert.equal(await field('SMTP 服务器').inputValue(), 'smtp.example.invalid')
    assert.equal(await field('端口').inputValue(), '465')
    await field('加密方式').selectOption('STARTTLS')
    assert.equal(await field('端口').inputValue(), '587')
    assert.equal(await field('发件邮箱').inputValue(), 'notify@example.invalid')
    assert.equal(await field('账号引用').inputValue(), 'KB_MAIL_DEMO_USER')
    await field('授权码引用').fill('KB_MAIL_DEMO_USER')
    await request('POST', () => page.locator('#submit-editor').click(), '/mail', 422)
    await page.locator('#editor-error').filter({ hasText: '不能相同' }).waitFor()
    await field('授权码引用').fill('KB_MAIL_DEMO_PASSWORD')
    await submit('POST')
    await button('编辑', row(mail)).click()
    await field('发件人名称').fill('虚构设备服务')
    await submit('PUT')
    await action(mail, '停用')
    assert.equal(await rows.locator('.channel-default').count(), 0)
    await action(mail, '启用')
  }
  assert.equal(await rows.count(), 1)
  await primary(mail)
  assert.match(await row(mail).textContent(), /smtp\.example\.invalid:587/)
  assert.match(await row(mail).textContent(), /STARTTLS/)
  await button('编辑', row(mail)).click()
  assert.equal(await field('账号引用').inputValue(), 'KB_MAIL_DEMO_USER')
  assert.equal(await field('授权码引用').inputValue(), 'KB_MAIL_DEMO_PASSWORD')
  await close()
  await shot('mail-configuration')
  await mobile('mail-configuration')

  check('mail-local-preview')
  await preview(mail, async output => {
    await field('示例主题').fill('虚构班次摘要')
    await field('示例正文').fill('示例设备 D02 已就绪。')
    assert.equal(await output.textContent(), '虚构设备服务 <notify@example.invalid>\n虚构班次摘要\n\n示例设备 D02 已就绪。')
    await shot('mail-local-preview')
  })

  if (!create) {
    check('remove-channel-configurations')
    await action(mail, '删除')
    assert.equal(await rows.count(), 0)
    await nav('短信配置')
    await action(second, '删除')
    await primary(first)
    await action(first, '删除')
    assert.equal(await rows.count(), 0)
    await nav('邮件配置')
    assert.equal(await rows.count(), 0)
  }
}
