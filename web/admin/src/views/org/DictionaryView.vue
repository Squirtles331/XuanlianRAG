<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { TableColumnData } from '@arco-design/web-vue'
import GiCellStatus from '@/components/GiCell/GiCellStatus.vue'
import GiPageLayout from '@/components/GiPageLayout/index.vue'
import { useAdmin } from '@/stores/admin'
import Editor from './Editor.vue'
import { checkOption, colors, keyHint, type Dictionary, type Option } from './model'

const props = defineProps<{ dictionaries: Dictionary[] }>()
const admin = useAdmin()
const selectedId = ref('')
const selected = computed(() => props.dictionaries.find(row => row.id === selectedId.value) ?? props.dictionaries[0])
const writable = computed(() => admin.canAction('dictionaries.edit'))
const creatable = computed(() => admin.canAction('dictionaries.create'))
const deletable = computed(() => admin.canAction('dictionaries.delete'))
const disabled = computed(() => admin.stale || admin.busy)
const editor = ref<{ record?: Dictionary }>()
const keyword = ref('')
const itemKeyword = ref('')
const error = ref('')
const previous = ref<string>()
const editing = ref<Option>()
const removal = ref<{ name: string; item?: string }>()
const revision = ref(0)
const effective = ref<{ revision: number; items: Pick<Option,'label'|'value'>[] }>()
async function previewOptions() {
  const id = selected.value?.id
  if (!id || !selected.value.enabled || disabled.value) return
  const result = await admin.read<NonNullable<typeof effective.value>>('/dictionaries/' + id + '/options')
  if (result && id === selected.value?.id) effective.value = result
}
const stale = computed(() => admin.stale || revision.value !== admin.view.revision)
const matches = computed(() => props.dictionaries.filter(row =>
  (row.name + ' ' + row.id).toLowerCase().includes(keyword.value.trim().toLowerCase())))
const options = computed(() => (selected.value?.items ?? []).filter(item =>
  (item.label + ' ' + item.value).toLowerCase().includes(itemKeyword.value.trim().toLowerCase())).sort((a, b) => a.sort - b.sort))
const columns = computed<TableColumnData[]>(() => [
  { title: '选项名称', dataIndex: 'label', slotName: 'label', width: 180 },
  { title: '选项编码', dataIndex: 'value', width: 180 },
  { title: '排序', dataIndex: 'sort', width: 76 },
  { title: '状态', dataIndex: 'enabled', slotName: 'state', width: 96 },
  ...(writable.value ? [{ title: '操作', dataIndex: 'actions', slotName: 'actions', width: 120, fixed: 'right' as const }] : []),
])
watch(() => selected.value?.id, () => { itemKeyword.value = '' })
function saved(id: string) {
  editor.value = undefined
  keyword.value = ''
  selectedId.value = id
}
function editItem(value?: string) {
  const dict = selected.value
  if (!dict || !writable.value || disabled.value) return
  const current = dict.items.find(row => row.value === value)
  error.value = ''
  previous.value = current?.value
  revision.value = admin.view.revision
  editing.value = current ? { ...current }
    : { label: '', value: '', sort: (dict.items.length + 1) * 10, enabled: true, color: 'blue' }
}
function updateOptions(items: Option[]) {
  const dict = selected.value
  return admin.write('/dictionaries/' + dict.id, 'PUT', { ...dict, items }, '字典项已更新')
}
async function saveOption() {
  if (!writable.value || stale.value || admin.busy || !editing.value || !selected.value) return false
  const { items } = selected.value
  const item = { ...editing.value, label: editing.value.label.trim() }
  error.value = checkOption(item, items, previous.value)
  if (error.value) return false
  const ok = await updateOptions(previous.value === undefined
    ? [...items, item] : items.map(row => row.value === previous.value ? item : row))
  if (ok) itemKeyword.value = ''
  return ok
}
function remove(name: string, item?: string) {
  revision.value = admin.view.revision
  removal.value = { name, item }
}
async function confirmRemoval() {
  if (stale.value || admin.busy || !removal.value || !selected.value) return false
  const { id, items } = selected.value
  const value = removal.value.item
  if (value !== undefined) return writable.value && updateOptions(items.filter(item => item.value !== value))
  return deletable.value && admin.write('/dictionaries/' + id, 'DELETE', undefined, '已删除字典')
}
</script>

<template>
  <GiPageLayout :left-width="265" left-label="字典列表">
    <template #left>
      <aside class="panel stack">
        <div class="toolbar">
          <strong class="panel-title">字典列表</strong><span class="spacer" />
          <a-button v-if="creatable" type="primary" size="small" :disabled="disabled" @click="editor = {}">
            <template #icon><icon-plus /></template>新增字典
          </a-button>
          <a-tag v-else>只读</a-tag>
        </div>
        <a-input v-model="keyword" placeholder="搜索字典名称或标识" allow-clear>
          <template #prefix><icon-search /></template>
        </a-input>
        <nav aria-label="字典列表">
          <button v-for="dict in matches" :key="dict.id" type="button" :class="{ current: selected.id === dict.id }"
            :aria-pressed="selected.id === dict.id" @click="selectedId = dict.id">
            <icon-bookmark /> <span>{{ dict.name }}<small>{{ dict.id }}</small></span>
            <a-tag v-if="!dict.enabled" size="small">停用</a-tag>
            <a-tag v-else size="small">{{ dict.items.length }}</a-tag>
          </button>
          <a-empty v-if="!matches.length" :description="keyword ? '未找到字典' : '暂无字典'" />
        </nav>
      </aside>
    </template>
    <section v-if="selected" class="panel stack">
      <div class="toolbar">
        <strong class="panel-title">{{ selected.name }}</strong>
        <a-tag>{{ selected.id }}</a-tag><a-tag v-if="!selected.enabled">已停用</a-tag>
        <span class="spacer" />
        <a-link :disabled="!selected.enabled || disabled" @click="previewOptions">查看生效选项</a-link>
        <a-link v-if="writable" :disabled="disabled" @click="editor = { record: selected }">编辑字典</a-link>
        <a-link v-if="deletable" status="danger" :disabled="disabled" @click="remove(selected.name)">删除字典</a-link>
      </div>
      <PanelTable :columns="columns" row-key="value" :rows="options">
        <template #toolbar>
          <a-input v-model="itemKeyword" class="search" placeholder="搜索选项名称或编码" allow-clear>
            <template #prefix><icon-search /></template>
          </a-input>
          <a-button v-if="writable" type="primary" :disabled="disabled || selected.items.length >= 100" @click="editItem()">
            <template #icon><icon-plus /></template>新增字典项
          </a-button>
        </template>
        <template #label="{ record }"><a-tag :color="record.enabled ? record.color : 'gray'">{{ record.label }}</a-tag></template>
        <template #state="{ record }"><GiCellStatus :status="record.enabled ? 1 : 2" /></template>
        <template #actions="{ record }">
          <a-space>
            <a-link :disabled="disabled" @click="editItem(record.value)">编辑</a-link>
            <a-link :disabled="disabled" status="danger" @click="remove(record.label, record.value)">删除</a-link>
          </a-space>
        </template>
      </PanelTable>
    </section>
    <section v-else class="panel stack">
      <a-empty :description="creatable ? '先新增字典，再添加选项' : '暂无可见的字典项'" />
    </section>
    <a-modal v-if="effective" visible title="生效选项" :footer="false" @cancel="effective=undefined">
      <div class="stack">
        <div class="muted">{{ selected.name }} · 服务端版本 {{ effective.revision }}</div>
        <a-alert v-if="effective.revision !== admin.view.revision" type="warning">列表版本已变化，请刷新后再编辑。</a-alert>
        <a-descriptions v-if="effective.items.length" :column="1" bordered>
          <a-descriptions-item v-for="item in effective.items" :key="item.value" :label="item.label">{{ item.value }}</a-descriptions-item>
        </a-descriptions>
        <a-empty v-else description="暂无生效选项" />
      </div>
    </a-modal>
    <Editor v-if="editor" section="dictionaries" :record="editor.record" @saved="saved" @close="editor = undefined" />
    <a-modal v-if="editing" visible :title="previous ? '编辑字典项' : '新增字典项'" ok-text="保存" :mask-closable="false"
      :ok-button-props="{ disabled: stale }" :on-before-ok="saveOption" @cancel="editing = undefined" @ok="editing = undefined">
      <a-form :model="editing" layout="vertical">
        <a-form-item label="选项名称" required><a-input v-model="editing.label" :max-length="48" /></a-form-item>
        <a-form-item label="选项编码" :extra="keyHint" required><a-input v-model="editing.value" :max-length="32" /></a-form-item>
        <a-form-item label="标签颜色">
          <a-radio-group v-model="editing.color">
            <a-radio v-for="(name, value) in colors" :key="value" :value="value"><a-tag :color="value">{{ name }}</a-tag></a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="排序" required><a-input-number v-model="editing.sort" :precision="0" :min="0" :max="9999" /></a-form-item>
        <a-form-item label="启用选项"><a-switch v-model="editing.enabled" /></a-form-item>
      </a-form>
      <a-alert v-if="stale" type="warning">数据已变化，请关闭并刷新后重试。</a-alert>
      <a-alert v-else-if="error" type="error">{{ error }}</a-alert>
    </a-modal>
    <a-modal v-if="removal" visible :title="removal.item ? '删除字典项' : '删除字典'" ok-text="确认删除"
      :ok-button-props="{ status: 'danger', disabled: stale }" :on-before-ok="confirmRemoval"
      @cancel="removal = undefined" @ok="removal = undefined">
      确定删除“{{ removal.name }}”吗？{{ removal.item ? '' : '该字典的全部选项将一并删除。' }}删除后无法恢复。
    </a-modal>
  </GiPageLayout>
</template>

<style scoped>
.panel { min-width: 0; }
.panel-title { overflow-wrap: anywhere; }
.search { width: min(240px, 100%); }
nav { max-height: calc(100vh - 252px); overflow: auto; }
nav button { display: flex; align-items: center; gap: 8px; background: transparent; color: var(--color-text-1);
  border: 0; border-radius: 4px; padding: 9px 10px; width: 100%; cursor: pointer; text-align: left; font: inherit; }
nav button:hover { background: var(--color-fill-2); }
nav button.current { color: rgb(var(--primary-6)); background: var(--color-primary-light-1); }
nav button > span:first-of-type { flex: 1; min-width: 0; overflow-wrap: anywhere; }
small { display: block; color: var(--color-text-3); margin-top: 3px; }
@media (max-width: 880px) {
  nav { max-height: 128px; }
}
</style>
