<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RadioGroup, RadioGroupLabel, RadioGroupOption, Switch } from '@headlessui/vue'
import type { ProductPage } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'

const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const workspace = useWorkspace()
const proofreadPath = '/workspace/knowledge/proofread'
const proofread = computed(() => drafts.entries[proofreadPath]?.values)
const sources = ['原始内容', '校对内容', '手动输入'] as const
const source = ref<typeof sources[number]>(proofread.value?.校对内容?.trim() ? '校对内容'
  : proofread.value?.原始内容?.trim() ? '原始内容' : '手动输入')
const limit = 20000
const chunkSize = 400
const pageSize = 20
const manual = computed({
  get: () => drafts.entries[props.page.path]?.values['预览文本'] ?? '',
  set: (value: string) => {
    if (!workspace.authenticated || workspace.accessBlocked || value.length > limit) return
    if (value) drafts.save(props.page.path, { 预览文本: value })
    else drafts.discard(props.page.path)
  },
})
const text = computed(() => source.value === '手动输入' ? manual.value : proofread.value?.[source.value] ?? '')
const search = ref('')
const position = ref(0)
const context = ref(false)
const large = computed(() => text.value.length > limit)

interface Chunk { index: number; title: string; body: string; length: number; line: number }
const chunks = computed(() => {
  const result: Chunk[] = []
  // 按非空行断段，过长的行按 Unicode 码点拆分。保留原文中的空格、空值和单位。
  // 这是草稿的本地阅读视图，不写入知识库，也不代表后端分段结果。
  if (large.value) return result
  for (const [line, paragraph] of text.value.split(/\r\n?|\n/).entries()) {
    if (!paragraph.trim()) continue
    const chars = Array.from(paragraph)
    for (let start = 0; start < chars.length; start += chunkSize) {
      const part = chars.slice(start, start + chunkSize)
      const body = part.join('')
      const title = Array.from(body.trim()).slice(0, 14).join('') || '空白内容'
      result.push({ index: result.length, title, body, length: part.length, line: line + 1 })
    }
  }
  return result
})
const count = computed(() => chunks.value.reduce((sum, item) => sum + item.length, 0))
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return query ? chunks.value.filter(item => item.body.toLowerCase().includes(query)) : chunks.value
})
const current = computed(() => filtered.value[position.value])
const offset = computed(() => Math.floor(position.value / pageSize) * pageSize)
const visible = computed(() => filtered.value.slice(offset.value, offset.value + pageSize))
const number = (index: number) => String(index + 1).padStart(2, '0')
watch([source, text], () => { search.value = '' })
watch([source, text, search], () => { position.value = 0 })
</script>

<template>
  <div class="chunks">
    <section class="chunk-nav" aria-label="切片导航">
      <h2>文档切片　{{ chunks.length }}</h2>
      <input v-model="search" type="search" aria-label="查找片段" placeholder="查找片段" maxlength="100">
      <p v-if="search.trim()" role="status">找到 {{ filtered.length }} 个片段</p>
      <div class="chunk-list">
        <button v-for="(item, i) in visible" :key="item.index" :aria-pressed="current?.index === item.index"
          @click="position = offset + i">
          <b>{{ number(item.index) }}</b><strong>{{ item.title }}</strong>
          <small>{{ item.length }} 字　·　第 {{ item.line }} 行</small>
        </button>
      </div>
      <div v-if="filtered.length > pageSize" class="bench-actions">
        <button :disabled="offset === 0" @click="position = offset - pageSize">上一页</button>
        <button :disabled="offset + pageSize >= filtered.length" @click="position = offset + pageSize">下一页</button>
      </div>
    </section>

    <section class="chunk-content">
      <RadioGroup v-model="source" class="source-options">
        <RadioGroupLabel class="sr-only">预览来源</RadioGroupLabel>
        <RadioGroupOption as="button" v-for="item in sources" :key="item" :value="item">{{ item }}</RadioGroupOption>
      </RadioGroup>
      <template v-if="source === '手动输入'">
        <label for="chunk-input">预览文本</label>
        <textarea id="chunk-input" rows="6" v-model="manual" :maxlength="limit" autocomplete="off"
          placeholder="输入本次需要核对的文字，换行分段。" />
        <p class="bench-note">输入仅保留在本次登录中。最多输入 {{ limit.toLocaleString('zh-CN') }} 个字符。</p>
      </template>
      <p v-else-if="proofread?.原文位置" class="bench-note">原文位置　{{ proofread.原文位置 }}</p>
      <p v-if="large" class="bench-notice">内容过长，请切换到手动输入，分批核对。</p>
      <template v-else-if="current">
        <h2>{{ number(current.index) }}　{{ current.title }}</h2>
        <div class="bench-actions meta">
          <span>{{ source }}　/　第 {{ current.line }} 行　·　{{ current.length }} 字</span>
          <Switch v-model="context" class="text-button" aria-label="显示上下文">{{ context ? '隐藏上下文' : '显示上下文' }}</Switch>
        </div>
        <div v-if="context && current.index > 0" class="neighbor">
          <strong>上文</strong><p>{{ chunks[current.index - 1].body }}</p>
        </div>
        <p class="chunk-body">{{ current.body }}</p>
        <div v-if="context && current.index + 1 < chunks.length" class="neighbor">
          <strong>下文</strong><p>{{ chunks[current.index + 1].body }}</p>
        </div>
        <p v-if="context && chunks.length === 1" class="bench-note">当前只有一个片段。</p>
        <div class="bench-actions pager">
          <button :disabled="position === 0" @click="position--">上一片</button>
          <button :disabled="position + 1 >= filtered.length" @click="position++">下一片</button>
          <span aria-live="polite">{{ position + 1 }} / {{ filtered.length }}</span>
        </div>
      </template>
      <p v-else-if="search.trim()" class="bench-note">没有匹配的片段。<button class="text-button" @click="search = ''">清除查找</button></p>
      <p v-else class="bench-note">{{ source === '手动输入' ? '输入文字后可在这里预览切片。' : '本次校对草稿中没有' + source + '。' }}</p>
    </section>

    <aside class="chunk-side">
      <h2>预览详情</h2>
      <dl class="bench-summary">
        <dt>内容来源</dt><dd>{{ source === '手动输入' ? source : '校对草稿 · ' + source }}</dd>
        <dt>分段方式</dt><dd>按非空行划分，每片最多 {{ chunkSize }} 字。</dd>
        <template v-if="!large">
          <dt>文档切片</dt><dd>{{ chunks.length }} 片，共 {{ count }} 字</dd>
          <dt>当前片段</dt><dd>{{ current ? '第 ' + (current.index + 1) + ' 片' : '未选择' }}</dd>
        </template>
      </dl>
      <p class="bench-notice">仅在浏览器中预览校对草稿，未提交入库、索引或发布。</p>
      <RouterLink class="button primary" :to="proofreadPath">返回校对</RouterLink>
    </aside>
  </div>
</template>

<style scoped>
.chunks{display:grid;grid-template-columns:minmax(0,464fr) minmax(0,1170fr) minmax(0,646fr);min-height:calc(100dvh - var(--bar-height) - var(--head-height))}
.chunks>*{min-width:0}
.chunks h2{margin:0 0 24px;font-size:clamp(19px,.9vw,23px)}
.chunk-nav,.chunk-side{background:var(--bg);padding:clamp(28px,2.26vw,58px) clamp(16px,1.37vw,35px)}
.chunk-side{padding-inline:clamp(20px,1.91vw,49px)}
.chunk-nav input,.chunk-side .button,.chunk-content textarea{display:block;width:100%}
.chunk-side .button{text-align:center}
.chunk-content{padding:clamp(32px,3vw,78px) clamp(24px,3.75vw,96px);display:flex;flex-direction:column}
.chunk-content h2{margin-top:26px;font-size:clamp(22px,1.13vw,29px)}
.chunk-content textarea{margin-top:10px;resize:vertical;min-height:120px}
.source-options,.pager{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:28px}
.source-options [aria-checked=true]{color:var(--brand);background:var(--accent-bg);border-color:var(--brand)}
.chunk-list{margin-block:16px;max-height:65dvh;overflow:auto;padding:5px}
.chunk-list button{display:grid;grid-template-columns:auto minmax(0,1fr);width:100%;text-align:left;gap:12px;min-height:clamp(84px,4.38vw,112px);background:none;border:0;border-radius:12px;margin-bottom:clamp(8px,.82vw,21px);font-size:clamp(15px,.7vw,18px)}
.chunk-list strong{overflow-wrap:anywhere}
.chunk-list small{grid-column:2;color:var(--muted)}
.chunk-list button[aria-pressed=true],.chunk-list button:hover{background:var(--surface);color:var(--brand)}
.meta,.pager span,.neighbor{color:var(--muted);font-size:clamp(15px,.67vw,17px)}
.meta{margin-bottom:28px}
.neighbor,.chunk-body{line-height:1.8;white-space:pre-wrap;overflow-wrap:anywhere}
.chunk-body{margin-block:12px 36px}
.neighbor{padding:16px;background:var(--bg);border-radius:10px;margin-bottom:20px}
.neighbor p{margin:8px 0 0}
.pager{margin-top:auto;padding-top:30px}
.pager button{min-width:min(100%,142px)}
@media(max-width:1199px){
  .chunks{grid-template-columns:minmax(0,30%) minmax(0,1fr);min-height:0}
  .chunk-side{grid-column:1/-1}
}
@media(max-width:767px){
  .chunks{display:flex;flex-direction:column}
  .chunks>*{padding:20px 16px}
  .chunk-list{max-height:26dvh;margin-block:10px 0}
  .chunk-nav h2{margin-bottom:12px}
  .source-options button,.pager button{min-width:0;padding:8px}
}
</style>
