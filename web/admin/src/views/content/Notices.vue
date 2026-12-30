<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Message, type TableColumnData } from '@arco-design/web-vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import { useAdmin } from '@/stores/admin'
import { formatTime, localInput, newNotice, noticePayload, noticePhase, type Notice, type Schedule } from './model'

defineOptions({ name: 'ContentNotices' })
const admin = useAdmin()
const filters = ref({ keyword: '', status: '' })
const disabled = computed(() => admin.busy || admin.stale || !admin.view.admin)
const rows = computed(() => {
  const term = filters.value.keyword.trim().toLowerCase()
  return (admin.view.notices.notices as Notice[]).filter(row =>
    (!filters.value.status || noticePhase(row) === filters.value.status) &&
    (row.title + '\n' + row.content).toLowerCase().includes(term),
  )
})
const columns: TableColumnData[] = [
  { title: '公告标题', dataIndex: 'title', slotName: 'noticeTitle', minWidth: 205 },
  { title: '接收范围', dataIndex: 'allUsers', slotName: 'audience', width: 130 },
  { title: '状态', dataIndex: 'published', slotName: 'status', width: 100 },
  { title: '发布时间', dataIndex: 'publishAt', slotName: 'time', width: 180 },
  { title: '登录弹窗', dataIndex: 'popup', slotName: 'popup', width: 96 },
  { title: '操作', dataIndex: 'actions', slotName: 'actions', width: 185, fixed: 'right' },
]
const users = computed(() => (admin.view.users as { id: string, name: string, enabled: boolean }[]).map(user => ({
  value: user.id, label: user.name + (user.enabled ? '' : '（已停用）') + ' · ' + user.id,
})))
const detail = ref<Notice>()
const editing = ref(false)
const id = ref('')
const form = ref(newNotice())
const schedule = ref<Schedule>('draft')
const date = ref('')
const confirmation = ref<{ action: '发布' | '撤回' | '删除', row: Notice }>()
const phaseColors = { 草稿: 'gray', 待发布: 'orange', 已发布: 'green' }
const actions = { draft: '保存草稿', now: '立即发布', later: '定时发布' }
const placeholder = '搜索公告标题或正文'
const queryColumns: ColumnItem<typeof filters.value>[] = [
  {
    field: 'keyword', type: 'input', label: placeholder, span: { xs: 24, sm: 10, xl: 7 },
    props: { placeholder, maxLength: undefined }, slots: { prefix: IconSearch },
  },
  {
    field: 'status', type: 'select', label: '公告状态', span: { xs: 12, sm: 6, xl: 4 },
    props: {
      allowClear: false,
      options: [{ label: '全部状态', value: '' }, ...Object.keys(phaseColors).map(value => ({ value, label: value }))],
    },
  },
]
function reset() {
  filters.value = { keyword: '', status: '' }
}
function edit(row?: Notice) {
  id.value = row?.id || ''
  form.value = newNotice(row)
  const state = noticePhase(form.value)
  schedule.value = state === '已发布' ? 'now' : state === '待发布' ? 'later' : 'draft'
  date.value = localInput(form.value.publishAt)
  editing.value = true
}
function audience(row: Notice) {
  return row.allUsers ? '全部用户' : row.userIds.length + ' 名指定用户'
}
async function save() {
  if (disabled.value) return false
  let body
  try {
    body = noticePayload(form.value, schedule.value, date.value)
  } catch (e) {
    Message.warning(e instanceof Error ? e.message : '请核对公告内容')
    return false
  }
  return admin.write(id.value ? '/notices/' + id.value : '/notices', id.value ? 'PUT' : 'POST',
    body, { draft: '草稿已保存', now: '公告已发布', later: '已设置定时发布' }[schedule.value])
}
async function submitAction() {
  if (disabled.value || !confirmation.value) return false
  const { row, action } = confirmation.value
  const path = '/notices/' + row.id
  if (action === '删除') return admin.write(path, 'DELETE', undefined, '公告已删除')
  return admin.write(path, 'PUT', { ...newNotice(row), published: action === '发布', publishAt: '' }, '公告已' + action)
}
// 外部刷新改变版本后禁止把过期草稿写到新版本。
watch(() => admin.view.revision, () => {
  editing.value = false
  confirmation.value = undefined
  detail.value = undefined
})
</script>

<template>
  <section class="panel stack">
    <GiForm v-model="filters" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 6, xl: 3 } }" @reset="reset" />
    <PanelTable :columns="columns" :rows="rows">
      <template #toolbar>
        <a-button type="primary" :disabled="disabled" @click="edit()"><template #icon><icon-plus /></template>新增公告</a-button>
      </template>
      <template #noticeTitle="{ record }">
        <a-tag v-if="record.pinned" size="small" color="orange">置顶</a-tag>
        <button class="title" @click="detail = record">{{ record.title }}</button>
      </template>
      <template #audience="{ record }">{{ audience(record) }}</template>
      <template #status="{ record }">
        <a-tag :color="phaseColors[noticePhase(record)]">{{ noticePhase(record) }}</a-tag>
      </template>
      <template #time="{ record }">{{ formatTime(record.publishAt) }}</template>
      <template #popup="{ record }">{{ record.popup ? '是' : '否' }}</template>
      <template #actions="{ record }">
        <a-space>
          <a-link :disabled="disabled" @click="edit(record)">编辑</a-link>
          <a-link :disabled="disabled || (!record.allUsers && !record.userIds.length)"
            @click="confirmation = { action: record.published ? '撤回' : '发布', row: record }">
            {{ record.published ? '撤回' : '发布' }}
          </a-link>
          <a-link status="danger" :disabled="disabled" @click="confirmation = { action: '删除', row: record }">删除</a-link>
        </a-space>
      </template>
    </PanelTable>

    <a-drawer v-model:visible="editing" :title="id ? '编辑公告' : '新增公告'" width="min(580px, 100vw)"
      :ok-text="actions[schedule]" :ok-loading="admin.busy" :ok-button-props="{ disabled }" :on-before-ok="save"
      :mask-closable="false" unmount-on-close>
      <a-form layout="vertical" :model="form">
        <a-form-item label="公告标题" required>
          <a-input v-model="form.title" :max-length="100" show-word-limit placeholder="输入公告标题" />
        </a-form-item>
        <a-form-item label="公告正文" required>
          <a-textarea v-model="form.content" :auto-size="{ minRows: 7, maxRows: 13 }" :max-length="4000"
            show-word-limit placeholder="输入纯文本内容" />
        </a-form-item>
        <a-form-item label="接收范围" required>
          <a-radio-group v-model="form.allUsers">
            <a-radio :value="true">全部用户</a-radio>
            <a-radio :value="false">指定用户</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="!form.allUsers" label="接收人" required>
          <a-select v-model="form.userIds" :options="users" multiple allow-search allow-clear
            :placeholder="users.length ? '搜索用户姓名或标识' : '请先在用户管理中添加接收人'" />
        </a-form-item>
        <a-form-item label="发布方式" required>
          <a-radio-group v-model="schedule" type="button">
            <a-radio v-for="(label, key) in actions" :key="key" :value="key">{{ label }}</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item v-if="schedule === 'later'" label="发布时间" extra="按本地时间填写，实际投递时间由服务端决定。" required>
          <input v-model="date" class="date" aria-label="发布时间" type="datetime-local" />
        </a-form-item>
        <a-form-item label="展示设置">
          <a-space wrap>
            <a-checkbox v-model="form.pinned">置顶</a-checkbox>
            <a-checkbox v-model="form.popup">登录时弹窗提醒</a-checkbox>
          </a-space>
        </a-form-item>
      </a-form>
    </a-drawer>

    <a-drawer :visible="!!detail" title="公告详情" width="min(510px, 100vw)" :footer="false" @cancel="detail = undefined">
      <article v-if="detail" class="detail">
        <h2>{{ detail.title }}</h2>
        <a-space wrap>
          <a-tag>{{ noticePhase(detail) }}</a-tag>
          <span>{{ audience(detail) }}</span>
          <time class="muted">{{ formatTime(detail.publishAt) }}</time>
        </a-space>
        <a-divider />
        <p>{{ detail.content }}</p>
      </article>
    </a-drawer>
    <a-modal :visible="!!confirmation" :title="confirmation?.action + '公告'" width="min(440px, 94vw)"
      :ok-text="'确认' + confirmation?.action" :ok-loading="admin.busy" :ok-button-props="{ disabled }"
      :on-before-ok="submitAction" @cancel="confirmation = undefined">
      <div v-if="confirmation" class="detail">
        <strong>{{ confirmation.row.title }}</strong>
        <p v-if="confirmation.action === '删除'">此操作会同时删除所有收件人的消息和阅读记录，且无法撤销。</p>
        <p v-else-if="confirmation.action === '撤回'">消息将从收件箱撤回，公告保留为草稿。</p>
        <p v-else>立即发送给{{ audience(confirmation.row) }}？</p>
      </div>
    </a-modal>
  </section>
</template>

<style scoped>
.title { border: 0; background: transparent; color: rgb(var(--primary-6)); font: inherit; cursor: pointer; text-align: left; overflow-wrap: anywhere; }
.title:hover { text-decoration: underline; }
.date { border: 1px solid var(--color-border-2); border-radius: 4px; padding: 8px; color: inherit; background: var(--color-bg-1); }
.detail { overflow-wrap: anywhere; }
.detail p { white-space: pre-wrap; line-height: 1.8; }
</style>
