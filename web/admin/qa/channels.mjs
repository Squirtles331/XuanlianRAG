// 仅在独立的本机验收实例填入虚构配置和脱敏日志，不读取凭据或调用厂商。
import { readFile } from 'node:fs/promises'

export async function testChannels({ page, go, expect }) {
  const main = page.locator('main[data-page]')
  const drawer = page.locator('.arco-drawer:visible')
  const modal = page.locator('.arco-modal:visible')
  const row = name => main.locator('tr').filter({ hasText: name })
  const click = (scope, text) => scope.getByText(text, { exact: true }).click()
  const primary = async dialog => {
    await dialog.locator('button.arco-btn-primary').click()
    await expect(dialog).toBeHidden()
  }
  const importData = data => modal.locator('input[type=file]').setInputFiles({
    name: 'local.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(data)),
  })
  const download = async (trigger, name) => {
    const [file] = await Promise.all([page.waitForEvent('download'), trigger()])
    try {
      expect(file.suggestedFilename()).toBe(name)
      return await readFile(await file.path(), 'utf8')
    } finally {
      await file.delete()
    }
  }
  const localOnly = async action => {
    let calls = 0
    const count = () => { calls++ }
    page.on('request', count)
    try {
      await action()
      expect(calls).toBe(0)
    } finally {
      page.off('request', count)
    }
  }
  const suffix = Date.now().toString(36).toUpperCase().slice(-8)
  const confirm = async (name, action) => {
    await click(row(name), action)
    await primary(modal)
  }

  for (const kind of ['sms', 'mail']) {
    await go(kind)
    const sms = kind === 'sms'
    const name = (sms ? '验收短信' : '验收邮件') + suffix
    await click(main, '导入配置')
    const data = sms ? {
      provider: 'ALIYUN', signature: '示例工厂', templateId: 'SMS_10001', appId: '',
      accessKeyRef: 'KB_SMS_DEVICE_ID', secretRef: 'KB_SMS_DEVICE_SECRET',
    } : {
      host: 'smtp.example.invalid', port: 465, tls: 'SSL', from: 'notify@example.invalid',
      sender: '示例工厂', usernameRef: 'KB_MAIL_USER', passwordRef: 'KB_MAIL_PASSWORD',
    }
    await localOnly(async () => {
      const template = JSON.parse(await download(() => click(modal, '下载 JSON 模板'), kind + '-template.json'))
      expect(template.enabled).toBe(false)
      await importData({ ...data, name, enabled: false, primary: false, invalid: true })
      await expect(modal.getByText(/请检查模板字段/)).toBeVisible()
      await expect(modal.locator('button.arco-btn-primary')).toBeDisabled()
      await importData({ ...data, name, enabled: false, primary: false })
      await primary(modal)
    })
    await expect(drawer.getByPlaceholder('请输入配置名称')).toHaveValue(name)
    if (!sms) {
      await click(drawer, 'TLS 直连')
      await click(page.locator('.arco-select-dropdown:visible'), '强制 STARTTLS')
      await expect(drawer.locator('.arco-input-number input')).toHaveValue('587')
    }
    await primary(drawer)
    await confirm(name, '启用')
    await expect(row(name)).toContainText('默认')
    await localOnly(async () => {
      await click(row(name), '预览')
      await modal.locator(sms ? 'input' : 'textarea').first().fill('模拟 A02')
      await expect(modal.locator('pre')).toContainText('模拟 A02')
      await primary(modal)
    })
    if (sms) {
      const backup = '备用通道' + suffix
      await click(main, '新增短信配置')
      await drawer.getByPlaceholder('请输入配置名称').fill(backup)
      await click(drawer, '阿里云')
      await click(page.locator('.arco-select-dropdown:visible'), '腾讯云')
      await drawer.getByPlaceholder('填写签名，不含【】').fill('示例工厂')
      await drawer.getByPlaceholder('10001', { exact: true }).fill('20001')
      await drawer.getByPlaceholder('腾讯云 SDK AppID').fill('10001')
      await drawer.getByPlaceholder('KB_SMS_DEVICE_ID').fill('KB_SMS_DEMO_ID')
      await drawer.getByPlaceholder('KB_SMS_DEVICE_SECRET').fill('KB_SMS_DEMO_SECRET')
      await primary(drawer)
      await confirm(backup, '设为默认')
      await expect(row(backup)).toContainText('默认')
      await localOnly(async () => {
        await click(row(backup), '预览')
        await modal.locator('textarea').fill('设备 {2}')
        await expect(modal.getByText(/模板参数格式有误/)).toBeVisible()
        await primary(modal)
      })
      await confirm(backup, '删除')
      await expect(row(name).getByText('默认', { exact: true })).toBeVisible()
    }
    await click(row(name), '编辑')
    await drawer.getByPlaceholder('请输入配置名称').fill(name + '更新')
    await primary(drawer)
    await expect(row(name)).toContainText('更新')
    await confirm(name, '停用')
    await confirm(name, '删除')
    await expect(row(name)).toHaveCount(0)
  }

  await go('smsLogs')
  await click(main, '导入日志')
  const template = JSON.parse(await download(() => click(modal, '下载 JSON 模板'), 'sms-logs-template.json'))
  expect(template.rows[0].recipient).toBe('*******1234')
  const event = {
    provider: 'TENCENT', reference: 'SMS-' + suffix, recipient: '*******1234',
    status: 'SENT', reason: 'NONE', eventAt: '2026-01-01T00:00:00Z',
  }
  await importData({ rows: [{ ...event, recipient: '00000000000' }] })
  await expect(modal.getByText(/请检查脱敏号码/)).toBeVisible()
  await expect(modal.locator('button.arco-btn-primary')).toBeDisabled()
  const other = { ...event, reference: 'SMS-X' + suffix.slice(0, 7), status: 'FAILED', reason: 'REJECTED' }
  await importData({ rows: [event, other, { ...event, status: 'DELIVERED', eventAt: '2026-01-01T00:00:01Z' }] })
  await primary(modal)
  await main.getByPlaceholder('引用编号或号码尾号').fill(suffix.toLowerCase())
  await expect(row(suffix)).toHaveCount(2)
  await click(row(suffix).first(), '详情')
  await expect(drawer).toContainText(event.recipient)
  await drawer.locator('.arco-drawer-close-btn').click()
  await click(main, '导出')
  const csv = await download(() => primary(modal), '短信日志.csv')
  expect(csv.trim().split(/\r?\n/)).toHaveLength(3)
  expect(csv).toContain(event.reference)
  expect(csv).toContain(event.recipient)
  expect(csv).not.toContain(other.reference)
  await main.locator('thead .arco-checkbox').first().click()
  await click(main, '批量删除 (2)')
  await primary(modal)
  await expect(row(suffix)).toHaveCount(0)
  await click(main, '重置')
  await confirm(other.reference, '删除')
  await expect(row(other.reference)).toHaveCount(0)
}
