'use strict'

// 只使用浏览器画布生成的双色 PNG。核对裁剪后实际显示的像素，不将图片内容写进测试报告。
const assert = require('node:assert/strict')

module.exports = async function checkImages({ page, mode, check, nav, submit, field, button, shot }) {
  const avatar = page.locator('#avatar img')
  const logo = page.locator('#sidebar .brand > img')
  const icon = page.locator('#site-icon')
  const fixture = Buffer.from(await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 240
    canvas.height = 120
    const pixels = canvas.getContext('2d')
    pixels.fillStyle = '#007666'
    pixels.fillRect(0, 0, 120, 120)
    pixels.fillStyle = '#205bd2'
    pixels.fillRect(120, 0, 120, 120)
    pixels.fillStyle = '#fff'
    for (const x of [60, 180]) {
      pixels.beginPath()
      pixels.arc(x, 60, 21, 0, 2 * Math.PI)
      pixels.fill()
    }
    return canvas.toDataURL('image/png').split(',')[1]
  }), 'base64')

  async function upload(name, left) {
    await button('上传' + name).click()
    const file = field('选择 PNG 图片')
    if (name === '头像') {
      await file.setInputFiles({ name: 'invalid.png', mimeType: 'image/png', buffer: Buffer.from('invalid') })
      await page.locator('#editor-error').filter({ hasText: '无法读取图片' }).waitFor()
      assert.equal(await page.locator('.wb-crop').isVisible(), false)
    }
    await file.setInputFiles({ name: 'circles.png', mimeType: 'image/png', buffer: fixture })
    await page.locator('.wb-crop').waitFor()
    await field('缩放比例').press('End')
    assert.equal(await field('垂直位置').isEnabled(), true)
    await button('重置裁剪').click()
    assert.equal(await field('缩放比例').inputValue(), '100')
    await field('水平位置').press(left ? 'Home' : 'End')
    if (name === '头像') {
      await shot('avatar-crop')
      const size = page.viewportSize()
      try {
        await page.setViewportSize({ width: 390, height: 844 })
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
        assert.ok(await page.locator('#editor').evaluate(el => el.scrollWidth <= el.clientWidth))
        await shot('avatar-crop-mobile')
      } finally {
        await page.setViewportSize(size)
      }
    }
    await submit('PUT')
  }

  async function verify(locator, size, color) {
    await locator.waitFor({ state: 'attached' })
    const details = await locator.evaluate(async el => {
      const img = new Image()
      img.src = el.getAttribute('src') || el.getAttribute('href')
      if (!img.src.startsWith('data:image/png;base64,')) return []
      await img.decode()
      const canvas = document.createElement('canvas')
      const context = canvas.getContext('2d')
      context.drawImage(img, 0, 0)
      return [img.naturalWidth, img.naturalHeight, ...context.getImageData(1, 1, 1, 1).data]
    })
    assert.deepEqual(details, [size, size, ...color, 255])
  }

  check('avatar-crop')
  await nav('个人中心')
  if (mode === 'main') await upload('头像', false)
  await verify(avatar, 96, [32, 91, 210])
  await verify(page.locator('.wb-portrait img'), 96, [32, 91, 210])
  if (mode === 'reopen') {
    await button('恢复默认头像').click()
    await submit('DELETE')
    assert.equal(await avatar.count(), 0)
    assert.equal(await page.locator('.wb-portrait img').count(), 0)
  }

  check('custom-brand-images')
  await nav('系统配置')
  if (mode === 'main') {
    await upload('站点标志', true)
    await upload('浏览器图标', false)
  }
  await verify(logo, 96, [0, 118, 102])
  await verify(icon, 48, [32, 91, 210])
  await shot('brand-images')
  if (mode === 'reopen') {
    await button('恢复默认站点标志').click()
    await submit('DELETE')
    assert.equal(await logo.count(), 0)
    await verify(icon, 48, [32, 91, 210])
    await button('恢复默认浏览器图标').click()
    await submit('DELETE')
    assert.ok((await icon.getAttribute('href')).startsWith('data:image/svg+xml,'))
    assert.equal(await page.locator('#sidebar .brand > svg').isVisible(), true)
  }
}
