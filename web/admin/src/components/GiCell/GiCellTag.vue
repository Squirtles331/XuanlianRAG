<!-- ContiNew Admin UI v4.2.0 · Apache-2.0。本项目适配后使用本地只读字典类型，保留未匹配的原始值。 -->
<template>
  <span v-if="!dictItem">{{ props.value }}</span>
  <span v-else-if="!dictItem.extra">{{ dictItem.label }}</span>
  <a-tag v-else-if="dictItem.extra === 'primary'" color="arcoblue">{{ dictItem.label }}</a-tag>
  <a-tag v-else-if="dictItem.extra === 'success'" color="green">{{ dictItem.label }}</a-tag>
  <a-tag v-else-if="dictItem.extra === 'warning'" color="orangered">{{ dictItem.label }}</a-tag>
  <a-tag v-else-if="dictItem.extra === 'error'" color="red">{{ dictItem.label }}</a-tag>
  <a-tag v-else-if="dictItem.extra === 'default'" color="gray">{{ dictItem.label }}</a-tag>
</template>

<script setup lang="ts">
import { computed } from 'vue'

defineOptions({ name: 'GiCellTag' })
interface Item {
  value: string | number
  label: string
  extra?: 'primary' | 'success' | 'warning' | 'error' | 'default'
}
const props = defineProps<{ dict: readonly Item[]; value: string | number }>()
const dictItem = computed(() => props.dict.find(item => String(item.value) === String(props.value)))
</script>
