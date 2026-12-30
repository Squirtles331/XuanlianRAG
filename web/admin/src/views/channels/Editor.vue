<script setup lang="ts">
defineOptions({ name: 'ChannelEditor' })

import { computed, ref } from 'vue'
import { Message } from '@arco-design/web-vue'
import { useAdmin } from '@/stores/admin'
import { configPayload, configError, modes, titles, vendors, type Channel, type Config, type Kind } from './model'

const props = defineProps<{ initial: Config; imported?: boolean; id?: string; kind: Kind; rows: Channel[] }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const admin = useAdmin()
const revision = admin.view.revision
const draft = ref<Config>({ ...props.initial })
const forced = computed(() => !props.rows.some(row => row.primary && row.id !== props.id))
const primary = computed({
  get: () => draft.value.enabled && (draft.value.primary || forced.value),
  set: (value: boolean) => { draft.value.primary = value },
})
const title = (props.imported ? '导入预览 · ' : props.id ? '编辑' : '新增') + titles[props.kind]
function updatePort() {
  const item = draft.value
  if ('port' in item && [465, 587].includes(item.port)) item.port = item.tls === 'SSL' ? 465 : 587
}

async function save() {
  if (admin.stale || admin.busy) return
  if (admin.view.revision !== revision) return Message.warning('数据已更新，请关闭并重新编辑')
  const body = configPayload(props.kind, { ...draft.value, primary: primary.value })
  const error = configError(body)
  if (error) return Message.warning(error)
  const service = '/' + props.kind + (props.id ? '/' + props.id : '')
  if (await admin.write(service, props.id ? 'PUT' : 'POST', body, titles[props.kind] + '已保存')) emit('saved')
}
</script>

<template>
  <a-drawer visible :width="550" :title="title" :mask-closable="false" :ok-text="imported ? '确认保存' : '保存'"
    :ok-loading="admin.busy" :ok-button-props="{ disabled: admin.stale }" @ok="save" @cancel="$emit('close')">
    <a-alert v-if="imported" class="import-note">请核对导入内容。确认保存后将新增一条配置。</a-alert>
    <a-form :model="draft" layout="vertical" auto-label-width @submit.prevent>
      <a-form-item label="配置名称" field="name" required>
        <a-input v-model="draft.name" aria-label="配置名称" :max-length="48" placeholder="请输入配置名称" />
      </a-form-item>
      <div v-if="'provider' in draft" class="channel-grid">
        <a-form-item label="短信厂商" field="provider" required>
          <a-select v-model="draft.provider" aria-label="短信厂商">
            <a-option v-for="(label, value) in vendors" :key="value" :value="value">{{ label }}</a-option>
          </a-select>
        </a-form-item>
        <a-form-item label="短信签名" field="signature" required>
          <a-input v-model="draft.signature" aria-label="短信签名" placeholder="填写签名，不含【】" :max-length="30" />
        </a-form-item>
        <a-form-item label="模板编号" field="templateId" required>
          <a-input v-model="draft.templateId" aria-label="模板编号" :placeholder="draft.provider === 'ALIYUN' ? 'SMS_10001' : '10001'" :max-length="36" />
        </a-form-item>
        <a-form-item v-if="draft.provider === 'TENCENT'" label="应用编号" field="appId" required>
          <a-input v-model="draft.appId" aria-label="应用编号" placeholder="腾讯云 SDK AppID" :max-length="32" />
        </a-form-item>
      </div>
      <template v-else>
        <a-form-item label="SMTP 服务器" field="host" required>
          <a-input v-model="draft.host" aria-label="SMTP 服务器" placeholder="smtp.example.com" :max-length="253" />
        </a-form-item>
        <div class="channel-grid">
          <a-form-item label="加密方式" field="tls" required>
            <a-select v-model="draft.tls" aria-label="加密方式" @change="updatePort">
              <a-option v-for="(label, value) in modes" :key="value" :value="value">{{ label }}</a-option>
            </a-select>
          </a-form-item>
          <a-form-item label="端口" field="port" required>
            <a-input-number v-model="draft.port" aria-label="端口" :min="1" :max="65535" :precision="0" />
          </a-form-item>
          <a-form-item label="发件人名称" field="sender" required>
            <a-input v-model="draft.sender" aria-label="发件人名称" placeholder="设备服务" :max-length="48" />
          </a-form-item>
          <a-form-item label="发件邮箱" field="from" required>
            <a-input v-model="draft.from" aria-label="发件邮箱" placeholder="notice@example.com" :max-length="254" />
          </a-form-item>
        </div>
      </template>
      <a-alert class="import-note">仅填写以 {{ kind === 'sms' ? 'KB_SMS_' : 'KB_MAIL_' }} 开头的环境变量名。请勿填写实际账号、密码或密钥。</a-alert>
      <div v-if="'provider' in draft" class="channel-grid">
        <a-form-item label="访问标识引用" field="accessKeyRef" required>
          <a-input v-model="draft.accessKeyRef" aria-label="访问标识引用" placeholder="KB_SMS_DEVICE_ID" :max-length="64" autocomplete="off" />
        </a-form-item>
        <a-form-item label="密钥引用" field="secretRef" required>
          <a-input v-model="draft.secretRef" aria-label="密钥引用" placeholder="KB_SMS_DEVICE_SECRET" :max-length="64" autocomplete="off" />
        </a-form-item>
      </div>
      <div v-else class="channel-grid">
        <a-form-item label="账号引用" field="usernameRef" required>
          <a-input v-model="draft.usernameRef" aria-label="账号引用" placeholder="KB_MAIL_USER" :max-length="64" autocomplete="off" />
        </a-form-item>
        <a-form-item label="授权码引用" field="passwordRef" required>
          <a-input v-model="draft.passwordRef" aria-label="授权码引用" placeholder="KB_MAIL_PASSWORD" :max-length="64" autocomplete="off" />
        </a-form-item>
      </div>
      <a-space size="large">
        <a-space><a-switch v-model="draft.enabled" aria-label="启用配置" />启用配置</a-space>
        <a-space><a-switch v-model="primary" :disabled="!draft.enabled || forced" aria-label="设为默认" />设为默认</a-space>
      </a-space>
      <p v-if="forced" class="default-hint">启用后将自动作为默认配置。</p>
    </a-form>
  </a-drawer>
</template>

<style scoped>
.channel-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 14px; width: 100%; }
.import-note { margin-bottom: 18px; }
.default-hint { width: 100%; color: var(--color-text-3); font-size: 13px; }
@media (max-width: 500px) { .channel-grid { grid-template-columns: minmax(0, 1fr); } }
</style>
