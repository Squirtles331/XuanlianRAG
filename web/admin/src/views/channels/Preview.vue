<script setup lang="ts">
defineOptions({ name: 'ChannelPreview' })

import { computed, reactive } from 'vue'
import { channelInfo, smsTemplate, type Channel } from './model'

const props = defineProps<{ row: Channel }>()
defineEmits<{ close: [] }>()
const sms = 'provider' in props.row
const named = sms && props.row.provider === 'ALIYUN'
const placeholder = named ? '$' + '{device}' : '{1}'
const values = reactive(new Map<string, string>())
const form = reactive({ subject: '设备巡检提醒', body: '设备 ' + (sms ? placeholder : 'A01') + ' 的巡检已完成。' })
const template = computed(() => smsTemplate(form.body, named))
const content = computed(() => {
  const row = props.row
  return 'provider' in row ? '【' + row.signature + '】' + template.value.render(values)
    : row.sender + ' <' + row.from + '>\n' + form.subject + '\n\n' + form.body
})
</script>

<template>
  <a-modal visible :title="sms ? '短信预览' : '邮件预览'" :hide-cancel="true" ok-text="关闭" @ok="$emit('close')" @cancel="$emit('close')">
    <a-alert>
      <template #title>{{ row.name }} · {{ channelInfo(row).mode }} · {{ channelInfo(row).target }}</template>
      仅在本机预览示例文本。系统不会读取凭据、连接服务商或发送消息。关闭后清除内容。
    </a-alert>
    <a-form :model="form" layout="vertical" class="message-preview">
      <a-form-item v-if="!sms" label="示例主题" field="subject">
        <a-input v-model="form.subject" aria-label="示例主题" :max-length="100" />
      </a-form-item>
      <a-form-item :label="sms ? '示例模板' : '示例正文'" field="body">
        <a-textarea v-model="form.body" :aria-label="sms ? '示例模板' : '示例正文'" :max-length="sms ? 500 : 2000" show-word-limit />
        <template v-if="sms" #extra>使用 {{ placeholder }} 格式的{{ named ? '命名参数' : '连续编号' }}，最多 8 个参数。</template>
      </a-form-item>
      <div v-if="sms" class="params">
        <a-form-item v-for="key in template.keys" :key="key" :label="'参数 ' + key">
          <a-input :model-value="values.get(key) ?? 'A01'" :aria-label="'参数 ' + key" :max-length="64"
            @update:model-value="values.set(key, $event)" />
        </a-form-item>
      </div>
    </a-form>
    <a-alert v-if="sms && template.invalid" type="error">模板参数格式有误，请检查参数和数量。</a-alert>
    <pre v-else aria-live="polite">{{ content }}</pre>
  </a-modal>
</template>

<style scoped>
.message-preview { margin-top: 16px; }
.params { width: 100%; display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); column-gap: 12px; }
pre { margin: 0; padding: 16px; border-radius: 6px; background: var(--color-fill-2); font: inherit; line-height: 1.6;
  white-space: pre-wrap; overflow-wrap: anywhere; max-height: 28vh; overflow: auto; }
</style>
