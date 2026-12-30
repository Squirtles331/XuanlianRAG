'use strict'

// 仅由 Test-KbSystem 在独立虚构实例调用。首片请求暂缓到用户点击暂停或取消；
// 原始请求仍交给本机服务处理，全部回执和最终下载均来自真实 HTTP。
const fs = require('node:fs')
const assert = require('node:assert/strict')
const { crc32 } = require('node:zlib')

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

module.exports = async ({ page, api, check, nav, submit, field, button, shot, pendingUploads }) => {
  const directory = '分片暂存复验'
  const name = '分片记录.txt'
  const bytes = Buffer.from('工序检查 · 虚构样例，包含尾片。\n'.repeat(920))
  const partSize = 12288
  const total = Math.ceil(bytes.length / partSize)
  const item = label => page.locator('.fc-item').filter({ has: page.locator('.fc-name').filter({ hasText: label }) })
  const editor = page.locator('#editor')
  const submitUpload = page.locator('#submit-editor')
  const progress = page.getByRole('progressbar', { name: '上传进度' })
  const parts = []
  const record = request => {
    if (request.url().startsWith(api + '/uploads/') && request.method() === 'PUT') {
      const body = request.postDataJSON()
      if (body.action === 'part') parts.push(body.index)
    }
  }
  async function interrupt(label) {
    await button('上传文件').click()
    await editor.locator('input[type=file]').setInputFiles({ name, mimeType: 'text/plain', buffer: bytes })
    let resume
    const gate = new Promise(resolve => { resume = resolve })
    pendingUploads.set(page.context(), gate)
    try {
      const [first] = await Promise.all([
        page.waitForRequest(request => request.url().startsWith(api + '/uploads/') && request.method() === 'PUT'),
        submitUpload.click(),
      ])
      assert.equal(first.postDataJSON().index, 0)
      const control = button(label, editor)
      await control.waitFor()
      assert.ok(await control.evaluate(node => node.matches(':enabled')))
      await control.click()
    } finally {
      pendingUploads.delete(page.context())
      resume()
    }
  }

  check('chunked-upload-cancel')
  await nav('文件管理')
  await button('新建文件夹').click()
  await field('文件夹名称').fill(directory)
  await submit('POST')
  await button(directory, item(directory)).click()
  await interrupt('取消上传')
  await editor.waitFor({ state: 'hidden' })
  assert.equal(await item(name).count(), 0)
  check('chunked-upload-resume')
  page.on('request', record)
  try {
    await interrupt('暂停上传')
    await button('继续上传').waitFor()
    assert.equal(await progress.evaluate(node => node.value), partSize)
    assert.match(await editor.locator('.fc-transfer').innerText(), /已暂停/)
    await shot('upload-paused')
    const [status] = await Promise.all([
      page.waitForResponse(response => response.url().startsWith(api + '/uploads/') && response.request().method() === 'GET'),
      submitUpload.click(),
    ])
    assert.equal(status.status(), 200)
    const saved = (await status.json()).data
    assert.deepEqual(saved.received, [0])
    assert.equal(saved.totalParts, total)
    await editor.waitFor({ state: 'hidden' })
    assert.deepEqual(parts, Array.from({ length: total }, (_, index) => index))
  } finally {
    page.off('request', record)
  }

  check('chunked-upload-download')
  const [result] = await Promise.all([page.waitForEvent('download'), button('下载', item(name)).click()])
  try {
    assert.equal(result.suggestedFilename(), name)
    assert.ok(fs.readFileSync(await result.path()).equals(bytes))
  } finally {
    await result.delete()
  }
  await field('筛选文件类型').selectOption('图片')
  assert.equal(await item(name).count(), 0)
  await field('筛选文件类型').selectOption('文档')
  assert.equal(await item(name).count(), 1)
  check('office-and-media-preview')
  for (const [filename, buffer] of [['班次.docx', documentBytes()], ['静音.wav', silence()]]) {
    await button('上传文件').click()
    await editor.locator('input[type=file]').setInputFiles({ name: filename, mimeType: 'application/octet-stream', buffer })
    await submit('POST')
    await button('预览', item(filename)).click()
    if (filename.endsWith('.docx')) {
      assert.equal(await editor.locator('.fc-preview').textContent(), '班次 & <虚构样例>')
      await shot('office-preview')
    } else {
      await page.waitForFunction(() => document.querySelector('#editor audio')?.duration > 0)
      assert.equal(await editor.locator('audio').evaluate(audio => audio.paused && audio.src.startsWith('blob:')), true)
    }
    await page.locator('#cancel-editor').click()
  }
  await button('我的文件').click()
  await button('统计', item(directory)).click()
  assert.match(await editor.locator('.fc-stats').innerText(), /文档\s*2 项/)
  await shot('folder-stats')
  await page.locator('#cancel-editor').click()
  await button('删除', item(directory)).click()
  await submit('DELETE')
  await page.getByRole('button', { name: /^回收站 \(/ }).click()
  await button('彻底删除', item(directory)).click()
  await field('输入完整名称确认删除').fill(directory)
  await submit('PUT')
  assert.equal(await item(directory).count(), 0)
  await button('我的文件').click()
}
