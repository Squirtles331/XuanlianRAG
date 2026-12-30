<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watchEffect } from 'vue'
import { useAdmin } from '@/stores/admin'

const props = defineProps<{ kind: 'avatar' | 'logo' | 'favicon' }>()
const admin = useAdmin()
const title = { avatar: '头像', logo: '站点标志', favicon: '浏览器图标' }[props.kind]
const personal = props.kind === 'avatar'
const path = personal ? '/avatar' : '/brandImages/' + props.kind
const size = props.kind === 'favicon' ? 48 : 96
const current = computed(() => admin.view.images[props.kind])
const edit = computed(() => personal || admin.view.actions.includes('branding.edit'))
const remove = computed(() => personal || admin.view.actions.includes('branding.reset'))
const busy = computed(() => admin.busy || admin.stale)
const opened = ref(false)
const error = ref('')
const preview = ref<HTMLCanvasElement>()
const original = shallowRef<ImageBitmap>()
const zoom = ref(100)
const x = ref(50)
const y = ref(50)
let request = 0
function reset() {
  zoom.value = 100
  x.value = y.value = 50
}
function discard() {
  request++
  original.value?.close()
  original.value = undefined
  error.value = ''
}
function close() {
  discard()
  opened.value = false
}
onBeforeUnmount(discard)

async function choose(event: Event) {
  discard()
  const ticket = request
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  try {
    // 解码前校验 PNG 标志、首块及尺寸上限。原图仅在本地使用。
    if (file.size < 33 || file.size > 4 * 1024 * 1024) throw new Error()
    const header = new DataView(await file.slice(0, 24).arrayBuffer())
    const width = header.getUint32(16), height = header.getUint32(20)
    if (header.getUint32(0) !== 0x89504e47 || header.getUint32(4) !== 0x0d0a1a0a ||
        header.getUint32(8) !== 13 || header.getUint32(12) !== 0x49484452 ||
        !width || !height || width > 4096 || height > 4096) throw new Error()
    if (ticket !== request) return
    const decoded = await createImageBitmap(file)
    // 换图、关闭窗口、退出账号都会使旧选择失效，不能保留异步返回的位图。
    if (ticket !== request || !input.isConnected) {
      decoded.close()
      return
    }
    reset()
    original.value = decoded
  } catch {
    if (ticket === request) error.value = '无法读取图片，请选择不超过 4 MiB、宽高不超过 4096 像素的 PNG。'
  }
}

watchEffect(() => {
  const bitmap = original.value
  const pixels = preview.value?.getContext('2d')
  if (!bitmap || !pixels) return
  const side = Math.min(bitmap.width, bitmap.height) * 100 / zoom.value
  const left = (bitmap.width - side) * x.value / 100
  const top = (bitmap.height - side) * y.value / 100
  pixels.imageSmoothingQuality = 'high'
  pixels.clearRect(0, 0, size, size)
  pixels.drawImage(bitmap, left, top, side, side, 0, 0, size, size)
}, { flush: 'post' })

async function save() {
  if (!original.value || !preview.value || busy.value || !edit.value) return false
  const content = preview.value.toDataURL('image/png').split(',')[1]
  return admin.write(path, 'PUT', { content }, title + '已更新')
}
</script>

<template>
  <div class="image-actions">
    <a-button v-if="edit" size="small" :disabled="busy" @click="opened = true">
      <template #icon><icon-upload /></template>上传{{ title }}
    </a-button>
    <a-popconfirm v-if="remove && current" :content="'移除自定义' + title + '并恢复默认显示？'"
      @ok="admin.write(path, 'DELETE', undefined, title + '已恢复默认')">
      <a-link :disabled="busy">恢复默认{{ title }}</a-link>
    </a-popconfirm>
  </div>
  <a-modal v-if="opened" visible :title="'裁剪' + title" ok-text="保存图片" :mask-closable="false"
    :ok-button-props="{ disabled: busy || !original }" :closable="!admin.busy" :esc-to-close="!admin.busy"
    :on-before-ok="save" @cancel="close" @ok="close">
    <div class="stack">
      <label>选择 PNG 图片
        <input type="file" accept="image/png,.png" :disabled="busy" @change="choose" />
      </label>
      <div class="muted">原图不超过 4 MiB，宽高各不超过 4096 像素。仅上传裁剪后的 {{ size }} × {{ size }} 像素图片。</div>
      <a-alert v-if="error" type="error">{{ error }}</a-alert>
      <div v-if="original" class="crop">
        <canvas ref="preview" :class="{ circle: personal }" :width="size" :height="size" :aria-label="title + '裁剪预览'" />
        <div class="stack">
          <label>缩放比例 · {{ zoom }}%<input v-model.number="zoom" type="range" min="100" max="400" :disabled="busy" /></label>
          <label>水平位置<input v-model.number="x" type="range" min="0" max="100"
            :disabled="busy || (zoom === 100 && original.width <= original.height)" /></label>
          <label>垂直位置<input v-model.number="y" type="range" min="0" max="100"
            :disabled="busy || (zoom === 100 && original.height <= original.width)" /></label>
          <a-link :disabled="busy" @click="reset">重置裁剪</a-link>
        </div>
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
.image-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; }
.image-actions:empty { display: none; }
.crop { display: grid; grid-template-columns: 122px minmax(0,1fr); gap: 22px; align-items: center; }
canvas { width: 122px; height: 122px; background-color: var(--color-fill-2); border: 1px solid var(--color-border-2); }
.circle { border-radius: 50%; }
input { display: block; margin: 6px 0 0; width: 100%; max-width: 100%; accent-color: rgb(var(--primary-6)); }
@media (max-width: 460px) { .crop { grid-template-columns: minmax(0,1fr); justify-items: center; } .crop .stack { width: 100%; } }
</style>
