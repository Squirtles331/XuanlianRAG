<!-- ContiNew Admin UI v4.2.0 · Apache-2.0。本项目适配后使用原生详情按钮，附加用户标识。 -->
<template>
  <a-space fill class="cell-avatar">
    <Avatar :name="props.name" :size="30" />
    <div>
      <button v-if="props.isLink" type="button" @click="emit('click')">{{ props.name }}</button>
      <span v-else>{{ props.name }}</span>
      <small v-if="props.identifier" class="muted" :title="props.identifier">{{ props.identifier }}</small>
    </div>
  </a-space>
</template>

<script setup lang="ts">
import Avatar from '../Avatar/index.vue'

defineOptions({ name: 'GiCellAvatar' })

const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'click'): void
}>()

interface Props {
  identifier?: string
  name: string
  isLink?: boolean
}
</script>

<style scoped>
.cell-avatar :deep(.arco-space-item:last-child) { min-width: 0; }
button { border: 0; padding: 0; color: rgb(var(--primary-6)); cursor: pointer; font: inherit; background: transparent; text-align: left; overflow-wrap: anywhere; }
small { display: block; margin-top: 2px; text-overflow: ellipsis; overflow: hidden; white-space: nowrap; }
</style>
