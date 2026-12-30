<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useAdmin } from '@/stores/admin'

defineOptions({ name: 'ImageEditor' })
const props = defineProps<{ kind: 'avatar' | 'logo' | 'favicon' }>()
const admin = useAdmin()
const personal = props.kind === 'avatar'
const label = { avatar: '头像', logo: '站点标志', favicon: '浏览器图标' }[props.kind]
const path = personal ? '/avatar' : '/brandImages/' + props.kind
const size = props.kind === 'favicon' ? 48 : 96
const src = computed(() => admin.view.images?.[props.kind])
const disabled = computed(() => admin.busy || admin.stale)
const error = ref('')
const open = ref(false)
const ready = ref(false)
const preview = ref<HTMLCanvasElement>()
const zoom = ref(100)
const x = ref(50)
const y = ref(50)
let bitmap: ImageBitmap | undefined
let serial = 0

function clear() {
  serial++
  bitmap?.close()
  bitmap = undefined
  ready.value = false
  error.value = ''
}
onBeforeUnmount(clear)
watch([zoom, x, y], draw)
function draw() {
  const ctx = preview.value?.getContext('2d')
  if (!ctx || !bitmap) return
  const { width, height } = bitmap
  const side = Math.min(width, height) * 100 / zoom.value
  ctx.clearRect(0, 0, size, size)
  ctx.drawImage(bitmap, (width-side)*x.value/100, (height-side)*y.value/100, side, side, 0, 0, size, size)
}
async function select(event: Event) {
  clear()
  const ticket = serial
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file) return
  try {
    if (file.size < 33 || file.size > 4194304) throw new Error()
    // 在解码之前校验 PNG 签名、首块与宽高，避免在浏览器中展开超大位图。
    const header = new DataView(await file.slice(0, 24).arrayBuffer())
    const width = header.getUint32(16), height = header.getUint32(20)
    if (header.getUint32(0) !== 0x89504e47 || header.getUint32(4) !== 0x0d0a1a0a
      || header.getUint32(8) !== 13 || header.getUint32(12) !== 0x49484452
      || !width || !height || width > 4096 || height > 4096) throw new Error()
    const image = await createImageBitmap(file)
    if (ticket !== serial) return image.close()
    bitmap = image
    zoom.value = 100
    x.value = y.value = 50
    ready.value = true
    await nextTick()
    draw()
  } catch {
    if (ticket === serial) error.value = '请选择有效的 PNG 图片，大小和尺寸须符合下方限制。'
  }
}
async function save() {
  if (!ready.value || !preview.value || disabled.value) return false
  const content = preview.value.toDataURL('image/png').split(',')[1]
  return admin.write(path, 'PUT', { content }, label + '已更新')
}
</script>

<template>
  <div class="image-actions">
    <template v-if="!personal">
      <img v-if="src" :src="'data:image/png;base64,' + src" :alt="label" />
      <span v-else class="placeholder"><icon-file /></span>
      <span>{{ label }}</span>
    </template>
    <a-link v-if="personal || admin.canAction('branding.edit')" :disabled="disabled" @click="open = true">上传{{ label }}</a-link>
    <a-popconfirm v-if="src && (personal || admin.canAction('branding.reset'))" :content="'确认恢复默认' + label + '？'"
      @ok="admin.write(path, 'DELETE', undefined, label + '已恢复')">
      <a-link :disabled="disabled">恢复默认{{ label }}</a-link>
    </a-popconfirm>
  </div>
  <a-modal v-model:visible="open" unmount-on-close :title="'裁剪' + label" ok-text="保存图片" width="min(460px, 94vw)"
    :ok-button-props="{ disabled: disabled || !ready }" :on-before-ok="save" @close="clear">
    <input type="file" accept="image/png,.png" aria-label="选择 PNG 图片" @change="select" />
    <p class="muted">原图限 4 MiB，宽高各不超过 4096 像素。只上传 {{ size }} × {{ size }} 像素的裁剪结果。</p>
    <a-alert v-if="error" type="error">{{ error }}</a-alert>
    <div v-if="ready" class="crop">
      <canvas ref="preview" :width="size" :height="size" :class="{ round: personal }" />
      <div>
        <label>缩放<input v-model.number="zoom" type="range" min="100" max="400" /></label>
        <label>水平<input v-model.number="x" type="range" /></label>
        <label>垂直<input v-model.number="y" type="range" /></label>
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
.image-actions,.crop,label { display:flex; align-items:center; flex-wrap:wrap; gap:10px; margin-top:12px; }
.image-actions img,.placeholder { width:36px; height:36px; border-radius:6px; }
.placeholder { display:grid; place-items:center; color:rgb(var(--primary-6)); background:var(--color-fill-2); }
.crop { justify-content:space-evenly; padding:12px; background:var(--color-fill-1); }
.round { border-radius:50%; }
input { max-width:100%; }
.muted { line-height:1.7; }
</style>
