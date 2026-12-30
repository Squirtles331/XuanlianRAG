<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Dialog, DialogDescription, DialogPanel, DialogTitle } from '@headlessui/vue'
import type { ProductPage } from '@/config/workbench'
import { useDrafts, type FileEntry } from '@/stores/modules/drafts'
import ModuleLinks from './ModuleLinks.vue'

defineOptions({ name: 'ProjectDocuments' })
const props = defineProps<{ page: ProductPage }>()
const drafts = useDrafts()
const picker = ref<HTMLInputElement>()
const search = ref('')
const filter = ref('')
const order = ref('added')
const activeName = ref('')
const selected = ref<string[]>([])
const notice = ref('')
const confirming = ref(false)
const cancelButton = ref<HTMLButtonElement | null>(null)
const upload = computed(() => props.page.slug === 'upload')
const quarantine = computed(() => props.page.slug === 'quarantine')
const removal = computed(() => props.page.slug === 'remove')
const attachments = computed(() => props.page.slug === 'attachments')
const titles: Record<string, [string, string]> = {
  folders: ['项目资料', '资料详情'],
  upload: ['上传队列', '文件处理详情'],
  quarantine: ['本次文件清单', '安全扫描'],
  remove: ['批量移除项目资料', '确认移除'],
  attachments: ['验收附件清单', '附件核对'],
}
const titlesForPage = computed(() => titles[props.page.slug])
const steps = ['安全扫描', '质量校对', '发布审批', '重建索引', '知识问答', '核实来源']
const extension = (file: FileEntry) => file.name.match(/\.([^.]+)$/)?.[1]?.toUpperCase() || '无扩展名'
const bytes = (value: number) => value.toLocaleString('zh-CN') + ' 字节'
const total = (files: FileEntry[]) => bytes(files.reduce((sum, file) => sum + file.size, 0))

// 扩展名和文件长度仅用于本地清单提示，不能作为扫描通过或隔离决定。
function issue(file: FileEntry) {
  if (!file.size) return '空文件'
  if (!['TXT', 'MD', 'CSV'].includes(extension(file))) return '需核对格式'
  return ''
}
const formats = computed(() => [...new Set(drafts.documents.map(extension))].sort())
const matches = computed(() => {
  const query = search.value.trim().toLowerCase()
  const files = drafts.documents.filter(file => {
    if (!file.name.toLowerCase().includes(query)) return false
    if (!filter.value) return true
    if (quarantine.value) return filter.value === 'issue' ? !!issue(file) : !issue(file)
    return extension(file) === filter.value
  })
  if (order.value === 'name') files.sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true }))
  if (order.value === 'size') files.sort((a, b) => b.size - a.size)
  if (order.value === 'modified') files.sort((a, b) => b.modified - a.modified)
  return files
})
const current = computed(() => matches.value.find(file => file.name === activeName.value) ?? matches.value[0])
const chosen = computed(() => matches.value.filter(file => selected.value.includes(file.name)))
const allSelected = computed(() => matches.value.length > 0 && chosen.value.length === matches.value.length)
const issues = computed(() => drafts.documents.filter(issue).length)
const reviewed = ref<string[]>([])

function resetSelection() {
  selected.value = []
  confirming.value = false
}
// 搜索范围收窄后不能移除已经不可见的文件。
watch([search, filter], resetSelection)
function add(files: FileList | null) {
  if (!files?.length) return
  const names = new Set(drafts.documents.map(file => file.name))
  let count = 0
  // 仅登记用户显式选择的元数据，不保留 File 句柄、文件路径或正文。
  for (const file of Array.from(files)) {
    if (names.has(file.name)) continue
    names.add(file.name)
    drafts.documents.push({ name: file.name, size: file.size, modified: file.lastModified, type: file.type })
    if (!count) activeName.value = file.name
    count++
  }
  search.value = filter.value = ''
  resetSelection()
  const skipped = files.length - count
  notice.value = '已加入 ' + count + ' 项' + (skipped ? '，跳过同名文件 ' + skipped + ' 项' : '') + '。未上传。'
  if (picker.value) picker.value.value = ''
}
function remove() {
  if (!confirming.value || !chosen.value.length) return
  const names = new Set(chosen.value.map(file => file.name))
  drafts.documents = drafts.documents.filter(file => !names.has(file.name))
  resetSelection()
  if (filter.value && !formats.value.includes(filter.value)) filter.value = ''
  notice.value = '已从本次清单移除 ' + names.size + ' 项。设备上的原件未更改。'
}
</script>

<template>
  <div class="v3-split" :class="{ 'upload-view': upload }">
    <section class="v3-primary">
      <h2>{{ titlesForPage[0] }} <small>{{ drafts.documents.length }} 项</small></h2>
      <p v-if="upload" class="bench-note">共 {{ total(drafts.documents) }}，其中 {{ issues }} 项需要核对格式或文件大小。</p>
      <p v-else-if="removal" class="bench-note">仅移除本次登录期间登记的文件信息，设备原件和项目共享范围不受影响。</p>
      <p v-else-if="attachments" class="bench-note">请逐项核对本地附件名称。勾选仅用于本页核对，离开后清空，不产生签核记录。</p>
      <p v-else-if="quarantine" class="bench-note">当前仅能核对文件名和大小。文件尚未上传，没有安全扫描或隔离结果。</p>
      <p v-else class="bench-note">本次登录期间整理的本地文件信息。文件保留在你的设备上。</p>
      <ol v-if="quarantine" class="process" aria-label="资料处理流程说明">
        <li v-for="step in steps" :key="step">{{ step }}</li>
      </ol>
      <template v-if="upload">
        <input ref="picker" type="file" multiple hidden @change="add(picker?.files ?? null)">
        <button type="button" class="dropzone" @click="picker?.click()" @dragover.prevent @drop.prevent="add($event.dataTransfer?.files ?? null)">
          <strong>↑　将文件拖到这里，或选择本机文件</strong>
          <span>TXT、MD、CSV 仅登记名称、格式、大小和修改时间。其他格式会提示核对。</span>
        </button>
      </template>
      <div class="bench-actions">
        <input type="search" v-model="search" placeholder="搜索文件名" aria-label="搜索文件名">
        <select v-model="filter" :aria-label="quarantine ? '核对状态' : '文件格式'">
          <option value="">全部记录</option>
          <template v-if="quarantine">
            <option value="issue">需核对</option>
            <option value="pending">格式符合，未扫描</option>
          </template>
          <template v-else>
            <option v-for="format in formats" :key="format">{{ format }}</option>
          </template>
        </select>
        <select v-model="order" aria-label="文件排序">
          <option value="added">加入顺序</option><option value="modified">最近修改</option>
          <option value="size">从大到小</option><option value="name">文件名称</option>
        </select>
        <button v-if="removal || upload" :disabled="!matches.length"
          @click="selected = allSelected ? [] : matches.map(file => file.name)">{{ allSelected ? '取消全选' : '全选' }}</button>
        <button v-if="upload" :disabled="!chosen.length" @click="confirming = true">移出清单</button>
      </div>
      <p v-if="notice" role="status" class="bench-note">{{ notice }}</p>
      <p v-if="!matches.length" class="bench-note">
        {{ drafts.documents.length ? '没有匹配的文件。' : '清单中还没有文件。' }}
        <button v-if="search || filter" class="text-button" @click="search = filter = ''">清除筛选</button>
        <RouterLink v-else-if="!upload" to="/workspace/documents/upload">添加文件</RouterLink>
      </p>
      <div class="file-row" v-for="file in matches" :key="file.name">
        <input v-if="removal || upload" type="checkbox" v-model="selected" :value="file.name" :aria-label="'选择 ' + file.name">
        <input v-if="attachments" type="checkbox" v-model="reviewed" :value="file.name" :aria-label="'已核对名称 ' + file.name">
        <button class="file-name" :aria-pressed="current?.name === file.name" @click="activeName = file.name">
          <strong>{{ file.name }}</strong>
          <small>{{ bytes(file.size) }} · {{ new Date(file.modified).toLocaleString('zh-CN') }}</small>
        </button>
        <span v-if="attachments">{{ reviewed.includes(file.name) ? '名称已核对' : '待核对' }}</span>
        <span v-else-if="removal">{{ selected.includes(file.name) ? '已选中' : '未选中' }}</span>
        <span v-else :class="{ warning: issue(file) }">{{ issue(file) || (quarantine ? '未扫描' : '未上传') }}</span>
      </div>
      <p v-if="matches.length" class="bench-note">当前显示 {{ matches.length }} 项 · {{ total(matches) }}</p>
    </section>
    <aside class="v3-inspector">
      <h2>{{ titlesForPage[1] }}</h2>
      <dl v-if="removal" class="bench-summary">
        <dt>资料数量</dt><dd>{{ chosen.length }} / {{ matches.length }} 项</dd>
        <dt>所选大小</dt><dd>{{ total(chosen) }}</dd>
        <dt>移除范围</dt><dd>本次登录的本地清单</dd>
      </dl>
      <dl v-else class="bench-summary">
        <template v-if="attachments"><dt>已核对附件名称</dt><dd>{{ reviewed.length }} / {{ drafts.documents.length }} 项</dd></template>
        <template v-if="current">
          <dt>文件名</dt><dd>{{ current.name }}</dd>
          <dt>类型</dt><dd>{{ current.type || '未知' }}</dd>
          <dt>大小</dt><dd>{{ bytes(current.size) }}</dd>
          <dt>最后修改</dt><dd>{{ new Date(current.modified).toLocaleString('zh-CN') }}</dd>
        </template>
        <template v-else><dt>所选文件</dt><dd>暂无文件</dd></template>
      </dl>
      <template v-if="removal">
        <p class="bench-notice">请核对所选文件。调整搜索或筛选条件会取消选择。</p>
        <div class="bench-actions">
          <button :disabled="!chosen.length" @click="resetSelection">取消</button>
          <button class="primary" :disabled="!chosen.length" @click="confirming = true">确认移除</button>
        </div>
      </template>
      <template v-else-if="attachments">
        <p class="bench-notice">这里只核对附件名称，无法核验正文或签字页。</p>
        <button :disabled="!reviewed.length" @click="reviewed = []">重新核对</button>
      </template>
      <template v-else-if="quarantine || upload">
        <p class="bench-notice">
          <span v-if="current && issue(current)">{{ current.size ? '请提供 TXT、MD 或 CSV 文件。' : '文件为空，请检查原件。' }}</span>
          当前服务不提供文件上传、扫描和隔离处理。
        </p>
        <div class="bench-actions">
          <button v-if="upload" disabled>上传资料</button>
          <RouterLink class="button" :to="upload ? '/workspace/documents/quarantine' : '/workspace/documents/upload'">
            {{ upload ? '核对文件' : '返回队列' }}
          </RouterLink>
        </div>
      </template>
      <div v-else class="bench-actions">
        <RouterLink class="button" to="/workspace/documents/remove">批量移除</RouterLink>
        <RouterLink class="button primary" to="/workspace/documents/upload">上传新资料</RouterLink>
      </div>
      <ModuleLinks :page="page" />
    </aside>
    <Dialog :open="confirming" :initial-focus="cancelButton" class="file-confirm" @close="confirming = false">
      <DialogPanel class="file-panel">
        <DialogTitle>从本次清单移除 {{ chosen.length }} 项？</DialogTitle>
        <DialogDescription>原文件保留在你的设备上。要恢复清单信息，需要重新选择文件。</DialogDescription>
        <ul><li v-for="file in chosen" :key="file.name">{{ file.name }}</li></ul>
        <button ref="cancelButton" @click="confirming = false">取消</button>
        <button class="primary" :disabled="!chosen.length" @click="remove">移出清单</button>
      </DialogPanel>
    </Dialog>
  </div>
</template>

<style scoped>
h2 small,.file-name small{color:var(--muted);font-size:clamp(14px,.72vw,18px);font-weight:400}
.dropzone{width:100%;min-height:clamp(152px,8.2vw,209px);border-style:dashed;background:var(--bg);flex-direction:column;margin-bottom:24px;color:var(--muted);padding:20px}
.dropzone strong{color:var(--brand)}
.process{display:flex;flex-wrap:wrap;gap:14px 40px;color:var(--label);margin-bottom:30px;padding-left:24px}
.file-row{display:flex;align-items:center;gap:16px;padding:18px 0;border-bottom:1px solid var(--border);min-height:clamp(96px,6.65vw,170px)}
.file-row input{width:20px;height:20px;min-height:0;flex:none;accent-color:var(--brand)}
.file-row span{color:var(--muted);font-size:.9em}
.file-row .warning{color:var(--warning)}
.file-name{min-width:0;flex:1;overflow-wrap:anywhere;display:grid;justify-items:start;justify-content:stretch;text-align:left;border:none;gap:10px}
.file-name[aria-pressed=true]{color:var(--brand);background:var(--accent-bg)}
.file-confirm{position:fixed;inset:0;z-index:30;background:#0006;display:grid;place-items:center;padding:16px}
.file-panel{width:min(100%,540px);max-height:90dvh;overflow:auto;background:var(--surface);padding:24px;border-radius:14px;overflow-wrap:anywhere}
.file-panel h2{margin-top:0}
.file-panel ul{padding-left:22px}
.file-panel button+button{margin-left:12px}
@media(min-width:1200px){
  .upload-view{grid-template-columns:minmax(0,1634fr) minmax(0,646fr)}
  .upload-view .v3-primary{padding:clamp(48px,4.25vw,109px)}
  .upload-view .file-row{min-height:clamp(96px,5vw,127px)}
}
@media(max-width:767px){
  .file-row{gap:10px;flex-wrap:wrap}
  .file-row span{flex-basis:100%}
  .bench-actions input{width:100%}
}
</style>
