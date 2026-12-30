<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { Message } from '@arco-design/web-vue'
import FilePreview from './FilePreview.vue'
import { categories, category, digest, directLimit, folderStats, type Preview, type Progress } from './fileTools'
import GiPageLayout from '@/components/GiPageLayout/index.vue'
import { useAdmin } from '@/stores/admin'
import {
  decodeFile, encodeFile, formatSize, formatTime, listItems, uploadError, validName,
  type FileItem, type FileView,
} from './model'

defineOptions({ name: 'ContentFiles' })
const admin = useAdmin()
const props = defineProps<{ files: FileView }>()
const files = computed(() => props.files)
const blocked = computed(() => admin.busy || admin.stale)
const folderId = ref('')
const trash = ref(false)
const keyword = ref('')
const kind = ref('全部类型')
const mode = ref('list')
const current = ref(1)
const pageSize = computed(() => Number(admin.view.settings.pageSize))
const remaining = computed(() => Math.max(files.value.quotaBytes - files.value.usedBytes, 0))
const folders = computed(() => new Map(files.value.items.filter(i => i.folder && !i.deleted).map(i => [i.id, i])))
const trail = computed(() => {
  const path: FileItem[] = []
  let row = folders.value.get(folderId.value)
  while (row && path.length < 12) {
    path.unshift(row)
    row = folders.value.get(row.parentId)
  }
  return path
})
const matches = computed(() => listItems(files.value.items, folderId.value, trash.value, keyword.value)
  .filter(row => kind.value === '全部类型' || category(row) === kind.value))
const page = computed(() => matches.value.slice((current.value - 1) * pageSize.value, current.value * pageSize.value))
watch([keyword, kind], () => { current.value = 1 })
watch(matches, list => { current.value = Math.max(1, Math.min(current.value, Math.ceil(list.length / pageSize.value))) })

const selected = ref<FileItem>()
const dialog = ref<'上传文件' | '新建文件夹' | '重命名' | '移入回收站' | '彻底删除' | '文件预览' | '文件夹统计' | ''>('')
const file = shallowRef<File>()
const name = ref('')
const error = ref('')
const reading = ref(false)
const preview = ref<Preview>()
const stats = computed(() => selected.value ? folderStats(files.value.items, selected.value.id) : [])
const okLabel = computed(() => {
  switch (dialog.value) {
    case '上传文件': return transfer.value ? '继续上传' : '上传'
    case '文件夹统计': return '打开文件夹'
    case '文件预览': return '下载文件'
    case '彻底删除': return '彻底删除'
    case '移入回收站': return '确认移入'
    default: return '保存'
  }
})
// 用户取消、切换目录、刷新或退出后，旧的文件读取结果必须失效。
let epoch = 0
function closeDialog() {
  epoch++
  reading.value = paused.value = false
  transfer.value = undefined
  intent.value = ''
  dialog.value = ''
  selected.value = preview.value = file.value = undefined
  error.value = name.value = ''
}
onBeforeUnmount(() => { epoch++ })
function navigate(folder = '', deleted = false) {
  closeDialog()
  trash.value = deleted
  folderId.value = folder
  current.value = 1
  keyword.value = ''
  kind.value = '全部类型'
}
watch(() => admin.view.revision, () => {
  closeDialog()
  if (folderId.value && !folders.value.has(folderId.value)) navigate()
})
function openDialog(action: typeof dialog.value, row?: FileItem) {
  closeDialog()
  selected.value = row
  dialog.value = action
  if (action === '重命名' && row) name.value = row.name
}
function pick(event: Event) {
  file.value = (event.target as HTMLInputElement).files?.[0]
  error.value = file.value ? uploadError(file.value, files.value) : ''
}
const transfer = ref<Progress>()
const paused = ref(false)
const intent = ref<'pause' | 'cancel' | 'final' | ''>('')
const status = computed(() => {
  if (!reading.value) return paused.value ? '已暂停' : '上传中断，请核对进度'
  switch (intent.value) {
    case 'pause': return '当前分片完成后暂停'
    case 'cancel': return '正在取消上传'
    case 'final': return '正在校验并保存'
    default: return '正在分片上传'
  }
})

async function discard(active: number) {
  if (!transfer.value || active !== epoch) return false
  const path = '/uploads/' + transfer.value.id
  const removed = await admin.transfer<{cancelled: boolean}>(path, 'DELETE')
  if (active !== epoch) return false
  if (removed?.cancelled) {
    closeDialog()
    Message.success('已取消上传并清除暂存')
  } else {
    error.value = '取消结果未知，请先核对暂存进度'
    intent.value = ''
  }
  return false
}

function cancelTransfer() {
  intent.value = 'cancel'
  if (!reading.value) void discard(epoch)
}

// 批量发送时始终等待上一片回执。暂停、取消均在片边界生效，续传按服务端已收序号跳过。
async function chunked(active: number, input: File, bytes: Uint8Array<ArrayBuffer>) {
  intent.value = ''
  paused.value = false
  const previous = transfer.value
  const sha256 = previous ? '' : await digest(bytes)
  if (active !== epoch || blocked.value) return false
  let state = previous
    ? await admin.read<Progress>('/uploads/' + previous.id)
    : await admin.transfer<Progress>('/uploads', 'POST', {
      parentId: folderId.value, name: input.name, size: input.size, sha256,
    })
  if (!state || active !== epoch) return false
  transfer.value = state
  const path = '/uploads/' + state.id
  for (let index = 0; index < state.totalParts; index++) {
    if (intent.value) break
    if (state.received.includes(index)) continue
    const offset = index * state.partSize
    const content = encodeFile(bytes.subarray(offset, offset + state.partSize))
    state = await admin.transfer<Progress>(path, 'PUT', { action: 'part', index, content })
    if (!state || active !== epoch) return false
    transfer.value = state
  }
  if (String(intent.value) === 'cancel') return discard(active)
  if (String(intent.value) === 'pause') {
    paused.value = true
    return false
  }
  intent.value = 'final'
  return admin.write(path, 'PUT', { action: 'complete' }, '已校验并保存文件')
}

async function upload() {
  const input = file.value
  if (!input) {
    error.value = '请选择文件'
    return false
  }
  error.value = uploadError(input, files.value)
  if (error.value) return false
  const active = epoch
  reading.value = true
  try {
    const bytes = new Uint8Array(await input.arrayBuffer())
    if (active !== epoch || blocked.value) return false
    if (bytes.length > directLimit) return await chunked(active, input, bytes)
    return await admin.write('/files', 'POST', {
      name: input.name, parentId: folderId.value, folder: false, content: encodeFile(bytes),
    }, '文件已上传')
  } catch {
    if (active === epoch) error.value = '本机读取失败，请重新选择文件'
    return false
  } finally {
    if (active === epoch) reading.value = false
  }
}
async function load(row: FileItem, download = false) {
  if (row.folder) {
    navigate(row.id)
    return false
  }
  const active = epoch
  const data = await admin.read<Preview>('/files/' + row.id + '/content')
  if (!data || active !== epoch) return false
  if (!download) {
    openDialog('文件预览', row)
    preview.value = data
    return true
  }
  const link = document.createElement('a')
  link.download = data.name
  link.href = URL.createObjectURL(new Blob([decodeFile(data.content)], { type: 'application/octet-stream' }))
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
  return true
}
async function confirm() {
  if (blocked.value || reading.value) return false
  const row = selected.value
  const path = '/files/' + row?.id
  switch (dialog.value) {
    case '上传文件': return upload()
    case '文件夹统计':
      if (row) navigate(row.id)
      return true
    case '新建文件夹':
    case '重命名': {
      const title = name.value.trim()
      if (!validName(title)) {
        error.value = '请输入 1 至 120 字的名称，不含路径、设备名或特殊字符'
        return false
      }
      if (row) return admin.write(path, 'PUT', { action: 'rename', name: title }, '已重命名')
      return admin.write('/files', 'POST', { name: title, parentId: folderId.value, folder: true, content: '' }, '文件夹已创建')
    }
    case '移入回收站':
      return admin.write(path, 'DELETE', undefined, '已移入回收站')
    case '彻底删除':
      if (!row || name.value !== row.name) {
        error.value = '名称不匹配，请完整输入需要删除的名称'
        return false
      }
      return admin.write(path, 'PUT', { action: 'purge', confirmName: name.value }, '已彻底删除')
    case '文件预览':
      // 从预览下载也必须重新经过服务端权限校验。
      if (row && await load(row, true)) {
        closeDialog()
        return true
      }
  }
  return false
}
function restore(item: FileItem) {
  return admin.write('/files/' + item.id, 'PUT', { action: 'restore' }, '已恢复')
}
function openFile(item: FileItem) {
  void load(item).catch(() => Message.error('读取文件内容失败'))
}
</script>

<template>
  <GiPageLayout class="drive" :left-width="193" :stack-at="1180" left-label="文件导航">
    <template #left>
      <aside class="panel drive-nav">
        <button :class="{ active: !trash }" @click="navigate()"><icon-folder /> 我的文件</button>
        <button :class="{ active: trash }" @click="navigate('', true)">
          <icon-delete /> 回收站 <small>{{ files.trashCount }}</small>
        </button>
        <div class="quota">
          <span class="muted">个人存储空间</span>
          <a-progress :percent="Math.min(1, files.usedBytes / files.quotaBytes)" :show-text="false"
            :status="remaining ? 'normal' : 'warning'" aria-label="已用容量" />
          <strong>{{ formatSize(files.usedBytes) }}</strong> / {{ formatSize(files.quotaBytes) }}
        </div>
      </aside>
    </template>
    <section class="panel stack">
      <div class="toolbar">
        <template v-if="!trash">
          <a-button type="primary" :disabled="blocked || !files.uploadEnabled || !remaining" @click="openDialog('上传文件')">
            <template #icon><icon-upload /></template>上传文件
          </a-button>
          <a-button :disabled="blocked" @click="openDialog('新建文件夹')">
            <template #icon><icon-folder-add /></template>新建文件夹
          </a-button>
        </template>
        <span v-else class="muted">回收站中的文件仍占用存储空间</span>
        <div class="spacer" />
        <a-select v-model="kind" class="file-filter" aria-label="筛选文件类型" :options="['全部类型', ...categories]" />
        <a-input v-model="keyword" class="search" allow-clear :placeholder="trash ? '搜索回收站' : '搜索当前目录'">
          <template #prefix><icon-search /></template>
        </a-input>
        <a-radio-group v-model="mode" type="button">
          <a-radio value="list" aria-label="列表" title="列表"><icon-list /></a-radio>
          <a-radio value="grid" aria-label="网格" title="网格"><icon-apps /></a-radio>
        </a-radio-group>
        <a-button :loading="admin.busy" aria-label="刷新目录" @click="admin.refresh()"><icon-refresh /></a-button>
      </div>
      <a-alert v-if="!trash && (!files.uploadEnabled || !remaining)" type="warning">
        {{ files.uploadEnabled ? '容量已用完，请先清理回收站。' : '管理员已暂停上传，已有文件仍可下载。' }}
      </a-alert>
      <nav class="path" aria-label="文件路径">
        <a-link @click="navigate()">我的文件</a-link>
        <template v-for="folder in trail" :key="folder.id">
          <icon-right /><a-link @click="navigate(folder.id)">{{ folder.name }}</a-link>
        </template>
        <template v-if="trash"><icon-right /><span>回收站</span></template>
        <span class="spacer" />
        <span class="muted">共 {{ matches.length }} 项</span>
      </nav>
      <div v-if="page.length" :class="mode">
        <div v-if="mode === 'list'" class="entry columns">
          <span>文件名称</span><span>大小</span><span>修改时间</span><span>操作</span>
        </div>
        <article v-for="item in page" :key="item.id" class="entry">
          <div class="file">
            <icon-folder v-if="item.folder" class="folder-icon" />
            <icon-file v-else class="file-icon" />
            <div class="filename">
              <template v-if="item.deleted">
                <strong :title="item.name">{{ item.name }}</strong>
                <small class="muted">恢复到 {{ folders.get(item.parentId)?.name || '我的文件' }}</small>
              </template>
              <button v-else :title="item.name" @click="openFile(item)">{{ item.name }}</button>
            </div>
          </div>
          <span class="muted">{{ formatSize(item.size) }}</span>
          <time class="muted">{{ formatTime(item.updatedAt) }}</time>
          <div class="operations">
            <template v-if="trash">
              <a-link :disabled="blocked" @click="restore(item)">恢复</a-link>
              <a-link :disabled="blocked" status="danger" @click="openDialog('彻底删除', item)">彻底删除</a-link>
            </template>
            <template v-else>
              <template v-if="!item.folder">
                <a-link :disabled="admin.busy" @click="openFile(item)">预览</a-link>
                <a-link :disabled="admin.busy" @click="load(item, true)">下载</a-link>
              </template>
              <a-link v-else @click="openDialog('文件夹统计', item)">统计</a-link>
              <a-link :disabled="blocked" @click="openDialog('重命名', item)">重命名</a-link>
              <a-link :disabled="blocked" status="danger" @click="openDialog('移入回收站', item)">删除</a-link>
            </template>
          </div>
        </article>
      </div>
      <a-empty v-else :description="keyword || kind !== '全部类型' ? '没有匹配的文件' : trash ? '回收站为空' : '当前目录为空'">
        <template #image><icon-folder class="empty-folder" /></template>
      </a-empty>
      <a-pagination v-if="matches.length > pageSize" v-model:current="current" :total="matches.length"
        :page-size="pageSize" class="pager" simple />
    </section>

    <a-modal :visible="!!dialog" :title="dialog" :ok-text="okLabel" :on-before-ok="confirm" unmount-on-close
      :cancel-text="transfer ? '关闭并保留' : '取消'" :mask-closable="!reading" :closable="!reading"
      :cancel-button-props="{ disabled: reading || admin.busy }" :esc-to-close="!reading"
      :ok-loading="reading || admin.busy" :ok-button-props="{ disabled: blocked, status: dialog === '彻底删除' ? 'danger' : 'normal' }"
      :width="dialog === '文件预览' ? 'min(720px, 94vw)' : 'min(470px, 94vw)'" @cancel="closeDialog">
      <div class="stack dialog">
        <template v-if="dialog === '上传文件'">
          <input type="file" aria-label="选择文件" :disabled="reading || admin.busy || !!transfer" @change="pick" />
          <span class="muted">上限 {{ formatSize(files.maxFileBytes) }}，可用 {{ formatSize(remaining) }}。仅上传获授权的文件。超过 12 KiB 自动分片，可在同一会话重选原文件续传。</span>
          <template v-if="transfer && file">
            <progress aria-label="上传进度" :value="transfer.receivedBytes" :max="file.size" />
            <div role="status">{{ status }} · {{ formatSize(transfer.receivedBytes) }} / {{ formatSize(file.size) }} · 已收 {{ transfer.received.length }} / {{ transfer.totalParts }} 片</div>
            <span class="muted">暂存至 {{ formatTime(transfer.expiresAt) }}。取消上传会清除暂存。</span>
            <div class="operations">
              <a-button :disabled="!reading || !!intent" @click="intent = 'pause'">暂停上传</a-button>
              <a-button status="danger" :disabled="(reading && ['cancel', 'final'].includes(intent)) || (!reading && blocked)" @click="cancelTransfer">取消上传</a-button>
            </div>
          </template>
        </template>
        <template v-else-if="dialog === '文件夹统计' && selected">
          <strong>{{ selected.name }}</strong>
          <div v-for="row in stats" :key="row.label" class="stats">
            <span>{{ row.label }}</span><span>{{ row.count }} 项</span><span>{{ formatSize(row.bytes) }}</span>
          </div>
          <span class="muted">包含全部下级目录，不含已移入回收站的文件。</span>
        </template>
        <template v-else-if="dialog === '新建文件夹' || dialog === '重命名'">
          <a-input v-model="name" :max-length="120" :placeholder="dialog === '重命名' ? '新名称' : '文件夹名称'" allow-clear />
          <span class="muted">同一目录不能重名，请勿输入路径。</span>
        </template>
        <FilePreview v-else-if="dialog === '文件预览' && preview" :data="preview" />
        <template v-else-if="selected">
          <span>将{{ dialog === '彻底删除' ? '永久删除' : '移入回收站' }}“{{ selected.name }}”{{ selected.folder ? '及其全部内容' : '' }}。</span>
          <template v-if="dialog === '彻底删除'">
            <a-alert type="warning">此操作无法撤销。</a-alert>
            <a-input v-model="name" :max-length="120" placeholder="输入完整名称确认删除" />
          </template>
          <span v-else class="muted">回收站中的文件仍占用空间。</span>
        </template>
        <a-alert v-if="error" type="error">{{ error }}</a-alert>
      </div>
    </a-modal>
  </GiPageLayout>
</template>

<style scoped>
.drive { min-height: 460px; }
.drive-nav { display: flex; flex-direction: column; gap: 6px; }
.drive-nav button { display: flex; align-items: center; gap: 10px; color: var(--color-text-2); background: transparent; border: 0; border-radius: 4px; cursor: pointer; padding: 12px; font: inherit; }
.drive-nav button:hover { background: var(--color-fill-1); }
.drive-nav button.active { color: rgb(var(--primary-6)); background: var(--color-primary-light-1); }
.drive-nav small { margin-left: auto; }
.drive-nav .arco-icon { font-size: 18px; }
.quota { margin-top: auto; padding: 14px 0 0; font-size: 13px; }
.quota .arco-progress { display: block; margin: 8px 0; }
.search { width: min(230px, 100%); }
.path, .operations, .file { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; min-width: 0; }
.path .arco-link { overflow-wrap: anywhere; white-space: normal; }
.entry { display: grid; gap: 12px; grid-template-columns: minmax(130px,1fr) 78px 150px 196px; padding: 15px 12px; align-items: center; border-bottom: 1px solid var(--color-border-2); }
.entry:hover, .columns { background: var(--color-fill-1); }
.columns { font-weight: 500; padding-block: 12px; }
.file { flex-wrap: nowrap; }
.file-icon, .folder-icon { color: rgb(var(--primary-6)); font-size: 28px; flex-shrink: 0; }
.folder-icon { color: #efa322; }
.empty-folder { color: var(--color-text-4); font-size: 58px; }
.filename, .filename > * { min-width: 0; max-width: 100%; }
.filename > * { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.filename button { border: 0; padding: 0; color: inherit; background: none; cursor: pointer; font: inherit; }
.filename button:hover { color: rgb(var(--primary-6)); }
.grid { display: grid; gap: 12px; grid-template-columns: repeat(auto-fill,minmax(min(240px,100%),1fr)); }
.grid .entry { border: 1px solid var(--color-border-2); border-radius: 5px; grid-template-columns: 1fr; justify-items: center; gap: 8px; }
.grid .file { flex-direction: column; max-width: 100%; text-align: center; }
.grid .file .arco-icon { font-size: 46px; }
.grid .file .filename button { max-width: 100%; }
.pager { align-self: end; }
.dialog { overflow-wrap: anywhere; }
.dialog progress { width: 100%; accent-color: rgb(var(--primary-6)); }
.stats { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; }
.stats span:last-child { text-align: right; }
.file-filter { width: min(126px, 100%); }
@media (max-width: 1180px) {
  .drive { min-height: 0; }
  .drive-nav { flex-flow: row wrap; align-items: center; }
  .quota { width: min(220px, 100%); margin: 0 0 0 auto; padding: 0; }
}
@media (max-width: 980px) {
  .entry { grid-template-columns: auto 1fr; padding-inline: 0; }
  .file, .operations { grid-column: 1 / -1; }
  .entry.columns { display: none; }
  .entry time { text-align: right; }
}
@media (max-width: 530px) {
  .quota { margin: 8px 0 0; width: 100%; }
  .drive-nav button { padding: 9px; }
}
</style>
