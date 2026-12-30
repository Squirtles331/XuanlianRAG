<script setup lang="ts">
import { computed, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import { profilePayload, publicProfile, sampleAddress, type ObjectStoreProfile } from './objectStore'

const admin = useAdmin()
const saved = computed(() => admin.view.objectStore)
const locked = computed(() => !admin.view.admin || !admin.view.storage || admin.busy || admin.stale)
const draft = ref<ObjectStoreProfile>()
const clearing = ref(false)
const error = ref('')
const title = computed(() => saved.value ? '编辑对象存储' : '配置对象存储')
const half = { xs: 24, sm: 12 }
const fields: ColumnItem<ObjectStoreProfile>[] = [
  { field: 'endpoint', type: 'input', label: '服务端点', props: { placeholder: 'https://s3.example.com', maxLength: 261 },
    formItemProps: { required: true, extra: '只填小写 HTTPS 域名，不含端口、路径或结尾斜线。' } },
  { field: 'region', type: 'input', label: '区域', props: { placeholder: 'cn-north-1', maxLength: 48 },
    span: half, formItemProps: { required: true } },
  { field: 'bucket', type: 'input', label: '存储桶', props: { placeholder: 'demo-assets', maxLength: 63 },
    span: half, formItemProps: { required: true } },
  { field: 'prefix', type: 'input', label: '目录前缀', props: { placeholder: 'plant/docs（可选）', maxLength: 160 } },
  { field: 'pathStyle', label: '访问方式' },
  { field: 'accessKeyRef', type: 'input', label: '访问标识引用', props: { placeholder: 'KB_S3_ACCESS_ID', maxLength: 64 },
    span: half, formItemProps: { required: true } },
  { field: 'secretRef', type: 'input', label: '密钥引用', props: { placeholder: 'KB_S3_SECRET', maxLength: 64 },
    span: half, formItemProps: { required: true } },
]
// Arco 将默认的 aria-label 绑定在包装元素上，读屏器还需要输入框本身的标签。
for (const item of fields) {
  if (item.type === 'input') item.props = { ...item.props, inputAttrs: { 'aria-label': item.label } }
}

function edit() {
  if (locked.value) return
  error.value = ''
  draft.value = saved.value ? { ...saved.value } : {
    endpoint: '', region: '', bucket: '', prefix: '', pathStyle: true, accessKeyRef: '', secretRef: '',
  }
}

async function save() {
  if (!draft.value || locked.value) return
  let payload: ObjectStoreProfile
  try {
    payload = profilePayload(draft.value)
  } catch (cause) {
    error.value = (cause as Error).message
    return
  }
  error.value = ''
  if (await admin.write('/objectStore', 'PUT', payload, '对象存储参数已保存')) draft.value = undefined
}

function download() {
  if (!saved.value || locked.value) return
  const json = JSON.stringify(publicProfile(saved.value), null, 2)
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([json], { type: 'application/json' }))
  link.download = 'object-store.json'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

async function clear() {
  if (!saved.value || locked.value) return false
  return admin.write('/objectStore', 'DELETE', undefined, '对象存储配置已清除')
}
</script>

<template>
  <section class="panel stack" aria-label="S3 兼容对象存储">
    <div class="toolbar">
      <h2 class="panel-title">S3 兼容对象存储</h2>
      <a-tag :color="saved ? 'arcoblue' : 'gray'">{{ saved ? '已保存参数' : '未配置' }}</a-tag>
    </div>
    <a-alert>这里只保存参数和预览示例地址。文件仍保存在本机，不连接服务商，也不会迁移或外发文件。</a-alert>
    <template v-if="saved">
      <a-descriptions :column="1" bordered>
        <a-descriptions-item label="存储桶">{{ saved.bucket }}</a-descriptions-item>
        <a-descriptions-item label="区域">{{ saved.region }}</a-descriptions-item>
        <a-descriptions-item label="访问方式">{{ saved.pathStyle ? '路径式' : '虚拟主机式' }}</a-descriptions-item>
        <a-descriptions-item label="对象地址预览"><code>{{ sampleAddress(saved) }}</code></a-descriptions-item>
      </a-descriptions>
    </template>
    <a-empty v-else description="尚未配置对象存储" />
    <div class="toolbar">
      <a-button type="primary" :disabled="locked" @click="edit">{{ title }}</a-button>
      <template v-if="saved">
        <a-button :disabled="locked" @click="download"><template #icon><icon-download /></template>导出无密钥配置</a-button>
        <a-button status="danger" :disabled="locked" @click="clearing = true">清除配置</a-button>
      </template>
    </div>
    <a-drawer v-if="draft" visible :title="title" width="min(600px, 100vw)" :mask-closable="false"
      ok-text="保存配置" :ok-loading="admin.busy" :ok-button-props="{ disabled: locked }" @ok="save" @cancel="draft = undefined">
      <div class="stack">
        <a-alert type="warning">请填写以 KB_S3_ 开头的环境变量名，不要输入真实访问密钥。</a-alert>
        <GiForm v-model="draft" autocomplete="off" layout="vertical" :columns="fields" @submit-success="save">
          <template #pathStyle>
            <a-checkbox v-model="draft.pathStyle">使用路径式访问</a-checkbox>
          </template>
        </GiForm>
        <div class="muted">对象地址预览</div>
        <output aria-label="对象地址预览">{{ sampleAddress(draft) || '请填写有效的服务端点、存储桶和目录。' }}</output>
        <a-alert v-if="error" type="error">{{ error }}</a-alert>
        <a-alert v-if="admin.stale" type="warning">数据已发生变化，请关闭并刷新后重试。</a-alert>
      </div>
    </a-drawer>
    <a-modal v-model:visible="clearing" title="清除对象存储配置" ok-text="确认清除" width="min(440px, 94vw)"
      :ok-loading="admin.busy" :ok-button-props="{ status: 'danger', disabled: locked }" :on-before-ok="clear">
      清除已保存的参数和凭据引用名？本机文件将保留。
    </a-modal>
  </section>
</template>

<style scoped>
output { padding: 12px; background: var(--color-fill-2); border-radius: 6px; }
output, code, :deep(.arco-descriptions-item-value) { overflow-wrap: anywhere; }
</style>
