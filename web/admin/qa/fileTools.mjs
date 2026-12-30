import { Buffer } from 'node:buffer'
import { readFile } from 'node:fs/promises'
import { crc32 } from 'node:zlib'

// 沿用原管理台的测试样本，只在本机内存中生成虚构文档、静音和几何色块。
// 两个未压缩的 XML 条目组成最小文本样本。所有字节仅在测试进程内生成。
function documentBytes() {
  const parts = [
    ['[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
      + '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'],
    ['word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
      + '<w:body><w:p><w:r><w:t>班次 &amp; &lt;虚构样例&gt;</w:t></w:r></w:p></w:body></w:document>'],
  ]
  const files = [], directory = []
  let offset = 0
  for (const [name, text] of parts) {
    const data = Buffer.from(text)
    const local = Buffer.alloc(30)
    local.writeUInt32LE(0x04034b50)
    local.writeUInt16LE(20, 4)
    local.writeUInt32LE(crc32(data), 14)
    local.writeUInt32LE(data.length, 18)
    local.writeUInt32LE(data.length, 22)
    local.writeUInt16LE(name.length, 26)
    const record = Buffer.alloc(46)
    record.writeUInt32LE(0x02014b50)
    record.writeUInt16LE(20, 4)
    local.copy(record, 6, 4)
    record.writeUInt32LE(offset, 42)
    files.push(local, Buffer.from(name), data)
    directory.push(record, Buffer.from(name))
    offset += local.length + name.length + data.length
  }
  const end = Buffer.alloc(22)
  end.writeUInt32LE(0x06054b50)
  end.writeUInt16LE(parts.length, 8)
  end.writeUInt16LE(parts.length, 10)
  end.writeUInt32LE(Buffer.concat(directory).length, 12)
  end.writeUInt32LE(offset, 16)
  return Buffer.concat([...files, ...directory, end])
}

function silence() {
  const data = Buffer.alloc(44 + 1600)
  data.write('RIFF')
  data.writeUInt32LE(data.length - 8, 4)
  data.write('WAVEfmt ', 8)
  data.writeUInt32LE(16, 16)
  data.writeUInt16LE(1, 20)
  data.writeUInt16LE(1, 22)
  data.writeUInt32LE(8000, 24)
  data.writeUInt32LE(16000, 28)
  data.writeUInt16LE(2, 32)
  data.writeUInt16LE(16, 34)
  data.write('data', 36)
  data.writeUInt32LE(data.length - 44, 40)
  return data
}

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

export async function testFileTools({ page, go, expect }) {
  const main = page.locator('main[data-page=files]')
  const modal = page.locator('.arco-modal:visible')
  const file = name => main.locator('article.entry').filter({ hasText: name })
  const button = (root, name) => root.getByRole('button', { name, exact: true })
  const click = (root, name) => root.getByText(name, { exact: true }).click()
  const submit = async name => {
    await button(modal, name).click()
    await expect(modal).toBeHidden()
  }
  const folder = '分片检查' + Date.now().toString(36)
  const filename = '分片样例.txt'
  const bytes = Buffer.from('工序检查 · 虚构样例，包含尾片。\n'.repeat(920))
  const choose = async (name, buffer) => {
    await click(main, '上传文件')
    await modal.locator('input[type=file]').setInputFiles({ name, mimeType: 'application/octet-stream', buffer })
  }
  const parts = []
  const record = request => {
    if (request.url().includes('/api/v1/system/uploads/') && request.method() === 'PUT') {
      const data = request.postDataJSON()
      if (data.action === 'part') parts.push(data.index)
    }
  }
  // 仅暂缓首片，最终由 browser.mjs 限定的本机 Java 接口处理，所有响应均来自真实实例。
  const interrupt = async label => {
    await choose(filename, bytes)
    let done
    const gate = new Promise(resolve => { done = resolve })
    const pattern = '**/api/v1/system/uploads/*'
    const delay = async route => {
      await gate
      await route.fallback()
    }
    await page.route(pattern, delay)
    try {
      const [request] = await Promise.all([
        page.waitForRequest(req => req.url().includes('/api/v1/system/uploads/') && req.method() === 'PUT'),
        button(modal, '上传').click(),
      ])
      expect(request.postDataJSON().index).toBe(0)
      await button(modal, label).click()
    } finally {
      done()
      await page.unroute(pattern, delay)
    }
  }

  await go('files')
  await click(main, '新建文件夹')
  await modal.getByPlaceholder('文件夹名称').fill(folder)
  await submit('保存')
  await click(file(folder), folder)
  await interrupt('取消上传')
  await expect(modal).toBeHidden()
  await expect(file(filename)).toHaveCount(0)
  page.on('request', record)
  try {
    await interrupt('暂停上传')
    await expect(modal.getByRole('status')).toContainText('已暂停')
    await expect(modal.getByRole('progressbar', { name: '上传进度' })).toHaveJSProperty('value', 12288)
    const status = page.waitForResponse(r => r.url().includes('/api/v1/system/uploads/') && r.request().method() === 'GET')
    await submit('继续上传')
    expect((await (await status).json()).data.received).toEqual([0])
    expect(parts).toEqual(Array.from({ length: Math.ceil(bytes.length / 12288) }, (_, i) => i))
  } finally {
    page.off('request', record)
  }
  const [download] = await Promise.all([page.waitForEvent('download'), click(file(filename), '下载')])
  try {
    expect(download.suggestedFilename()).toBe(filename)
    expect(bytes.equals(await readFile(await download.path()))).toBeTruthy()
  } finally {
    await download.delete()
  }
  await main.locator('.filter').click()
  await page.locator('.arco-select-option:visible').getByText('图片', { exact: true }).click()
  await expect(file(filename)).toHaveCount(0)
  await click(main, '清空筛选')
  await expect(file(filename)).toHaveCount(1)

  for (const [name, buffer] of [['班次.docx', documentBytes()], ['静音.wav', silence()], ['色卡.pdf', fixture()]]) {
    await choose(name, buffer)
    await submit('上传')
    await click(file(name), '预览')
    if (name.endsWith('.docx')) {
      await expect(modal.locator('pre')).toHaveText('班次 & <虚构样例>')
    } else if (name.endsWith('.wav')) {
      await expect.poll(() => modal.locator('audio').evaluate(el => el.duration)).toBeGreaterThan(0)
    } else {
      const verify = async number => {
        const canvas = modal.locator('canvas')
        await expect(canvas).toHaveAttribute('aria-label', '第 ' + number + ' / 2 页')
        const [r, g, b, a] = await canvas.evaluate(el => Array.from(el.getContext('2d').getImageData(el.width >> 1, el.height >> 1, 1, 1).data))
        expect(a === 255 && g < 130 && (number === 1 ? r > 170 && b < 110 : r < 100 && b > 170)).toBeTruthy()
        await expect(button(modal, number === 1 ? '上一页' : '下一页')).toBeDisabled()
        await expect(modal.locator('iframe, embed, object')).toHaveCount(0)
      }
      await verify(1)
      await button(modal, '下一页').click()
      await verify(2)
      await button(modal, '上一页').click()
      await verify(1)
    }
    await button(modal, '取消').click()
    await expect(modal).toBeHidden()
  }
  await click(main.locator('nav.path'), '我的文件')
  await click(file(folder), '统计')
  await expect(modal.getByText(/3 项/)).toBeVisible()
  await submit('打开文件夹')
  await expect(file(filename)).toHaveCount(1)
  await click(main.locator('nav.path'), '我的文件')
  await click(file(folder), '删除')
  await submit('确认移入')
  await main.locator('.drive-nav button').filter({ hasText: '回收站' }).click()
  await click(file(folder), '彻底删除')
  await modal.getByPlaceholder('输入完整名称确认删除').fill(folder)
  await submit('彻底删除')
  await expect(file(folder)).toHaveCount(0)
  await main.locator('.drive-nav button').filter({ hasText: '我的文件' }).click()
}
