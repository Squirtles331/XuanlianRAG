import { Buffer } from 'node:buffer'
import { readFile } from 'node:fs/promises'
import { crc32 } from 'node:zlib'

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

// 将暂停/取消点击放在首片请求发出后的首个 DOM 更新中，不模拟响应或改变本机接口。
export async function testFiles({ page, go, expect }) {
  await go('files')
  const dir = '分片检查' + Date.now().toString(36)
  const main = page.locator('main[data-page]')
  const modal = page.locator('.arco-modal:visible')
  const item = name => main.locator('article.entry').filter({ hasText: name })
  const click = (where, label) => where.getByText(label, { exact: true }).click()
  const button = label => modal.getByRole('button', { name: label, exact: true })
  const finish = async label => {
    await button(label).click()
    await expect(modal).toBeHidden()
  }
  const pick = async (name, buffer) => {
    await click(main, '上传文件')
    await modal.locator('input[type=file]').setInputFiles({ name, buffer, mimeType: 'application/octet-stream' })
  }
  const interrupt = async action => {
    await pick(name, bytes)
    await modal.evaluate((element, action) => {
      const observer = new MutationObserver(() => {
        const control = [...element.querySelectorAll('button')].find(node => node.textContent.trim() === action)
        if (!control || control.disabled || !element.querySelector('progress')) return
        observer.disconnect()
        control.click()
      })
      observer.observe(element, { childList: true, subtree: true, attributes: true })
    }, action)
    await button('上传').click()
  }

  await click(main, '新建文件夹')
  await modal.getByPlaceholder('文件夹名称').fill(dir)
  await finish('保存')
  await click(item(dir), dir)
  const name = '续传记录.txt'
  const bytes = Buffer.from('工序检查 · 虚构样例，包含尾片。\n'.repeat(920))
  const partSize = 12288
  const total = Math.ceil(bytes.length / partSize)
  const upload = r => new URL(r.url()).pathname.startsWith('/api/v1/system/uploads/')
  const [cancelled] = await Promise.all([
    page.waitForResponse(r => upload(r) && r.request().method() === 'DELETE'),
    interrupt('取消上传'),
  ])
  expect((await cancelled.json()).data.cancelled).toBe(true)
  await expect(modal).toBeHidden()
  await expect(item(name)).toHaveCount(0)
  const received = []
  const record = r => {
    if (upload(r) && r.method() === 'PUT') {
      const data = r.postDataJSON()
      if (data.action === 'part') received.push(data.index)
    }
  }
  page.on('request', record)
  try {
    await interrupt('暂停上传')
    await expect(modal.getByRole('status')).toContainText('已暂停')
    expect(await modal.locator('progress').evaluate(p => p.value)).toBe(partSize)
    const [response] = await Promise.all([
      page.waitForResponse(r => upload(r) && r.request().method() === 'GET'),
      finish('继续上传'),
    ])
    expect((await response.json()).data.received).toEqual([0])
    expect(received).toEqual(Array.from({ length: total }, (_, i) => i))
  } finally {
    page.off('request', record)
  }
  const [result] = await Promise.all([page.waitForEvent('download'), click(item(name), '下载')])
  try {
    expect(result.suggestedFilename()).toBe(name)
    expect((await readFile(await result.path())).equals(bytes)).toBe(true)
  } finally {
    await result.delete()
  }
  async function filter(label) {
    await main.locator('.file-filter').click()
    await page.locator('.arco-select-option:visible').filter({ hasText: label }).click()
  }
  await filter('图片')
  await expect(item(name)).toHaveCount(0)
  await filter('文档')
  await expect(item(name)).toHaveCount(1)
  await filter('全部类型')
  for (const [filename, buffer] of [['班次.docx', documentBytes()], ['静音.wav', silence()], ['色卡.pdf', fixture()]]) {
    await pick(filename, buffer)
    await finish('上传')
    await click(item(filename), '预览')
    if (filename.endsWith('.docx')) {
      await expect(modal.locator('pre')).toHaveText('班次 & <虚构样例>')
    } else if (filename.endsWith('.wav')) {
      await page.waitForFunction(() => document.querySelector('.arco-modal audio')?.duration > 0)
      expect(await modal.locator('audio').evaluate(audio => audio.paused && audio.src.startsWith('blob:'))).toBe(true)
    } else {
      const verify = async number => {
        await expect(modal.getByRole('status')).toHaveText('第 ' + number + ' / 2 页')
        const pixel = await modal.locator('canvas').evaluate(canvas => {
          const [r, g, b, a] = canvas.getContext('2d').getImageData(canvas.width >> 1, canvas.height >> 1, 1, 1).data
          return a === 255 && g < 130 ? r > 170 && b < 110 ? 1 : r < 100 && b > 170 ? 2 : 0 : 0
        })
        expect(pixel).toBe(number)
        await expect(button(number === 1 ? '上一页' : '下一页')).toBeDisabled()
        await expect(modal.locator('iframe, embed, object')).toHaveCount(0)
      }
      await verify(1)
      await button('下一页').click()
      await verify(2)
      await button('上一页').click()
      await verify(1)
    }
    await finish('取消')
    await expect(page.locator('.arco-modal canvas')).toHaveCount(0)
  }

  await click(main.locator('nav.path'), '我的文件')
  await click(item(dir), '统计')
  await expect(modal.locator('.stats').filter({ hasText: '文档' })).toContainText('3 项')
  await expect(modal.locator('.stats').filter({ hasText: '音视频' })).toContainText('1 项')
  await finish('取消')
  await click(item(dir), '删除')
  await finish('确认移入')
  await main.locator('aside button').filter({ hasText: '回收站' }).click()
  await click(item(dir), '彻底删除')
  await modal.getByPlaceholder('输入完整名称确认删除').fill(dir)
  await finish('彻底删除')
  await expect(item(dir)).toHaveCount(0)
  await click(main.locator('nav.path'), '我的文件')
}
