<script setup lang="ts">
defineOptions({ name: 'ChannelConfigurations' })

import { computed, ref } from 'vue'
import { Message, type TableColumnData } from '@arco-design/web-vue'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import GiCellStatus from '@/components/GiCell/GiCellStatus.vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { useAdmin } from '@/stores/admin'
import { actions, channelInfo, matchChannel, newConfig, titles, type Channel, type Config, type Kind } from './model'
import ImportDialog from './ImportDialog.vue'
import Editor from './Editor.vue'
import Preview from './Preview.vue'

const props = defineProps<{ kind: Kind }>()
const admin = useAdmin()
const sms = props.kind === 'sms'
const rows = computed<Channel[]>(() => admin.view.channels?.[props.kind] ?? [])
const locked = computed(() => admin.busy || admin.stale)
const filters = ref<{ keyword: string; state?: string }>({ keyword: '' })
const filtered = computed(() => rows.value.filter(row => matchChannel(row, filters.value.keyword, filters.value.state)))
const placeholder = sms ? '搜索配置、签名或模板编号' : '搜索配置、服务器或发件邮箱'
const queryColumns: ColumnItem<typeof filters.value>[] = [
  { field: 'keyword', type: 'input', label: placeholder, span: { xs: 24, sm: 11, xl: 7 },
    props: { placeholder }, slots: { prefix: IconSearch } },
  { field: 'state', type: 'select', label: '配置状态', span: { xs: 12, sm: 6, xl: 4 },
    props: { options: [
      { value: 'enabled', label: '已启用' }, { value: 'disabled', label: '已停用' }, { value: 'default', label: '默认配置' },
    ] } },
]
const columns: TableColumnData[] = [
  { title: '配置名称', dataIndex: 'name', slotName: 'identity', width: 210 },
  { title: sms ? '短信厂商' : '加密方式', dataIndex: 'mode', slotName: 'mode', width: 150 },
  { title: sms ? '模板编号' : 'SMTP 服务器', dataIndex: 'target', slotName: 'target', width: 225 },
  { title: '状态', dataIndex: 'enabled', slotName: 'state', width: 100 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', fixed: 'right', width: 250 },
]
const importing = ref(false)
const preview = ref<Channel>()
const editing = ref<{ initial: Config; imported?: boolean; id?: string }>()
const pending = ref<{ row: Channel; action: keyof typeof actions; revision: number }>()
const replacement = computed(() => rows.value.find(item => item.enabled && item.id !== pending.value?.row.id))
function confirm(row: Channel, action: keyof typeof actions) {
  pending.value = { row, action, revision: admin.view.revision }
}

async function submit() {
  if (locked.value || !pending.value) return
  const { row, action, revision } = pending.value
  if (revision !== admin.view.revision) return Message.warning('数据已更新，请重新选择配置')
  const remove = action === 'delete'
  if (await admin.write('/' + props.kind + '/' + row.id, remove ? 'DELETE' : 'PUT', remove ? undefined : { action },
    '已' + actions[action])) pending.value = undefined
}

function saved() {
  if (!editing.value?.id) filters.value = { keyword: '' }
  editing.value = undefined
}
</script>

<template>
  <GiForm v-model="filters" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 5, xl: 3 } }"
    @reset="filters = { keyword: '' }" />
  <PanelTable :rows="filtered" :columns="columns">
    <template #toolbar>
      <a-button type="primary" :disabled="locked || rows.length >= 32" @click="editing = { initial: newConfig(kind) }">
        <template #icon><icon-plus /></template>新增{{ titles[kind] }}
      </a-button>
      <a-button :disabled="locked || rows.length >= 32" @click="importing = true">
        <template #icon><icon-upload /></template>导入配置
      </a-button>
    </template>
    <template #identity="{ record }">
      <a-space wrap><a-link @click="preview = record">{{ record.name }}</a-link><a-tag v-if="record.primary" color="arcoblue">默认</a-tag></a-space>
      <div class="channel-meta">{{ channelInfo(record).sender }}</div>
    </template>
    <template #mode="{ record }">{{ channelInfo(record).mode }}</template>
    <template #target="{ record }">
      {{ channelInfo(record).target }}
      <div v-if="channelInfo(record).detail" class="channel-meta">{{ channelInfo(record).detail }}</div>
    </template>
    <template #state="{ record }"><GiCellStatus :status="record.enabled ? 1 : 2" /></template>
    <template #actions="{ record }">
      <div class="channel-actions">
        <a-link @click="preview = record">预览</a-link>
        <a-link :disabled="locked" @click="editing = { initial: record, id: record.id }">编辑</a-link>
        <a-link :disabled="locked" @click="confirm(record, record.enabled ? 'disable' : 'enable')">
          {{ record.enabled ? '停用' : '启用' }}
        </a-link>
        <a-link v-if="record.enabled && !record.primary" :disabled="locked" @click="confirm(record, 'default')">设为默认</a-link>
        <a-link status="danger" :disabled="locked" @click="confirm(record, 'delete')">删除</a-link>
      </div>
    </template>
  </PanelTable>
  <div class="channel-meta">最多保存 32 条配置。系统仅保存参数和凭据引用名，启用后也不会连接外部服务或发送消息。</div>

  <ImportDialog v-if="importing" :kind="kind" @close="importing = false" @preview="editing = { initial: $event, imported: true }" />
  <Preview v-if="preview" :row="preview" @close="preview = undefined" />
  <Editor v-if="editing" v-bind="editing" :kind="kind" :rows="rows" @close="editing = undefined" @saved="saved" />
  <a-modal v-if="pending" visible :title="actions[pending.action] + titles[kind]" :ok-text="'确认' + actions[pending.action]"
    :ok-button-props="{ status: pending.action === 'delete' ? 'danger' : 'normal', disabled: admin.stale }"
    :ok-loading="admin.busy" @ok="submit" @cancel="pending = undefined">
    确认对「{{ pending.row.name }}」执行“{{ actions[pending.action] }}”操作？
    <p v-if="pending.row.primary">{{ replacement ? '「' + replacement.name + '」将成为默认配置。' : '操作后将没有可用的默认配置。' }}</p>
    <p v-if="pending.action === 'delete'">删除后无法恢复。</p>
  </a-modal>
</template>
