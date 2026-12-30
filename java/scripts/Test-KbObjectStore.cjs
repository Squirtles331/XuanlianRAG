'use strict'

// 仅使用虚构服务端点。地址预览是纯文本，导出文件也不携带凭据引用。
const assert = require('node:assert/strict')
const fs = require('node:fs')

module.exports = async function checkObjectStore({ page, mode, check, nav, submit, field, button, shot }) {
  check('object-store-settings')
  await nav('存储配置')
  const endpoint = 'https://s3.example.invalid'
  const path = 'plant/docs/sample.pdf'
  const preview = page.locator('#editor .os-address')
  if (mode === 'main') {
    await button('配置对象存储').click()
    for (const [name, value] of Object.entries({
      服务端点: endpoint, 区域: 'cn-north-1', 存储桶: 'demo-assets', 目录前缀: 'plant/docs',
      访问标识引用: 'KB_S3_DEMO_ID', 密钥引用: 'KB_S3_DEMO_SECRET',
    })) await field(name).fill(value)
    assert.equal(await preview.textContent(), endpoint + '/demo-assets/' + path)
    await field('目录前缀').fill('../bad')
    assert.equal(await field('目录前缀').evaluate(input => input.validity.valid), false)
    await field('目录前缀').fill('plant/docs')
    await submit('PUT')
    await button('编辑对象存储').click()
    await page.getByRole('checkbox', { name: '使用路径式访问' }).uncheck()
    assert.equal(await preview.textContent(), 'https://demo-assets.s3.example.invalid/' + path)
    await submit('PUT')
  }
  assert.equal(await page.locator('.os-panel .os-address').textContent(), 'https://demo-assets.s3.example.invalid/' + path)
  assert.equal(await page.locator('.os-panel a').count(), 0)
  const [download] = await Promise.all([page.waitForEvent('download'), button('导出无密钥配置').click()])
  try {
    const config = JSON.parse(fs.readFileSync(await download.path(), 'utf8'))
    assert.deepEqual(config, { endpoint, region: 'cn-north-1', bucket: 'demo-assets', prefix: 'plant/docs', pathStyle: false })
  } finally {
    await download.delete()
  }
  await shot('object-store')
  if (mode === 'reopen') {
    await button('清除配置', page.locator('.os-panel')).click()
    await submit('DELETE')
    assert.equal(await button('配置对象存储').count(), 1)
    assert.equal(await page.locator('.os-panel .os-address').count(), 0)
  }
}
