<!-- ContiNew Admin UI v4.2.0 · Apache-2.0。本项目适配后使用停用文案和 Arco 主题色，状态由调用方明确传入。 -->
<template>
  <span v-if="props.status === 1">
    <icon-check-circle-fill class="success" aria-hidden="true" />
    <span>启用</span>
  </span>
  <span v-if="props.status === 2">
    <icon-minus-circle-fill class="warning" aria-hidden="true" />
    <span>停用</span>
  </span>
</template>

<script setup lang="ts">
defineOptions({ name: 'GiCellStatus' })

const props = defineProps<Props>()

interface Props {
  status: 1 | 2
}
</script>

<style scoped>
.success, .warning { margin-right: 4px; vertical-align: -2px; }
.success { color: rgb(var(--success-6)); }
.warning { color: var(--color-text-3); }
</style>
