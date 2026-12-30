<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { useAdmin } from '@/stores/admin'
import {
  download, emptyDraft, invalidConfig, options, parseConfig, readUtf8, samples, smsPreview, tlsLabels, vendors,
  type Channel, type Draft, type Kind,
} from './channels'

defineOptions({ name: 'AdminChannels' })
const route = useRoute()
const admin = useAdmin()
const kind = computed<Kind>(() => route.name === 'mail' ? 'mail' : 'sms')
const sms = computed(() => kind.value === 'sms')
const title = computed(() => sms.value ? '短信配置' : '邮件配置')
const prefix = computed(() => sms.value ? 'KB_SMS_' : 'KB_MAIL_')
const source = computed(() => admin.view.channels?.[kind.value])
const rows = computed<Channel[]>(() => source.value ?? [])
const locked = computed(() => admin.busy || admin.stale)
const full = computed(() => locked.value || rows.value.length >= 32)
const filters = ref({ needle: '', status: '' })
const queryColumns = computed<ColumnItem<typeof filters.value>[]>(() => [
  { field: 'needle', label: '配置查询', type: 'input-search', span: { xs: 24, sm: 12, xl: 7 },
    props: { placeholder: sms.value ? '搜索名称、签名、模板或厂商' : '搜索名称、域名、发件人或邮箱' } },
  { field: 'status', label: '配置状态', type: 'select', span: { xs: 12, sm: 6, xl: 4 },
    props: { placeholder: '配置状态', options: options({ on: '已启用', off: '已停用', primary: '默认配置' }) } },
])
const columns = computed(() => [
  { title: '配置名称', slotName: 'name', width: 160 },
  { title: sms.value ? '短信厂商' : '服务器', slotName: 'vendor', width: sms.value ? 130 : 210 },
  { title: sms.value ? '签名与模板' : '发件人', slotName: 'detail', width: 185 },
  { title: '状态', slotName: 'status', width: 90 },
  { title: '操作', slotName: 'actions', width: 298 },
])
function context(row: Channel) {
  return 'provider' in row ? vendors[row.provider] : row.host + ':' + row.port
}
const filtered = computed(() => rows.value.filter(row => {
  const { needle, status } = filters.value
  if ((status === 'on' && !row.enabled) || (status === 'off' && row.enabled) || (status === 'primary' && !row.primary)) return false
  const fields = 'provider' in row ? [row.signature, row.templateId, row.appId] : [row.from, row.sender]
  return [row.name, context(row), ...fields].some(field => field.toLowerCase().includes(needle.trim().toLowerCase()))
}))
function reset() { filters.value = { needle: '', status: '' } }

const mode = ref<'import' | 'edit' | 'preview' | ''>('')
const draft = ref<Draft>(emptyDraft(kind.value))
const original = ref('')
const error = ref('')
const candidate = ref<Draft>()
const forced = computed(() => !rows.value.some(row => row.id !== original.value && row.primary))
const caption = computed(() => (original.value ? '编辑' : candidate.value ? '导入预览 · ' : '新增') + title.value)
const subject = ref('')
const text = ref('')
const params = ref<Record<string, string>>(Object.create(null))
const preview = computed(() => {
  const row = draft.value
  if ('provider' in row) return smsPreview(row, text.value, params.value)
  return { keys: [], output: row.sender + ' <' + row.from + '>\n' + subject.value + '\n\n' + text.value }
})
let serial = 0

function close() {
  serial++
  mode.value = ''
  candidate.value = undefined
  original.value = subject.value = text.value = error.value = ''
  params.value = Object.create(null)
  draft.value = emptyDraft(kind.value)
}
onBeforeUnmount(close)
watch(kind, () => { close(); reset() })

function edit(row?: Channel, previewing = false) {
  error.value = ''
  if (row) {
    const { id, ...values } = row
    draft.value = values
    original.value = id
  } else draft.value = candidate.value ? { ...candidate.value } : emptyDraft(kind.value)
  if (previewing) {
    subject.value = '设备巡检提醒'
    text.value = !('provider' in draft.value) ? '示例设备 A01 的巡检已完成。'
      : draft.value.provider === 'ALIYUN' ? '设备 ${device} 的巡检已完成。' : '设备 {1} 的巡检已完成。'
    mode.value = 'preview'
  } else {
    syncDefault()
    mode.value = 'edit'
  }
}
function syncDefault() {
  const row = draft.value
  row.primary = row.enabled && (forced.value || row.primary)
}
function syncPort() {
  const row = draft.value
  if ('tls' in row && [465, 587].includes(row.port)) row.port = row.tls === 'SSL' ? 465 : 587
}

async function load(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  const ticket = ++serial
  error.value = ''
  candidate.value = undefined
  if (!file) return
  try {
    const raw = await readUtf8(file, 16384)
    // 取消、重选或退出后不再接纳先前的文件，不允许读取回调自动提交。
    if (ticket === serial) candidate.value = parseConfig(kind.value, raw)
  } catch {
    if (ticket === serial) error.value = '无法导入，请检查文件大小、模板字段和凭据引用。'
  }
}
async function save() {
  if (locked.value || mode.value !== 'edit') return
  const row = { ...draft.value }
  if ('provider' in row && row.provider === 'ALIYUN') row.appId = ''
  syncDefault()
  row.primary = draft.value.primary
  error.value = invalidConfig(row)
  if (error.value) return
  const id = original.value
  const ok = await admin.write('/' + kind.value + (id ? '/' + id : ''), id ? 'PUT' : 'POST', row, title.value + '已保存')
  if (ok) { close(); reset() }
}
function change(row: Channel, action: 'default' | 'enable' | 'disable' | 'delete') {
  if (locked.value) return
  const remove = action === 'delete'
  return admin.write('/' + kind.value + '/' + row.id, remove ? 'DELETE' : 'PUT', remove ? undefined : { action },
    remove ? '已删除配置' : '已更新配置')
}
function warning(row: Channel, action: string) {
  const another = rows.value.find(item => item.enabled && item.id !== row.id)
  const note = another ? '将自动改用「' + another.name + '」。' : '操作后没有已启用的默认配置。'
  return '确认' + action + '「' + row.name + '」？' + (row.primary ? note : '')
}
</script>
<template>
  <section v-if="admin.view.admin && source" class="panel stack">
    <GiForm v-model="filters" search :columns="queryColumns" @reset="reset" />
    <PanelTable :rows="filtered" :columns="columns">
      <template #toolbar>
        <a-button type="primary" :disabled="full" @click="edit()"><template #icon><icon-plus /></template>新增{{ title }}</a-button>
        <a-button :disabled="full" @click="mode='import'"><template #icon><icon-upload /></template>导入配置</a-button>
        <span class="muted">仅保存配置与离线预览，不发送消息</span>
      </template>
      <template #name="{record}">{{ record.name }} <a-tag v-if="record.primary" color="arcoblue">默认</a-tag></template>
      <template #vendor="{record}">{{ context(record) }}<div v-if="!sms" class="muted">{{ tlsLabels[record.tls as keyof typeof tlsLabels] }}</div></template>
      <template #detail="{record}">{{ sms ? record.signature : record.sender }}<div class="muted">{{ sms ? record.templateId : record.from }}</div></template>
      <template #status="{record}"><a-tag :color="record.enabled ? 'green' : 'gray'">{{ record.enabled ? '已启用' : '已停用' }}</a-tag></template>
      <template #actions="{record}">
        <a-space wrap>
          <a-link @click="edit(record,true)">预览</a-link>
          <a-link :disabled="locked" @click="edit(record)">编辑</a-link>
          <a-popconfirm :content="warning(record,record.enabled ? '停用' : '启用')" @ok="change(record,record.enabled ? 'disable' : 'enable')">
            <a-link :disabled="locked">{{ record.enabled ? '停用' : '启用' }}</a-link>
          </a-popconfirm>
          <a-popconfirm v-if="record.enabled && !record.primary" content="确认改用此配置作为默认项？" @ok="change(record,'default')">
            <a-link :disabled="locked">设为默认</a-link>
          </a-popconfirm>
          <a-popconfirm type="warning" :content="warning(record,'删除')" @ok="change(record,'delete')">
            <a-link status="danger" :disabled="locked">删除</a-link>
          </a-popconfirm>
        </a-space>
      </template>
    </PanelTable>

    <a-modal v-if="mode==='import'" visible :title="'导入'+title" ok-text="预览并编辑" :ok-button-props="{disabled:!candidate || full}"
      @ok="edit()" @cancel="close">
      <div class="stack">
        <a-alert>请使用单条 UTF-8 JSON，最多 16 KiB。凭据仅填写 {{ prefix }} 开头的环境变量名。</a-alert>
        <a-link @click="download(kind+'-template.json',JSON.stringify(samples[kind],null,2))">下载 JSON 模板</a-link>
        <input aria-label="选择配置文件" type="file" accept=".json,application/json" @change="load">
        <span v-if="candidate" role="status">已读取 1 条配置，请预览并确认后再保存。</span>
        <a-alert v-if="error" type="error">{{ error }}</a-alert>
      </div>
    </a-modal>
    <a-drawer v-if="mode==='edit'" visible :title="caption" width="min(540px,100vw)" :mask-closable="false" :ok-loading="admin.busy"
      :ok-text="candidate ? '确认保存' : '保存'" :ok-button-props="{disabled: locked}" @ok="save" @cancel="close">
      <a-alert>凭据仅填写两个不同的 {{ prefix }} 环境变量名。请勿输入真实账号、密钥或授权码。</a-alert>
      <a-form :model="draft" layout="vertical" :disabled="locked" class="channel-fields" @submit-success="save">
        <a-form-item class="wide" label="配置名称" required><a-input v-model="draft.name" :max-length="48" placeholder="配置名称" /></a-form-item>
        <template v-if="'provider' in draft">
          <a-form-item label="短信厂商" required><a-select v-model="draft.provider" :options="options(vendors)" /></a-form-item>
          <a-form-item label="短信签名" required><a-input v-model="draft.signature" :max-length="30" placeholder="填写签名，不含方头括号" /></a-form-item>
          <a-form-item label="模板编号" required><a-input v-model="draft.templateId" :max-length="36" :placeholder="draft.provider==='ALIYUN'?'SMS_10001':'10001'" /></a-form-item>
          <a-form-item v-if="draft.provider==='TENCENT'" label="应用编号" required><a-input v-model="draft.appId" :max-length="32" placeholder="腾讯云 SDK AppID" /></a-form-item>
          <a-form-item class="wide" label="访问标识引用" required><a-input v-model="draft.accessKeyRef" :max-length="64" placeholder="KB_SMS_DEVICE_ID" /></a-form-item>
          <a-form-item class="wide" label="密钥引用" required><a-input v-model="draft.secretRef" :max-length="64" placeholder="KB_SMS_DEVICE_SECRET" /></a-form-item>
        </template>
        <template v-else>
          <a-form-item class="wide" label="SMTP 服务器" required><a-input v-model="draft.host" :max-length="253" placeholder="smtp.example.com" /></a-form-item>
          <a-form-item label="加密方式" required><a-select v-model="draft.tls" :options="options(tlsLabels)" @change="syncPort" /></a-form-item>
          <a-form-item label="端口" required><a-input-number v-model="draft.port" :min="1" :max="65535" :precision="0" /></a-form-item>
          <a-form-item label="发件人名称" required><a-input v-model="draft.sender" :max-length="48" placeholder="发件人名称" /></a-form-item>
          <a-form-item label="发件邮箱" required><a-input v-model="draft.from" :max-length="254" placeholder="notice@example.com" /></a-form-item>
          <a-form-item class="wide" label="账号引用" required><a-input v-model="draft.usernameRef" :max-length="64" placeholder="KB_MAIL_USER" /></a-form-item>
          <a-form-item class="wide" label="授权码引用" required><a-input v-model="draft.passwordRef" :max-length="64" placeholder="KB_MAIL_PASSWORD" /></a-form-item>
        </template>
        <a-checkbox v-model="draft.enabled" @change="syncDefault">启用配置</a-checkbox>
        <a-checkbox v-model="draft.primary" :disabled="!draft.enabled || forced">设为默认</a-checkbox>
      </a-form>
      <p v-if="forced" class="muted">本类首次启用的配置将自动设为默认。</p>
      <a-alert v-if="error" type="error">{{ error }}</a-alert>
    </a-drawer>
    <a-modal v-if="mode==='preview'" visible :title="(sms?'短信':'邮件')+'预览'" ok-text="关闭" :hide-cancel="true" @ok="close" @cancel="close">
      <div class="stack">
        <a-alert>{{ draft.name }} · 仅预览虚构示例，不连接服务商或发送消息。</a-alert>
        <a-input v-if="!sms" v-model="subject" :max-length="100" placeholder="示例主题" />
        <a-textarea v-model="text" :max-length="sms ? 500 : 2000" :placeholder="sms?'示例模板':'示例正文'" />
        <div v-if="'provider' in draft" class="muted">最多 8 个参数，使用{{ draft.provider==='ALIYUN' ? '${device} 形式的名称' : '从 {1} 开始的连续编号' }}。</div>
        <label v-for="key in preview.keys" :key="key">参数 {{ key }}
          <a-input :model-value="params[key] ?? 'A01'" :max-length="64" @update:model-value="params[key]=$event" />
        </label>
        <pre class="channel-preview">{{ preview.output }}</pre>
      </div>
    </a-modal>
  </section>
  <a-result v-else status="403" title="无权访问该页面" />
</template>
<style scoped>
.channel-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:0 16px;margin:18px 0}
.wide{grid-column:1 / -1}
.channel-preview{white-space:pre-wrap;overflow-wrap:anywhere;border-radius:6px;background:var(--color-fill-2);margin:0;padding:16px;font:inherit}
input[type=file]{max-width:100%}
@media(max-width:480px){.channel-fields{grid-template-columns:minmax(0,1fr)}}
</style>
