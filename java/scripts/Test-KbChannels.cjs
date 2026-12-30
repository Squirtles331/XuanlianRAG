'use strict'

// 复用 Test-KbSystem.cjs 的独立虚构实例、同源拦截与脱敏截图。只检查本机配置，不连接服务商。
const assert = require('node:assert/strict')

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

  check('sms-configurations')
  await nav('短信配置')
  if (create) {
    assert.equal(await rows.count(), 0)
    for (const name of [first, second]) {
      const tencent = name === second
      await button('新增短信配置').click()
      await field('配置名称').fill(name)
      await field('短信厂商').selectOption(tencent ? 'TENCENT' : 'ALIYUN')
      assert.equal(await field('应用编号').isVisible(), tencent)
      if (tencent) await field('应用编号').fill('10001')
      await field('短信签名').fill('虚构设备服务')
      await field('模板编号').fill(tencent ? '30001' : 'SMS_20001')
      await field('访问标识引用').fill(tencent ? 'KB_SMS_DEMO_B_ID' : 'KB_SMS_DEMO_A_ID')
      await field('密钥引用').fill(tencent ? 'KB_SMS_DEMO_B_SECRET' : 'KB_SMS_DEMO_A_SECRET')
      await submit('POST')
    }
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
    await field('配置名称').fill(mail)
    await field('SMTP 服务器').fill('smtp.example.invalid')
    assert.equal(await field('端口').inputValue(), '465')
    await field('加密方式').selectOption('STARTTLS')
    assert.equal(await field('端口').inputValue(), '587')
    await field('发件邮箱').fill('notify@example.invalid')
    await field('发件人名称').fill('虚构发件人')
    await field('账号引用').fill('KB_MAIL_DEMO_USER')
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
