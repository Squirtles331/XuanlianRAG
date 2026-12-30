import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

// 仅在本次测试的空白空间写入虚构参数，验证不触发服务端点请求、无凭据导出及清除。
export async function testObjectStore({ page, go, expect }) {
  assert.match(new URL(page.url()).origin, /^http:\/\/127\.0\.0\.1:\d+$/)
  await go('storage')
  const section = page.locator('section[aria-label="S3 兼容对象存储"]')
  const drawer = page.locator('.arco-drawer:visible')
  const modal = page.locator('.arco-modal:visible')
  const button = (where, name) => where.getByRole('button', { name, exact: true })
  const form = name => drawer.getByRole('textbox', { name, exact: true })
  const preview = drawer.locator('output')
  const sample = { endpoint: 'https://s3.example.invalid', region: 'cn-north-1', bucket: 'demo-assets', prefix: 'plant/docs' }
  const virtual = 'https://demo-assets.s3.example.invalid/plant/docs/sample.pdf'
  const submit = async () => {
    await button(drawer, '保存配置').click()
    await expect(drawer).toBeHidden()
  }
  await button(section, '配置对象存储').click()
  for (const [label, value] of Object.entries({
    服务端点: sample.endpoint, 区域: sample.region, 存储桶: sample.bucket, 目录前缀: sample.prefix,
    访问标识引用: 'KB_S3_DEMO_ID', 密钥引用: 'KB_S3_DEMO_SECRET',
  })) await form(label).fill(value)
  await expect(preview).toHaveText(sample.endpoint + '/demo-assets/plant/docs/sample.pdf')
  await form('目录前缀').fill('../bad')
  await button(drawer, '保存配置').click()
  await expect(drawer).toContainText('目录前缀须为相对路径')
  await form('目录前缀').fill(sample.prefix)
  await submit()
  await button(section, '编辑对象存储').click()
  await drawer.getByText('使用路径式访问', { exact: true }).click()
  await expect(preview).toHaveText(virtual)
  await submit()
  await go('home')
  await go('storage')
  await expect(section.locator('code')).toHaveText(virtual)
  await expect(section.locator('a')).toHaveCount(0)
  const [download] = await Promise.all([page.waitForEvent('download'), button(section, '导出无密钥配置').click()])
  try {
    const exported = JSON.parse(await readFile(await download.path(), 'utf8'))
    assert.deepEqual(exported, { ...sample, pathStyle: false })
  } finally {
    await download.delete()
  }
  await button(section, '清除配置').click()
  await button(modal, '确认清除').click()
  await expect(modal).toBeHidden()
  await expect(button(section, '配置对象存储')).toBeVisible()
  await expect(section.locator('code')).toHaveCount(0)
}
