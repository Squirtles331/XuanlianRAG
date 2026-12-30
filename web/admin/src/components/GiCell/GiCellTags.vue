<!-- ContiNew Admin UI v4.2.0 · Apache-2.0。本项目适配后保留权限分组的颜色，支持键盘与触屏展开。 -->
<template>
  <a-overflow-list v-if="data && data.length">
    <a-tag v-for="(item, index) in data" :key="index" size="small" :color="color">
      {{ item }}
    </a-tag>
    <template #overflow="{ number }">
      <a-popover trigger="click" :content-style="{ maxWidth: 'min(300px, 90vw)', maxHeight: '50vh', overflow: 'auto', padding: '8px 12px' }">
        <a-button size="mini" type="outline" :aria-label="'其余 ' + number + ' 项'">+{{ number }}</a-button>
        <template #content>
          <a-space wrap>
            <a-tag v-for="(tag, index) in data.slice(-number)" :key="index" class="extra-tag" :color="color" size="small">
              {{ tag }}
            </a-tag>
          </a-space>
        </template>
      </a-popover>
    </template>
  </a-overflow-list>
</template>

<script setup lang="ts">
defineOptions({ name: 'GiCellTags' })

withDefaults(defineProps<Props>(), {
  data: () => [],
})

interface Props {
  data: string[]
  color?: string
}
</script>

<style scoped>
.extra-tag { white-space: normal; overflow-wrap: anywhere; height: auto; max-width: min(260px, 78vw); }
:deep(.arco-overflow-list-overflow) {
  display: flex;
}
</style>
