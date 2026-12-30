/** 检查两套构建的脚本内容、静态文件和入口隔离。只读取 web/frontend 下的本次构建。 */
import { strict as assert } from 'node:assert'
import { readdir, readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

const web = fileURLToPath(new URL('../',import.meta.url))

async function entry(directory) {
  const base = join(web, directory)
  const files = await readdir(base, { recursive: true, withFileTypes: true })
  const text = []
  for (const file of files.filter(file => file.isFile())) {
    assert.match(file.name, /\.(html|js|css|svg)$/)
    text.push(await readFile(join(file.parentPath, file.name),'utf8'))
  }
  return text.join('\n')
}

const product = await entry('dist')
const design = await entry('target/acceptance-dist')
assert.match(product, /id="app"/)
assert.match(product, /\/api\/v1\/kb\//)
assert.doesNotMatch(product, /设计验收|星桥工厂|独立复核页|data-screen-id|A01\.01|B14\.03|browser-fixture-only/)
assert.match(design, /id="review"/)
assert.match(design, /设计验收/)
assert.doesNotMatch(design, /\/api\/v1\/kb\/|Authorization|Idempotency-Key|browser-fixture-only/)
console.log('业务和验收构建产物分离检查通过')
