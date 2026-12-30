'use strict'

const assert = require('node:assert/strict')

// 用标准 PDF 图元构造两页虚构的检验色卡。无需字体、图片、脚本或外部资源。
function fixture() {
  const page = stream => '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 420 260] /Resources << >> /Contents ' + stream + ' 0 R >>'
  function card(color, number) {
    const commands = [
      'q',
      '0.95 0.96 0.98 rg 0 0 420 260 re f',
      '0.11 0.18 0.27 rg 18 18 384 224 re f',
      '1 1 1 rg 32 32 356 196 re f',
      color + ' rg 64 64 292 132 re f',
      '0.11 0.18 0.27 rg 64 209 62 6 re f',
      '0.61 0.69 0.79 rg 132 209 30 6 re f',
      '0.11 0.18 0.27 rg 64 45 292 2 re f',
      number === 1 ? '341 206 5 12 re f' : '341 206 5 12 re f 351 206 5 12 re f',
      'Q',
      '',
    ].join('\n')
    return '<< /Length ' + Buffer.byteLength(commands) + ' >>\nstream\n' + commands + 'endstream'
  }
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Count 2 /Kids [3 0 R 5 0 R] >>',
    page(4), card('0.86 0.16 0.24', 1),
    page(6), card('0.11 0.33 0.89', 2),
  ]
  let source = '%PDF-1.4\n'
  const entries = ['0000000000 65535 f ']
  for (const object of objects) {
    entries.push(String(Buffer.byteLength(source)).padStart(10, '0') + ' 00000 n ')
    source += entries.length - 1 + ' 0 obj\n' + object + '\nendobj\n'
  }
  const position = Buffer.byteLength(source)
  source += 'xref\n0 ' + entries.length + '\n' + entries.join('\n') + '\n'
  source += 'trailer\n<< /Size ' + entries.length + ' /Root 1 0 R >>\nstartxref\n' + position + '\n%%EOF\n'
  return Buffer.from(source, 'ascii')
}

module.exports = async ({ page, mode, check, nav, submit, field, button, shot }) => {
  if (mode !== 'main') return
  const name = '虚构检验色卡.pdf'
  const editor = page.locator('#editor')
  const file = page.locator('.fc-item').filter({ has: page.locator('.fc-name').filter({ hasText: name }) })
  const canvas = editor.locator('.fc-pdf canvas')
  const status = editor.locator('.fc-pdf-status')
  const previous = button('上一页', editor)
  const next = button('下一页', editor)

  async function verify(number) {
    const label = '第 ' + number + ' / 2 页'
    await canvas.waitFor()
    // 等待页码和像素同时变化，避免 PDF 异步绘制时误把上一页的画布当成已完成。
    await page.waitForFunction(({ label, number }) => {
      const node = document.querySelector('#editor .fc-pdf canvas')
      const state = document.querySelector('#editor .fc-pdf-status')
      if (!node?.width || !node.height || state?.textContent.trim() !== label) return false
      const [r, g, b, a] = node.getContext('2d').getImageData(node.width >> 1, node.height >> 1, 1, 1).data
      return a === 255 && g < 130 && (number === 1 ? r > 170 && b < 110 : r < 100 && b > 170)
    }, { label, number })
    assert.equal((await status.textContent()).trim(), label)
    assert.equal(await previous.isDisabled(), number === 1)
    assert.equal(await next.isDisabled(), number === 2)
    assert.equal(await editor.locator('iframe, embed, object').count(), 0)
  }

  check('pdf-canvas-preview')
  await nav('文件管理')
  await button('我的文件').click()
  assert.equal(await file.count(), 0)
  await button('上传文件').click()
  await editor.locator('input[type=file]').setInputFiles({ name, mimeType: 'application/pdf', buffer: fixture() })
  await submit('POST')
  assert.equal(await file.count(), 1)
  await button('预览', file).click()
  await verify(1)
  check('pdf-page-navigation')
  await next.click()
  await verify(2)
  await shot('pdf-preview')
  await previous.click()
  await verify(1)
  await page.locator('#cancel-editor').click()
  await editor.waitFor({ state: 'hidden' })
  assert.equal(await editor.locator('.fc-pdf').count(), 0)
  assert.equal(await canvas.count(), 0)

  check('pdf-cleanup')
  await button('删除', file).click()
  await submit('DELETE')
  assert.equal(await file.count(), 0)
  await page.getByRole('button', { name: /^回收站 \(/ }).click()
  await button('彻底删除', file).click()
  await field('输入完整名称确认删除').fill(name)
  await submit('PUT')
  assert.equal(await file.count(), 0)
  await button('我的文件').click()
}
