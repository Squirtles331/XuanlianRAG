<script setup lang="ts">
import { ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import { download, logSample, parseConfig, parseLogs, samples, statuses, titles, vendors,
  type Config, type Kind, type LogInput } from './model'

const props = defineProps<{ kind: Kind | 'smsLogs' }>()
const emit = defineEmits<{ close: []; preview: [Config]; imported: [] }>()
const admin = useAdmin()
const revision = admin.view.revision
const logs = props.kind === 'smsLogs'
const limit = logs ? 64 : 16
const source = ref<Config>()
const rows = ref<LogInput[]>([])
const error = ref('')
function template() {
  const data = props.kind === 'smsLogs' ? { rows: [logSample] } : samples[props.kind]
  download((logs ? 'sms-logs' : props.kind) + '-template.json', JSON.stringify(data, null, 2))
}

async function select(event: Event) {
  source.value = undefined
  rows.value = []
  error.value = ''
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (!file.size || file.size > limit * 1024) {
    error.value = '请选择 ' + limit + ' KiB 以内的非空文件。'
    return
  }

  // 关闭、换文件、退出登录时，丢弃未完成的读取，不把原文和解析错误回显到页面。
  const current = () => input.isConnected && input.files?.[0] === file
  try {
    const bytes = await file.arrayBuffer()
    if (!current()) return
    const raw = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
    if (props.kind === 'smsLogs') {
      const result = parseLogs(raw)
      const available = 500 - (admin.view.smsLogs?.rows.length ?? 0)
      if (result.length > available) error.value = '最多还能导入 ' + available + ' 条记录。'
      else rows.value = result
    } else source.value = parseConfig(props.kind, raw)
  } catch {
    if (current()) error.value = logs ? '请检查脱敏号码、时间、状态和字段格式，按模板重新选择文件。' : '请检查模板字段及凭据引用。'
  }
}

async function submit() {
  if (admin.busy || admin.stale) return
  if (admin.view.revision !== revision) {
    error.value = '数据已更新，请关闭并重新导入。'
    return
  }
  if (source.value) emit('preview', source.value)
  else if (rows.value.length && await admin.write('/smsLogs', 'POST', { rows: rows.value }, '已导入 ' + rows.value.length + ' 条短信日志')) {
    emit('imported')
  } else return
  emit('close')
}
</script>

<template>
  <a-modal visible :title="'导入' + (kind === 'smsLogs' ? '短信日志' : titles[kind])"
    :mask-closable="false" :ok-text="logs ? '确认导入' : '预览并编辑'" :ok-loading="admin.busy"
    :ok-button-props="{ disabled: admin.stale || (!source && !rows.length) }" @ok="submit" @cancel="$emit('close')">
    <a-alert>{{ logs ? '仅导入脱敏记录。请勿填写完整号码、正文、密钥或验证码。'
      : '配置仅允许引用凭据变量名，禁止填写真实密钥。导入后可预览和修改。' }}</a-alert>
    <p>UTF-8 JSON 文件，最大 {{ limit }} KiB，每次 {{ logs ? '1 至 100 条日志' : '1 条配置' }}。</p>
    <a-link @click="template"><template #icon><icon-download /></template>下载 JSON 模板</a-link>
    <details v-if="logs">
      <summary>查看字段规范</summary>
      <p>provider 可选 ALIYUN、TENCENT。reference 为 SMS- 加 8 位大写字母或数字。</p>
      <p>recipient 为 7 个星号和 4 位尾号。eventAt 使用 2000 至 2099 年的 UTC 秒。</p>
      <p>status 为 SENT 或 DELIVERED 时，reason 填 NONE。FAILED 时填 INVALID_NUMBER、REJECTED、RATE_LIMIT、EXPIRED 或 UNKNOWN。</p>
      <p>同一厂商同一引用最多一条发送记录和一条最终回执，尾号应一致，回执时间不能早于发送时间。</p>
    </details>
    <label class="picker">{{ logs ? '选择脱敏日志' : '选择配置文件' }}
      <input type="file" accept=".json,application/json" :disabled="admin.busy" @change="select">
    </label>
    <a-alert v-if="error" type="error">{{ error }}</a-alert>
    <a-alert v-if="source" type="success">已读取 1 条配置，请预览并核对后再保存。</a-alert>
    <div v-if="rows.length" aria-live="polite">
      <strong>将导入 {{ rows.length }} 条记录</strong>
      <div class="log-list">
        <p v-for="(item, i) in rows" :key="i">{{ item.reference }} · {{ vendors[item.provider] }} · {{ item.recipient }} · {{ statuses[item.status] }}</p>
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
details { margin-top: 12px; line-height: 1.6; }
summary { cursor: pointer; }
.picker { display: grid; gap: 12px; margin: 18px 0; padding: 18px; border: 1px dashed var(--color-border-3); border-radius: 6px; }
input { width: 100%; min-width: 0; }
input::file-selector-button { padding: 7px 12px; margin-right: 12px; border: 0; border-radius: 4px; cursor: pointer; color: rgb(var(--primary-6)); background: var(--color-primary-light-1); }
.log-list { max-height: 24vh; overflow: auto; color: var(--color-text-2); }
</style>
